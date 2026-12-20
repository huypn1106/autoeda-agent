"""API + session + Redis/memory cache + drill-down integration tests."""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.main import app

DATA_DIR = Path("data")
pytestmark = pytest.mark.skipif(not (DATA_DIR / "transactions.parquet").exists(), reason="Run datagen.generate first")


def test_session_open_drill_cache_and_close() -> None:
    client = TestClient(app)
    h = client.get("/health")
    assert h.status_code == 200

    ds = client.get("/datasets")
    assert ds.status_code == 200
    assert len(ds.json()) == 5

    # Open session (deterministic no-LLM mode for fast CI test)
    create_resp = client.post(
        "/sessions",
        headers={"X-User-Id": "user_alice"},
        json={
            "dataset_ref": {"kind": "doris", "db": "demo", "table": "transactions"},
            "goal": "Analyze transaction amount differences",
            "use_llm": False,
        },
    )
    assert create_resp.status_code == 200, create_resp.text
    sess = create_resp.json()
    sid = sess["session_id"]
    assert len(sess["findings"]) >= 3
    first_fid = sess["findings"][0]["finding_id"]

    # Drill-down creates a new finding in the same session (cache miss first)
    drill1 = client.post(
        f"/sessions/{sid}/drill",
        json={
            "finding_id": first_fid,
            "add_filters": [{"col": "region", "op": "=", "value": "north"}],
            "use_llm": False,
        },
    )
    assert drill1.status_code == 200, drill1.text
    f1 = drill1.json()
    assert f1["session_id"] == sid
    assert f1["provenance"]["cache_hit"] is False

    # Repeat exact same drill-down -> MUST hit cache
    drill2 = client.post(
        f"/sessions/{sid}/drill",
        json={
            "finding_id": first_fid,
            "add_filters": [{"col": "region", "op": "=", "value": "north"}],
            "use_llm": False,
        },
    )
    assert drill2.status_code == 200, drill2.text
    f2 = drill2.json()
    assert f2["provenance"]["cache_hit"] is True

    # Close session
    del_resp = client.delete(f"/sessions/{sid}")
    assert del_resp.status_code == 200
    assert del_resp.json()["status"] == "closed"
