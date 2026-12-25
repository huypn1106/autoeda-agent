"""Tests for Step 3: CONTEXT layer (SemanticCatalog, KnowledgeMemory, MCP catalog.search)."""
from __future__ import annotations

from pathlib import Path

import pytest

from agent.pipeline import analyze
from context import KnowledgeMemory
from context.catalog import default_demo_catalog
from conversation.context import build_turn_context, format_context_for_prompt
from engine.router import EngineRouter
from mcp_data import CallerContext, MCPDataClient

DATA_DIR = Path("data")
TX_REF = {"kind": "doris", "db": "demo", "table": "transactions"}


def test_semantic_catalog_resolves_vietnamese_aliases() -> None:
    catalog = default_demo_catalog()
    hits = catalog.search("doanh thu", dataset="demo.transactions")
    assert len(hits) == 1
    assert hits[0]["column"] == "amount"
    assert hits[0]["business_metric"] == "gmv"

    hints = catalog.format_hints("demo.transactions", "doanh thu")
    assert "amount" in hints
    assert "raw.payment_ledger" in hints


def test_knowledge_memory_persists_and_searches(tmp_path: Path) -> None:
    mem_file = tmp_path / "memory.jsonl"
    mem = KnowledgeMemory(mem_file)
    mem.add(
        kind="user_correction",
        dataset="demo.transactions",
        text="Cột amount là doanh thu gộp trước hoàn tiền.",
        user_id="user_alice",
    )
    mem.add(
        kind="golden_query",
        dataset="demo.events_daily",
        text="So sánh events theo app_version trên android.",
    )

    reloaded = KnowledgeMemory(mem_file)
    tx_hits = reloaded.search("doanh thu", dataset="demo.transactions")
    assert len(tx_hits) == 1
    assert tx_hits[0].kind == "user_correction"
    assert "doanh thu gộp" in reloaded.format_hints("demo.transactions", "doanh thu")


def test_conversation_context_includes_semantic_hints() -> None:
    report = {
        "report_id": "r_1",
        "version": 1,
        "summary": {"text": "summary"},
        "hydrated_findings": [],
        "turns": [],
        "profile": {"columns": [{"name": "amount", "role": "measure", "distinct_count": {"value": 100}}]},
    }
    ctx = build_turn_context(report, semantic_hints="- amount aliases=['doanh thu']")
    formatted = format_context_for_prompt(ctx)
    assert "Semantic context & memory:" in formatted
    assert "doanh thu" in formatted


@pytest.mark.skipif(not (DATA_DIR / "transactions.parquet").exists(), reason="Run datagen.generate first")
@pytest.mark.asyncio
async def test_pipeline_queries_catalog_via_mcp_data_client() -> None:
    router = EngineRouter(data_dir=DATA_DIR, prefer_duckdb=True)
    catalog = default_demo_catalog()
    data_client = MCPDataClient(router=router, catalog=catalog)

    hits = data_client.search_catalog(TX_REF, "doanh thu", caller=CallerContext(user_id="user_alice", agent_name="test"))
    assert hits and hits[0]["column"] == "amount"

    await analyze(
        TX_REF,
        goal="Phân tích doanh thu theo khu vực",
        user_id="user_alice",
        use_llm=False,
        router=router,
        data_client=data_client,
    )
    assert any(r.tool == "catalog.search" for r in data_client.audit_log)
