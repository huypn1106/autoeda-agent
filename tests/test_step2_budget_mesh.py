"""Tests for Step 2: RunBudget sandbox limits and EDA Agent Mesh roles."""
from __future__ import annotations

from pathlib import Path

import pytest

from agent.budget import BudgetExceededError, BudgetTracker, RunBudget
from agent.mesh import EDA_MESH_ROLES
from agent.pipeline import analyze
from engine.router import EngineRouter

DATA_DIR = Path("data")
TX_REF = {"kind": "doris", "db": "demo", "table": "transactions"}


def test_budget_tracker_enforces_limits() -> None:
    t = BudgetTracker(RunBudget(max_tool_calls=2, max_llm_calls=1, max_rows_scanned=100))
    t.consume_tool_call("data.profile", rows_scanned=60)
    t.consume_tool_call("data.run_analysis", rows_scanned=40)
    with pytest.raises(BudgetExceededError, match="max_tool_calls"):
        t.consume_tool_call("data.run_analysis")

    t2 = BudgetTracker(RunBudget(max_rows_scanned=50))
    with pytest.raises(BudgetExceededError, match="max_rows_scanned"):
        t2.consume_tool_call("data.run_analysis", rows_scanned=51)

    t3 = BudgetTracker(RunBudget(max_llm_calls=1))
    t3.consume_llm_call("planner")
    with pytest.raises(BudgetExceededError, match="max_llm_calls"):
        t3.consume_llm_call("narrative_1")


def test_eda_mesh_roles_defined() -> None:
    assert "eda_pipeline" in EDA_MESH_ROLES
    assert "eda_planner" in EDA_MESH_ROLES
    assert "eda_worker" in EDA_MESH_ROLES
    assert EDA_MESH_ROLES["eda_worker"].mesh_group == "stats_agent"
    assert "data.run_analysis" in EDA_MESH_ROLES["eda_worker"].allowed_mcp_tools


@pytest.mark.skipif(not (DATA_DIR / "transactions.parquet").exists(), reason="Run datagen.generate first")
@pytest.mark.asyncio
async def test_analyze_returns_budget_snapshot_and_blocks_over_budget() -> None:
    router = EngineRouter(data_dir=DATA_DIR, prefer_duckdb=True)
    res = await analyze(
        TX_REF,
        user_id="user_alice",
        use_llm=False,
        router=router,
        budget=RunBudget(max_tool_calls=20, max_rows_scanned=10_000_000),
    )
    assert res["budget"]["usage"]["tool_calls"] >= 2
    assert res["budget"]["usage"]["rows_scanned"] > 0

    with pytest.raises(BudgetExceededError, match="max_tool_calls"):
        await analyze(
            TX_REF,
            user_id="user_alice",
            use_llm=False,
            router=router,
            budget=RunBudget(max_tool_calls=1),
        )
