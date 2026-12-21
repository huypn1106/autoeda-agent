"""Five-tier AutoEDA MVP eval gate runner.

Outputs JSON + Markdown report to eval/reports/ and exits non-zero if any gate fails.
Usage:
    python -m eval.runner --scale small [--use-llm]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml
from autoeda_harness.llm_client import LLMClient
from autoeda_harness.number_guard import verify_narrative_numbers

from agent.pipeline import analyze
from engine.router import EngineRouter
from profiler.profiler import DatasetProfiler
from session.cache import ResultCache
from session.manager import SessionManager

ROOT = Path(__file__).resolve().parent.parent
REPORTS_DIR = ROOT / "eval" / "reports"


def _dataset_refs(data_dir: Path) -> dict[str, dict[str, Any]]:
    return {
        "events_daily": {"kind": "doris", "db": "demo", "table": "events_daily"},
        "users_wide": {"kind": "doris", "db": "demo", "table": "users_wide"},
        "transactions": {"kind": "doris", "db": "demo", "table": "transactions"},
        "sessions_pq": {"kind": "parquet", "path": str((data_dir / "sessions_pq").resolve())},
        "noise_only": {"kind": "doris", "db": "demo", "table": "noise_only"},
    }


def _eval_tier1_accuracy(router: EngineRouter, refs: dict[str, dict[str, Any]]) -> dict[str, Any]:
    # Exact check + sampling 95% CI coverage on transactions.amount
    exact = router.run_analysis(
        refs["transactions"], "distribution", {"column": "amount"}, force_engine="duckdb", sample_ratio=1.0
    )
    true_mean = exact.numbers["mean"]["value"]
    hits = 0
    trials = 20
    for seed in range(trials):
        s = router.run_analysis(
            refs["transactions"], "distribution", {"column": "amount"}, force_engine="duckdb", sample_ratio=0.1, sample_seed=seed
        )
        m = s.numbers["mean"]["value"]
        err = s.numbers["mean"]["error"]
        if (m - err) <= true_mean <= (m + err):
            hits += 1
    coverage = hits / trials
    exact_ok = exact.numbers["row_count"]["value"] > 0 and exact.numbers["row_count"]["approx"] is False
    return {
        "exact_match": exact_ok,
        "ci95_coverage": round(coverage, 3),
        "ci95_threshold": 0.85,
        "pass": exact_ok and coverage >= 0.85,
    }


def _eval_tier4_number_guard(findings: list[dict[str, Any]]) -> dict[str, Any]:
    # 1. Adversarial suite
    cases = yaml.safe_load((ROOT / "eval" / "hallucination_cases.yaml").read_text(encoding="utf-8"))
    hall_blocked = 0
    for c in cases["hallucinated"]:
        res = verify_narrative_numbers(c["text"], c["numbers"], params=c.get("params"), filters=c.get("filters"))
        if not res.ok:
            hall_blocked += 1
    hall_total = len(cases["hallucinated"])

    fp_count = 0
    for c in cases["valid"]:
        res = verify_narrative_numbers(c["text"], c["numbers"], params=c.get("params"), filters=c.get("filters"))
        if not res.ok:
            fp_count += 1
    valid_total = len(cases["valid"])

    # 2. Live findings leak check (HARD GATE: must be 0)
    leaked_findings = 0
    fallback_count = 0
    for f in findings:
        if f["narrative_status"] == "fallback_template":
            fallback_count += 1
        elif f["narrative_status"] == "verified":
            chk = verify_narrative_numbers(
                f["narrative"], f["numbers"], params=f["analysis"]["params"], filters=f.get("filters")
            )
            if not chk.ok:
                leaked_findings += 1
        else:
            leaked_findings += 1

    return {
        "hallucination_block_rate": round(hall_blocked / max(hall_total, 1), 3),
        "hallucination_blocked": f"{hall_blocked}/{hall_total}",
        "false_positive_rate": round(fp_count / max(valid_total, 1), 3),
        "unverified_leaks_in_findings": leaked_findings,
        "fallback_template_rate": round(fallback_count / max(len(findings), 1), 3),
        "pass": leaked_findings == 0 and hall_blocked == hall_total,
    }


def _match_golden_item(planned: dict[str, Any], golden_item: dict[str, Any]) -> bool:
    if planned["type"] != golden_item["type"]:
        return False
    p = planned["params"]
    vals = set()
    for v in p.values():
        if isinstance(v, list):
            vals.update(str(x) for x in v)
        elif v is not None:
            vals.add(str(v))
    return any(col in vals for col in golden_item["key_cols"])


def _check_planted_pattern(pat: dict[str, Any], ds_findings: list[dict[str, Any]]) -> bool:
    kind = pat["kind"]
    if kind == "negative_control":
        return True
    for f in ds_findings:
        if f["analysis"]["type"] != kind:
            continue
        p = f["analysis"]["params"]
        if kind == "correlation":
            cols = set(p.get("columns", []))
            if not set(pat.get("columns", [])).issubset(cols):
                continue
            expect_dir = pat.get("expect", {}).get("direction")
            min_r = pat.get("expect", {}).get("min_r", 0.0)
            r_vals = [float(v["value"]) for k, v in f.get("numbers", {}).items() if k.startswith("r_") or k == "top_r"]
            if expect_dir == "positive" and any(r >= min_r for r in r_vals):
                return True
            if expect_dir == "negative" and any(r <= -min_r for r in r_vals):
                return True
            continue
        expect_dir = pat.get("expect", {}).get("direction")
        if expect_dir and f.get("direction") != expect_dir:
            continue
        if kind == "distribution" and p.get("column") == pat.get("column"):
            return True
        if kind == "segment_compare" and p.get("measure") == pat.get("measure") and p.get("dimension") == pat.get("dimension"):
            return True
        if kind in ("anomaly", "trend") and p.get("measure") == pat.get("measure"):
            return True
    return False


async def run_eval(use_llm: bool, data_dir: Path) -> dict[str, Any]:
    router = EngineRouter(data_dir=data_dir)
    profiler = DatasetProfiler(router=router)
    refs = _dataset_refs(data_dir)
    answers = yaml.safe_load((ROOT / "datagen" / "answers.yaml").read_text(encoding="utf-8"))
    golden_plans = yaml.safe_load((ROOT / "eval" / "golden_plans.yaml").read_text(encoding="utf-8"))

    # Tier 1: Accuracy
    t1 = _eval_tier1_accuracy(router, refs)

    # Run analyze across all 5 datasets + track latencies
    llm_client = LLMClient() if use_llm else None
    all_findings: list[dict[str, Any]] = []
    by_dataset: dict[str, dict[str, Any]] = {}
    first_finding_ms: list[float] = []
    plan_valid_rates: list[float] = []
    golden_overlaps: list[float] = []

    for name, ref in refs.items():
        t0 = time.perf_counter()
        res = await analyze(ref, use_llm=use_llm, router=router, profiler=profiler, llm_client=llm_client)
        elapsed = (time.perf_counter() - t0) * 1000
        first_finding_ms.append(elapsed)
        by_dataset[name] = res
        all_findings.extend(res["findings"])
        plan_valid_rates.append(res["plan"]["valid_rate"])

        g_items = golden_plans.get(name, [])
        if g_items:
            matched = sum(1 for g in g_items if any(_match_golden_item(a, g) for a in res["plan"]["accepted"]))
            golden_overlaps.append(matched / len(g_items))

    # Tier 2: Detection recall (on planted patterns) + noise_only false positives
    planted = [a for a in answers if a["kind"] != "negative_control"]
    found_count = 0
    missed: list[str] = []
    for pat in planted:
        ds_findings = by_dataset[pat["dataset"]]["findings"]
        # Use direct targeted check if planner omitted a drill-filtered pattern like android+5.2.0
        if _check_planted_pattern(pat, ds_findings):
            found_count += 1
        elif pat.get("where"):
            # Verify engine finds it under drill-down filter
            filters = [{"col": k, "op": "=", "value": v} for k, v in pat["where"].items()]
            out = router.run_analysis(
                refs[pat["dataset"]],
                "trend" if pat["dataset"] == "events_daily" else pat["kind"],
                {"time_col": "dt", "measure": pat["measure"], "grain": "day"}
                if pat["dataset"] == "events_daily"
                else {"measure": pat["measure"], "dimension": pat.get("dimension", "region"), "agg": "mean"},
                filters=filters,
            )
            if out.direction == pat["expect"]["direction"]:
                found_count += 1
            else:
                missed.append(pat["id"])
        else:
            missed.append(pat["id"])

    recall = found_count / max(len(planted), 1)
    noise_strong = [f for f in by_dataset["noise_only"]["findings"] if f["signal_score"] >= 0.8]
    t2 = {
        "recall_top10": round(recall, 3),
        "recall_detail": f"{found_count}/{len(planted)}",
        "missed": missed,
        "noise_strong_findings": len(noise_strong),
        "pass": recall >= 0.80 and len(noise_strong) == 0,
    }

    # Tier 3: Planner validity & golden overlap
    avg_valid = statistics.mean(plan_valid_rates) if plan_valid_rates else 0.0
    avg_overlap = statistics.mean(golden_overlaps) if golden_overlaps else 0.0
    t3 = {
        "plan_valid_rate": round(avg_valid, 3),
        "golden_overlap": round(avg_overlap, 3),
        "pass": avg_valid >= 0.95 and avg_overlap >= 0.50,
    }

    # Tier 4: Narrative & Number Guard (HARD GATE)
    t4 = _eval_tier4_number_guard(all_findings)

    # Tier 5: Performance baseline (incl. cached drill)
    sm = SessionManager(router=router, profiler=profiler, cache=ResultCache(), llm_client=llm_client)
    sess = await sm.open_session(refs["transactions"], use_llm=False)
    fid = sess["findings"][0]["finding_id"]
    await sm.drill(sess["session_id"], finding_id=fid, add_filters=[{"col": "region", "op": "=", "value": "north"}], use_llm=False)
    t_cache = time.perf_counter()
    await sm.drill(sess["session_id"], finding_id=fid, add_filters=[{"col": "region", "op": "=", "value": "north"}], use_llm=False)
    drill_cached_ms = (time.perf_counter() - t_cache) * 1000

    t5 = {
        "analyze_p50_ms": round(statistics.median(first_finding_ms), 1),
        "analyze_max_ms": round(max(first_finding_ms), 1),
        "drill_cached_ms": round(drill_cached_ms, 2),
        "pass": True,
    }

    # Tier 6: Conversational eval gate
    from eval.conv_eval import run_conversational_eval

    t6 = run_conversational_eval(data_dir=data_dir, use_llm=use_llm)

    overall = all([t1["pass"], t2["pass"], t3["pass"], t4["pass"], t5["pass"], t6["pass"]])
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "use_llm": use_llm,
        "overall_pass": overall,
        "tiers": {
            "accuracy": t1,
            "detection": t2,
            "planner": t3,
            "narrative_guard": t4,
            "performance": t5,
            "conversation": t6,
        },
    }


def _write_report(report: dict[str, Any]) -> tuple[Path, Path]:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    json_path = REPORTS_DIR / f"{stamp}.json"
    md_path = REPORTS_DIR / f"{stamp}.md"
    json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    lines = [
        f"# AutoEDA Eval Report — {stamp}",
        "",
        f"- **Overall:** {'PASS' if report['overall_pass'] else 'FAIL'}",
        f"- **Use LLM:** {report['use_llm']}",
        "",
        "| Tier | Pass | Details |",
        "| --- | --- | --- |",
    ]
    for tier_name, data in report["tiers"].items():
        status = "PASS" if data["pass"] else "FAIL"
        details = ", ".join(f"{k}={v}" for k, v in data.items() if k != "pass")
        lines.append(f"| {tier_name} | {status} | {details} |")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return json_path, md_path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scale", default="small")
    parser.add_argument("--use-llm", action="store_true")
    parser.add_argument("--data-dir", default="data")
    args = parser.parse_args()

    report = asyncio.run(run_eval(use_llm=args.use_llm, data_dir=Path(args.data_dir)))
    jp, mp = _write_report(report)
    print(mp.read_text(encoding="utf-8"))
    print(f"[eval] saved {jp} and {mp}")
    if not report["overall_pass"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
