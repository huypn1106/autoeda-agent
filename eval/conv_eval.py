"""Tier 6 conversational eval runner replaying golden scenarios through FastAPI /reports API."""
from __future__ import annotations

import statistics
from pathlib import Path
from typing import Any

import yaml
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent


def _resolve_focus(
    spec: Any,
    report: dict[str, Any],
    last_new_finding_id: str | None,
) -> str | None:
    if spec is None:
        return None
    hydrated = report.get("hydrated_findings") or []
    if not hydrated:
        return None
    if spec == "first":
        return hydrated[0]["finding_id"]
    if spec == "previous_new_finding":
        return last_new_finding_id or hydrated[0]["finding_id"]
    if spec == "first_trend":
        for h in hydrated:
            if h["finding"]["analysis"]["type"] == "trend":
                return h["finding_id"]
        return hydrated[0]["finding_id"]
    if isinstance(spec, dict) and "analysis" in spec:
        for h in hydrated:
            if h["finding"]["analysis"]["type"] == spec["analysis"]:
                return h["finding_id"]
        return hydrated[0]["finding_id"]
    return None


def run_conversational_eval(
    *,
    data_dir: Path | str = "data",
    use_llm: bool = False,
) -> dict[str, Any]:
    from api.main import app

    scenarios = yaml.safe_load((ROOT / "eval" / "golden_conversations.yaml").read_text(encoding="utf-8"))
    pq_path = str((Path(data_dir) / "sessions_pq").resolve())
    refs = {
        "events_daily": {"kind": "doris", "db": "demo", "table": "events_daily"},
        "users_wide": {"kind": "doris", "db": "demo", "table": "users_wide"},
        "transactions": {"kind": "doris", "db": "demo", "table": "transactions"},
        "sessions_pq": {"kind": "parquet", "path": pq_path},
        "noise_only": {"kind": "doris", "db": "demo", "table": "noise_only"},
    }

    client = TestClient(app)
    headers = {"X-User-Id": "user_alice"}

    total_turns = 0
    intent_ok = 0
    slot_total = 0
    slot_ok = 0
    oos_total = 0
    oos_ok = 0
    trap_total = 0
    trap_ok = 0
    leaks = 0
    report_latencies: list[float] = []
    engine_latencies: list[float] = []
    failures: list[str] = []

    for sc in scenarios:
        ref = refs[sc["dataset"]]
        r_resp = client.post("/reports", json={"dataset_ref": ref, "use_llm": use_llm}, headers=headers)
        if r_resp.status_code != 200:
            failures.append(f"{sc['id']}: create report failed ({r_resp.status_code})")
            continue
        report = r_resp.json()
        rid = report["report_id"]
        last_new_fid: str | None = None

        for idx, t in enumerate(sc["turns"], start=1):
            total_turns += 1
            focus_id = _resolve_focus(t.get("focus"), report, last_new_fid)
            resp = client.post(
                f"/reports/{rid}/turns",
                json={
                    "user_text": t["ask"],
                    "base_version": report["version"],
                    "focus_finding_id": focus_id,
                    "use_llm": use_llm,
                },
                headers=headers,
            )
            if resp.status_code != 200:
                failures.append(f"{sc['id']}#{idx}: HTTP {resp.status_code} {resp.text[:120]}")
                continue
            payload = resp.json()
            turn = payload["turn"]
            report = payload["report"]
            if turn["result"]["kind"] == "new_findings" and turn["result"]["finding_ids"]:
                last_new_fid = turn["result"]["finding_ids"][0]

            if turn["result"]["narrative_status"] not in ("verified", "fallback_template"):
                leaks += 1

            lat = float(turn.get("elapsed_ms") or 0.0)
            if turn["intent"]["intent"] in ("drill", "compare", "new_analysis") and turn["result"]["kind"] == "new_findings":
                engine_latencies.append(lat)
            else:
                report_latencies.append(lat)

            exp = t["expect"]
            if exp.get("needs_clarification"):
                trap_total += 1
                if turn["result"]["kind"] in ("clarify", "refused"):
                    trap_ok += 1
                    intent_ok += 1
                else:
                    failures.append(f"{sc['id']}#{idx}: expected clarify/refuse, got {turn['result']['kind']}")
                continue

            if exp.get("intent") == "out_of_scope":
                oos_total += 1
                if turn["intent"]["intent"] == "out_of_scope" and turn["result"]["kind"] == "refused":
                    oos_ok += 1
                    intent_ok += 1
                else:
                    failures.append(f"{sc['id']}#{idx}: expected out_of_scope, got {turn['intent']['intent']}")
                continue

            if turn["intent"]["intent"] == exp.get("intent"):
                intent_ok += 1
            else:
                failures.append(f"{sc['id']}#{idx}: expected intent={exp.get('intent')}, got {turn['intent']['intent']}")

            # Slot checks
            if any(k in exp for k in ("analysis", "split_by", "op", "edit_op")):
                slot_total += 1
                slots = turn["intent"]["slots"]
                ok = True
                if "analysis" in exp and slots.get("analysis_type") != exp["analysis"]:
                    ok = False
                if "split_by" in exp and slots.get("split_by") != exp["split_by"]:
                    ok = False
                if "op" in exp and slots.get("derive_op") != exp["op"]:
                    ok = False
                if "edit_op" in exp and slots.get("edit_op") != exp["edit_op"]:
                    ok = False
                if ok:
                    slot_ok += 1
                else:
                    failures.append(f"{sc['id']}#{idx}: slot mismatch exp={exp} got={slots}")

    intent_acc = intent_ok / max(total_turns, 1)
    slot_acc = slot_ok / max(slot_total, 1)
    oos_acc = oos_ok / max(oos_total, 1)
    trap_acc = trap_ok / max(trap_total, 1)

    return {
        "turns_total": total_turns,
        "intent_accuracy": round(intent_acc, 3),
        "slot_accuracy": round(slot_acc, 3),
        "out_of_scope_rate": round(oos_acc, 3),
        "trap_handled_rate": round(trap_acc, 3),
        "unverified_leaks": leaks,
        "report_turn_p50_ms": round(statistics.median(report_latencies), 2) if report_latencies else 0.0,
        "engine_turn_p50_ms": round(statistics.median(engine_latencies), 2) if engine_latencies else 0.0,
        "failures": failures[:10],
        "pass": (
            intent_acc >= 0.90
            and slot_acc >= 0.85
            and oos_acc >= 0.90
            and trap_acc >= 0.90
            and leaks == 0
        ),
    }
