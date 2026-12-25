"""Tests for follow-up chat improvements: dedup, split_by, report/profile QA, clarify resume, writer retry."""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.main import app
from conversation.writer import write_grounded_answer

DATA_DIR = Path("data")
HEADERS = {"X-User-Id": "user_alice"}


class _FakeLLM:
    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.calls = 0

    async def achat(self, messages, **kwargs) -> str:
        idx = min(self.calls, len(self._responses) - 1)
        self.calls += 1
        return self._responses[idx]


@pytest.mark.asyncio
async def test_writer_retries_once_and_sees_profile_numbers() -> None:
    report = {
        "report_id": "r_test",
        "version": 1,
        "hydrated_findings": [
            {
                "finding_id": "f_1",
                "hidden": False,
                "finding": {
                    "finding_id": "f_1",
                    "analysis": {"type": "distribution", "params": {"column": "amount"}},
                    "filters": [],
                    "numbers": {"mean": {"value": 120.5}},
                    "signal_score": 0.6,
                },
            }
        ],
        "profile": {
            "row_count": 5000,
            "missing_partitions": [],
            "columns": [
                {
                    "name": "amount",
                    "role": "measure",
                    "null_rate": 0.0,
                    "min_value": 10.0,
                    "max_value": 999.0,
                    "quantiles": {"p50": {"value": 85.0}, "p95": {"value": 450.0}},
                }
            ],
        },
    }
    # First draft hallucinates 777.0 -> retry returns exact profile p95=450.0 and max=999.0
    llm = _FakeLLM(
        [
            "Phân vị p95 khoảng 777.0 và rất cao.",
            "Cột amount có p95 là 450.0 và max là 999.0 trên 5000 dòng.",
        ]
    )
    text, status, attempts = await write_grounded_answer(
        question="p95 và max của amount?",
        focus_finding=None,
        report=report,
        fallback_text="fallback",
        llm_client=llm,  # type: ignore[arg-type]
        use_llm=True,
    )
    assert status == "verified"
    assert len(attempts) == 2
    assert "450.0" in text and "999.0" in text


@pytest.mark.skipif(not (DATA_DIR / "transactions.parquet").exists(), reason="Run datagen.generate first")
def test_dedup_split_by_profile_qa_and_clarify_resume() -> None:
    client = TestClient(app)
    r_resp = client.post(
        "/reports",
        json={"dataset_ref": {"kind": "doris", "db": "demo", "table": "transactions"}, "use_llm": False},
        headers=HEADERS,
    )
    assert r_resp.status_code == 200
    rep = r_resp.json()
    rid = rep["report_id"]
    v1 = rep["version"]

    # Find an existing segment_compare finding (if any) and a non-anomaly finding
    dist = next(
        (h["finding"] for h in rep["hydrated_findings"] if h["finding"]["analysis"]["type"] == "distribution"),
        None,
    )
    seg = next(
        (h["finding"] for h in rep["hydrated_findings"] if h["finding"]["analysis"]["type"] == "segment_compare"),
        None,
    )
    assert dist is not None

    # 1) Asking for duplicate distribution -> NO new card, NO version bump, labels include existing_finding
    dup = client.post(
        f"/reports/{rid}/turns",
        json={"user_text": f"phân phối của {dist['analysis']['params']['column']}", "base_version": v1, "use_llm": False},
        headers=HEADERS,
    )
    assert dup.status_code == 200
    dup_data = dup.json()
    assert dup_data["report"]["version"] == v1
    assert dup_data["turn"]["result"]["kind"] == "answer"
    assert "existing_finding" in dup_data["turn"]["result"]["labels"]
    assert dup_data["turn"]["result"]["finding_ids"] == [dist["finding_id"]]

    # 2) Report-wide profile QA works WITHOUT focus_finding_id
    qa = client.post(
        f"/reports/{rid}/turns",
        json={"user_text": "Min, max, p95 của amount?", "base_version": v1, "use_llm": False},
        headers=HEADERS,
    )
    assert qa.status_code == 200
    qa_ans = qa.json()["turn"]["result"]["answer"]
    assert "amount" in qa_ans and "p95=" in qa_ans and "max=" in qa_ans

    # 3) Overview works WITHOUT focus_finding_id
    ov = client.post(
        f"/reports/{rid}/turns",
        json={"user_text": "Tổng quan report có gì nổi bật?", "base_version": v1, "use_llm": False},
        headers=HEADERS,
    )
    assert ov.status_code == 200
    assert "finding" in ov.json()["turn"]["result"]["answer"].lower()

    # 3b) General "giải thích" WITHOUT focus_finding_id answers report-wide (no forced focus)
    ex = client.post(
        f"/reports/{rid}/turns",
        json={"user_text": "giải thích", "base_version": v1, "use_llm": False},
        headers=HEADERS,
    )
    assert ex.status_code == 200
    assert ex.json()["turn"]["result"]["kind"] == "answer"

    # 3c) Explicit deictic "giải thích cái này" WITHOUT focus still asks for clarification
    deic = client.post(
        f"/reports/{rid}/turns",
        json={"user_text": "giải thích cái này", "base_version": v1, "use_llm": False},
        headers=HEADERS,
    )
    assert deic.status_code == 200
    assert deic.json()["turn"]["result"]["kind"] == "clarify"

    # 4) Clarify continuation: ask "Tách theo fake_col_xyz" -> clarify -> reply "Dùng region"
    cl = client.post(
        f"/reports/{rid}/turns",
        json={
            "user_text": "tách theo fake_col_xyz",
            "base_version": v1,
            "focus_finding_id": dist["finding_id"],
            "use_llm": False,
        },
        headers=HEADERS,
    )
    assert cl.status_code == 200
    assert cl.json()["turn"]["result"]["kind"] == "clarify"

    resumed = client.post(
        f"/reports/{rid}/turns",
        json={
            "user_text": "Dùng region",
            "base_version": v1,
            "focus_finding_id": dist["finding_id"],
            "use_llm": False,
        },
        headers=HEADERS,
    )
    assert resumed.status_code == 200
    res_turn = resumed.json()["turn"]
    assert res_turn["intent"]["intent"] == "drill"
    assert res_turn["intent"]["slots"]["split_by"] == "region"
    if seg is not None and seg["analysis"]["params"].get("dimension") == "region":
        # Already existed -> deduped cleanly instead of duplicating!
        assert "existing_finding" in res_turn["result"]["labels"]
        assert resumed.json()["report"]["version"] == v1
    else:
        assert res_turn["result"]["kind"] == "new_findings"
        assert resumed.json()["report"]["version"] == v1 + 1
