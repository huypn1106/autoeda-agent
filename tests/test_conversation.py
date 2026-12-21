"""Tests for E1-E6 extension: contracts, report versioning/diff/conflict, contribution, derive, and conversation API."""
from __future__ import annotations

import json
import math
from pathlib import Path

import jsonschema
import pytest
from fastapi.testclient import TestClient
from referencing import Registry, Resource

from api.main import app
from conversation.handlers.derive import compute_derive
from conversation.writer import has_causal_claim
from engine.router import EngineRouter
from autoeda_harness.number_guard import verify_narrative_numbers
from report.service import ReportConflictError, ReportService

DATA_DIR = Path("data")
CONTRACTS = Path("contracts")
HEADERS = {"X-User-Id": "user_alice"}


def _registry() -> tuple[dict[str, dict], Registry]:
    schemas: dict[str, dict] = {}
    resources = []
    for path in sorted(CONTRACTS.glob("*.schema.json")):
        s = json.loads(path.read_text(encoding="utf-8"))
        schemas[path.name] = s
        resources.append((s["$id"], Resource.from_contents(s)))
    return schemas, Registry().with_resources(resources)


def test_new_contracts_validate() -> None:
    schemas, reg = _registry()
    jsonschema.Draft202012Validator(schemas["intent.schema.json"], registry=reg).validate(
        {
            "intent": "drill",
            "slots": {"target_finding_id": "f_01", "split_by": "app_version"},
            "needs_clarification": False,
        }
    )
    jsonschema.Draft202012Validator(schemas["report.schema.json"], registry=reg).validate(
        {
            "report_id": "r_01",
            "version": 1,
            "parent_version": None,
            "session_id": "s_01",
            "user_id": "user_alice",
            "dataset_ref": {"kind": "doris", "db": "demo", "table": "events_daily"},
            "findings": [{"finding_id": "f_01", "pinned": False, "hidden": False, "order": 0}],
            "notes": [],
            "summary": {"text": "ok", "narrative_status": "verified"},
            "created_at": "2026-12-21T00:00:00Z",
        }
    )


def test_derive_operations() -> None:
    nums = {"before_mean": {"value": 100.0}, "after_mean": {"value": 75.0}}
    d_diff = compute_derive("diff", "before_mean", "after_mean", nums)
    assert math.isclose(d_diff["result"], -25.0)
    d_pct = compute_derive("pct_change", "before_mean", "after_mean", nums)
    assert math.isclose(d_pct["result"], -25.0)
    d_ratio = compute_derive("ratio", "before_mean", "after_mean", nums)
    assert math.isclose(d_ratio["result"], 0.75)
    d_share = compute_derive("share", "after_mean", "before_mean", nums)
    assert math.isclose(d_share["result"], 75.0)


def test_number_guard_extra_numbers_and_causal_check() -> None:
    res = verify_narrative_numbers(
        "Mức giảm là 25.0% từ 100.0 xuống 75.0.",
        {"before_mean": {"value": 100.0}, "after_mean": {"value": 75.0}},
        extra_numbers={"derive_pct_change": {"value": -25.0}},
    )
    assert res.ok
    bad = verify_narrative_numbers(
        "Mức giảm là 42.0%.",
        {"before_mean": {"value": 100.0}, "after_mean": {"value": 75.0}},
        extra_numbers={"derive_pct_change": {"value": -25.0}},
    )
    assert not bad.ok
    assert has_causal_claim("Nguyên nhân là android") is True
    assert has_causal_claim("Nhóm android đóng góp 45%, không phải kết luận nhân quả") is False


def test_report_versioning_conflict_and_diff() -> None:
    svc = ReportService()
    sess = {
        "session_id": "s_1",
        "user_id": "user_alice",
        "dataset_ref": {"kind": "doris", "db": "demo", "table": "events_daily"},
        "summary": "Initial",
        "profile": {"columns": []},
        "findings": [
            {
                "finding_id": "f_1",
                "session_id": "s_1",
                "analysis": {"type": "trend", "params": {"time_col": "dt", "measure": "events", "grain": "day"}},
                "filters": [],
                "numbers": {"before_mean": {"value": 100.0, "approx": False, "sample_ratio": 1.0}},
                "signal_score": 0.7,
                "chart": {"type": "line", "title": "t", "x": "dt", "y": "v", "series": [], "data": []},
                "narrative": "ok",
                "narrative_status": "verified",
                "provenance": {"engine": "duckdb", "sql_hash": "h", "rows_scanned": 10, "cache_hit": False},
            }
        ],
    }
    r1 = svc.create_from_session(sess, user_id="user_alice")
    assert r1["version"] == 1
    r2 = svc.patch_report(r1["report_id"], base_version=1, user_id="user_alice", pin_finding_id="f_1")
    assert r2["version"] == 2
    with pytest.raises(ReportConflictError):
        svc.patch_report(r1["report_id"], base_version=1, user_id="user_alice", hide_finding_id="f_1")
    diff = svc.diff_versions(r1["report_id"], 1, 2)
    assert len(diff["changed_findings"]) == 1
    assert diff["changed_findings"][0]["changes"]["pinned"] == {"from": False, "to": True}


@pytest.mark.skipif(not (DATA_DIR / "events_daily").exists(), reason="Run datagen.generate first")
def test_contribution_engine_events_daily() -> None:
    router = EngineRouter(data_dir=DATA_DIR, prefer_duckdb=True)
    out = router.run_analysis(
        {"kind": "doris", "db": "demo", "table": "events_daily"},
        "contribution",
        {"time_col": "dt", "measure": "events", "dimension": "platform", "split_at": "2026-11-15", "agg": "mean"},
        force_engine="duckdb",
    )
    assert out.direction == "down"
    assert out.stats["top_segment"]["segment"] == "android"
    assert "không phải" in out.stats["non_causal_note"].lower()


@pytest.mark.skipif(not (DATA_DIR / "events_daily").exists(), reason="Run datagen.generate first")
def test_report_conversation_api_end_to_end() -> None:
    client = TestClient(app)
    r_resp = client.post(
        "/reports",
        json={"dataset_ref": {"kind": "doris", "db": "demo", "table": "events_daily"}, "use_llm": False},
        headers=HEADERS,
    )
    assert r_resp.status_code == 200
    rep = r_resp.json()
    rid = rep["report_id"]
    first_fid = rep["hydrated_findings"][0]["finding_id"]

    # Turn 1: provenance (no engine)
    t1 = client.post(
        f"/reports/{rid}/turns",
        json={"user_text": "số này tính thế nào?", "base_version": 1, "focus_finding_id": first_fid, "use_llm": False},
        headers=HEADERS,
    )
    assert t1.status_code == 200
    assert t1.json()["turn"]["intent"]["intent"] == "provenance"

    # Turn 2: pin -> v2
    t2 = client.post(
        f"/reports/{rid}/turns",
        json={"user_text": "ghim cái này", "base_version": 1, "focus_finding_id": first_fid, "use_llm": False},
        headers=HEADERS,
    )
    assert t2.status_code == 200
    assert t2.json()["report"]["version"] == 2

    # Turn 3: stale base_version -> 409 Conflict
    t3 = client.post(
        f"/reports/{rid}/turns",
        json={"user_text": "ghim cái này", "base_version": 1, "focus_finding_id": first_fid, "use_llm": False},
        headers=HEADERS,
    )
    assert t3.status_code == 409

    # Turn 4: out of scope refused
    t4 = client.post(
        f"/reports/{rid}/turns",
        json={"user_text": "dự báo tháng sau", "base_version": 2, "use_llm": False},
        headers=HEADERS,
    )
    assert t4.status_code == 200
    assert t4.json()["turn"]["result"]["kind"] == "refused"

    # Turn 5: "tại sao giảm?" -> contribution new finding -> v3
    t5 = client.post(
        f"/reports/{rid}/turns",
        json={"user_text": "events giảm từ giữa tháng, tại sao?", "base_version": 2, "focus_finding_id": first_fid, "use_llm": False},
        headers=HEADERS,
    )
    assert t5.status_code == 200
    assert t5.json()["turn"]["result"]["kind"] == "new_findings"
    assert t5.json()["report"]["version"] == 3
    assert "không phải" in t5.json()["turn"]["result"]["answer"].lower()
