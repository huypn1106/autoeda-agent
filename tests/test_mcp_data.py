"""Tests for Step 1: MCP Data Server boundary, access verification, and audit records."""
from __future__ import annotations

from pathlib import Path

import pytest

from agent.pipeline import analyze
from engine.router import EngineRouter
from mcp_data import AccessDeniedError, AccessPolicy, CallerContext, MCPDataClient

DATA_DIR = Path("data")
TX_REF = {"kind": "doris", "db": "demo", "table": "transactions"}

pytestmark = pytest.mark.skipif(
    not (DATA_DIR / "transactions.parquet").exists(),
    reason="Run datagen.generate first",
)


def test_mcp_data_client_executes_and_records_audit() -> None:
    router = EngineRouter(data_dir=DATA_DIR, prefer_duckdb=True)
    client = MCPDataClient(router=router)
    caller = CallerContext(user_id="user_alice", agent_name="test_agent")

    est = client.estimate_rows(TX_REF, caller=caller)
    assert est["engine"] == "duckdb"
    assert est["estimated_rows"] > 0

    prof = client.profile(TX_REF, caller=caller)
    assert prof["row_count"] == est["estimated_rows"]

    topk = client.topk(TX_REF, "region", k=5, caller=caller)
    assert len(topk) > 0

    out = client.run_analysis(
        TX_REF,
        "segment_compare",
        {"measure": "amount", "dimension": "region", "agg": "mean"},
        caller=caller,
    )
    assert out.provenance["engine"] == "duckdb"

    tools = [rec.tool for rec in client.audit_log]
    assert tools == ["data.estimate_rows", "data.profile", "data.topk", "data.run_analysis"]
    assert all(rec.allowed and rec.user_id == "user_alice" and rec.agent_name == "test_agent" for rec in client.audit_log)


def test_mcp_access_policy_blocks_tool_dataset_and_column() -> None:
    router = EngineRouter(data_dir=DATA_DIR, prefer_duckdb=True)
    policy = AccessPolicy(
        allowed_tools=frozenset({"data.profile", "data.run_analysis"}),
        allowed_datasets=frozenset({"demo.transactions"}),
        denied_dataset_columns={"demo.transactions": frozenset({"region"})},
    )
    client = MCPDataClient(router=router, policy=policy)
    caller = CallerContext(user_id="user_bob", agent_name="restricted_agent")

    # Denied tool
    with pytest.raises(AccessDeniedError, match="data.topk"):
        client.topk(TX_REF, "region", caller=caller)

    # Denied dataset
    with pytest.raises(AccessDeniedError, match="demo.events_daily"):
        client.profile({"kind": "doris", "db": "demo", "table": "events_daily"}, caller=caller)

    # Denied column (in params)
    with pytest.raises(AccessDeniedError, match="region"):
        client.run_analysis(
            TX_REF,
            "segment_compare",
            {"measure": "amount", "dimension": "region", "agg": "mean"},
            caller=caller,
        )

    # Denied column (in filters)
    with pytest.raises(AccessDeniedError, match="region"):
        client.run_analysis(
            TX_REF,
            "distribution",
            {"column": "amount"},
            filters=[{"col": "region", "op": "=", "value": "north"}],
            caller=caller,
        )

    # Allowed call still works
    out = client.run_analysis(TX_REF, "distribution", {"column": "amount"}, caller=caller)
    assert out.analysis_type == "distribution"
    assert sum(1 for r in client.audit_log if not r.allowed) == 4
    assert sum(1 for r in client.audit_log if r.allowed) == 1


@pytest.mark.asyncio
async def test_analyze_pipeline_routes_through_mcp_data_client() -> None:
    router = EngineRouter(data_dir=DATA_DIR, prefer_duckdb=True)
    client = MCPDataClient(router=router)

    res = await analyze(
        TX_REF,
        goal="Check transactions distribution and segments",
        user_id="user_alice",
        use_llm=False,
        router=router,
        data_client=client,
    )
    assert len(res["findings"]) >= 1
    assert any(r.tool == "data.profile" for r in client.audit_log)
    assert any(r.tool == "data.run_analysis" for r in client.audit_log)
