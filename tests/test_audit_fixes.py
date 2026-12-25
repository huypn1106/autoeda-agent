"""Regression tests covering fixes from AUTOEDA_GAP_REPORT.md (D2, B1/F1/F5, D1, D3, E1/E4, F3/F4/F6)."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from agent.budget import BudgetExceededError, BudgetTracker, RunBudget
from agent.templates import render_fallback_narrative
from agent.workers.base import run_worker
from agent.workers.handlers import CHART_BUILDERS
from autoeda_harness.config import HarnessSettings
from autoeda_harness.gateway import AIGateway, GatewayConfig
from autoeda_harness.llm_client import LLMClient
from autoeda_harness.tracing import AuditCollector
from conversation.context import build_turn_context, format_context_for_prompt
from engine.backends.base import ReadOnlyViolationError, validate_read_only_sql
from engine.backends.duckdb_exact import DuckDBExactBackend
from engine.router import EngineRouter
from engine.stats.profile_check import verify_against_profile
from profiler.profiler import DatasetProfiler
from profiler.store import ContextSink, ProfileStore

DATA_DIR = Path("data")
TX_REF = {"kind": "doris", "db": "demo", "table": "transactions"}


def test_read_only_sql_guard_blocks_mutations_and_allows_selects() -> None:
    # Safe queries (including keyword inside string literal & CTE)
    validate_read_only_sql("SELECT COUNT(*) FROM t WHERE note = 'DELETE DROP'")
    validate_read_only_sql("WITH c AS (SELECT 1 AS x) SELECT * FROM c;")
    validate_read_only_sql("EXPLAIN SELECT * FROM t")

    # Unsafe queries must be rejected
    bad_queries = [
        "DELETE FROM t WHERE id = 1",
        "DROP TABLE t",
        "INSERT INTO t VALUES (1)",
        "UPDATE t SET a = 1",
        "ALTER TABLE t ADD COLUMN b INT",
        "SELECT 1; DROP TABLE t",
        "/* comment */ DELETE FROM t",
        "EXPLAIN DELETE FROM t",
    ]
    for q in bad_queries:
        with pytest.raises(ReadOnlyViolationError):
            validate_read_only_sql(q)

    # Backend-level enforcement (T5)
    backend = DuckDBExactBackend(data_dir=DATA_DIR, db_path=":memory:")
    backend.con.execute("CREATE TABLE tmp_test (id INT)")
    backend.con.execute("INSERT INTO tmp_test VALUES (1), (2)")
    with pytest.raises(ReadOnlyViolationError):
        backend.execute("DELETE FROM tmp_test WHERE id = 1")
    with pytest.raises(ReadOnlyViolationError):
        backend.execute("DROP TABLE tmp_test")
    assert backend.con.execute("SELECT COUNT(*) FROM tmp_test").fetchone()[0] == 2


def test_profiler_and_conv_context_block_pii_and_marker(tmp_path: Path) -> None:
    ds_dir = tmp_path / "t1_ds"
    ds_dir.mkdir()
    marker = "SECRET_ROW_MARKER_987654"
    phone = "0987654321"
    n = 60
    pq.write_table(
        pa.table(
            {
                "user_id": [f"u_{i}" for i in range(n)],
                "note": [marker if i == 0 else "ok" for i in range(n)],
                "phone_col": [phone if i < 30 else f"other_{i % 3}" for i in range(n)],
                "raw_contact": [phone if i < 30 else "none" for i in range(n)],
                "amount": [float(i) for i in range(n)],
                "region": ["north" if i % 2 == 0 else "south" for i in range(n)],
            }
        ),
        ds_dir / "part-000.parquet",
    )
    router = EngineRouter(data_dir=tmp_path, prefer_duckdb=True)
    profiler = DatasetProfiler(
        router=router,
        store=ProfileStore(local_dir=tmp_path / "profiles"),
        context_sink=ContextSink(local_log=tmp_path / "sink.jsonl"),
    )
    prof = profiler.profile({"kind": "parquet", "path": str(ds_dir)}, force_refresh=True)
    prof_text = str(prof)
    assert marker not in prof_text
    assert phone not in prof_text
    region_col = next(c for c in prof["columns"] if c["name"] == "region")
    assert {tk["value"] for tk in region_col["top_k"]} == {"north", "south"}

    # Even if a cached profile already contained PII top_k, conversation context strips it
    injected = dict(prof)
    injected["columns"] = [
        {"name": "region", "role": "dimension", "distinct_count": {"value": 2}, "top_k": [{"value": phone}]},
        {"name": "note", "role": "dimension", "distinct_count": {"value": 2}, "top_k": [{"value": marker}]},
    ]
    ctx = build_turn_context(
        {"report_id": "r1", "version": 1, "summary": {"text": ""}, "profile": injected, "hydrated_findings": [], "turns": []}
    )
    formatted = format_context_for_prompt(ctx)
    assert phone not in formatted
    assert marker not in formatted


def test_api_main_wires_gateway_and_audit() -> None:
    import api.main as api_main

    assert api_main.llm_client.gateway is not None
    assert api_main.llm_client.audit is not None


@pytest.mark.asyncio
async def test_empty_and_all_null_results_skip_llm_and_report_clearly(tmp_path: Path) -> None:
    ds_dir = tmp_path / "null_ds"
    ds_dir.mkdir()
    pq.write_table(
        pa.table({"amount": pa.array([None, None, None], type=pa.float64()), "region": ["a", "b", "c"]}),
        ds_dir / "part-000.parquet",
    )
    router = EngineRouter(data_dir=tmp_path, prefer_duckdb=True)
    ref = {"kind": "parquet", "path": str(ds_dir)}

    class FailIfCalledLLM(LLMClient):
        def chat_with_meta(self, *args, **kwargs):
            raise AssertionError("LLM should not be called for empty or all-null results")

    llm = FailIfCalledLLM(HarnessSettings())
    # 0 rows
    f_empty = await run_worker(
        analysis_type="distribution",
        params={"column": "amount"},
        dataset_ref=ref,
        session_id="s_t4",
        filters=[{"col": "region", "op": "=", "value": "NO_SUCH"}],
        router=router,
        chart_builder=CHART_BUILDERS["distribution"],
        llm_client=llm,
        use_llm=True,
    )
    assert f_empty["numbers"]["row_count"]["value"] == 0.0
    assert "mean" not in f_empty["numbers"]
    assert "0 dòng" in f_empty["narrative"]
    assert "trung bình" not in f_empty["narrative"]
    assert f_empty["provenance"]["sample_method"] == "none"
    assert f_empty["provenance"]["sql"]

    # all null
    f_null = await run_worker(
        analysis_type="distribution",
        params={"column": "amount"},
        dataset_ref=ref,
        session_id="s_t4",
        filters=[],
        router=router,
        chart_builder=CHART_BUILDERS["distribution"],
        llm_client=llm,
        use_llm=True,
    )
    assert f_null["numbers"]["null_rate_pct"]["value"] == 100.0
    assert "toàn bộ là giá trị null" in f_null["narrative"]
    assert "trung bình" not in f_null["narrative"]
    # Also ensure render_fallback_narrative handles empty directly
    assert "0 dòng" in render_fallback_narrative("distribution", {"column": "x"}, {"is_empty": True}, {})


def test_role_routing_fallback_on_429_and_token_budget() -> None:
    settings = HarnessSettings(
        llm_model="qwen-local",
        llm_model_planner="gpt-external",
        llm_model_writer="qwen-writer",
        llm_external_models=frozenset({"gpt-external"}),
        llm_internal_models=frozenset({"qwen-local", "qwen-writer"}),
        llm_fallback_model="qwen-local",
    )
    assert settings.model_for_role("planner") == "gpt-external"
    assert settings.model_for_role("writer") == "qwen-writer"
    assert settings.model_for_role("unknown") == "qwen-local"

    gw = AIGateway.from_settings(settings)
    audit = AuditCollector()
    client = LLMClient(settings, gateway=gw, audit=audit)
    seen_models: list[str] = []

    def fake_create(**kwargs):
        seen_models.append(kwargs["model"])
        if kwargs["model"] == "gpt-external":
            raise RuntimeError("HTTP 429 Too Many Requests")
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="ok from local"))])

    with patch.object(
        client,
        "_build_client",
        return_value=(SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create))), {}),
    ):
        resp = client.chat_with_meta([{"role": "user", "content": "plan please"}], role="planner", user_id="u1")

    assert seen_models == ["gpt-external", "qwen-local"]
    assert resp.model == "qwen-local"
    assert resp.used_fallback is True
    assert resp.route == "internal"
    assert audit.summary()["llm_calls"] == 1

    # Token budget enforcement
    bt = BudgetTracker(RunBudget(max_tokens=100))
    bt.consume_tokens(60, "draft_1")
    with pytest.raises(BudgetExceededError, match="max_tokens"):
        bt.consume_tokens(41, "retry_1")


def test_verify_against_profile_flags_out_of_bounds_and_row_overflow() -> None:
    profile = {
        "row_count": 100,
        "columns": [{"name": "amount", "min_value": 10.0, "max_value": 200.0}],
    }
    ok_warnings = verify_against_profile(
        "distribution",
        {"column": "amount"},
        {"row_count": {"value": 100}, "min": {"value": 10.0}, "max": {"value": 200.0}},
        profile,
    )
    assert ok_warnings == []

    bad_warnings = verify_against_profile(
        "distribution",
        {"column": "amount"},
        {"row_count": {"value": 150}, "min": {"value": 0.0}, "max": {"value": 500.0}},
        profile,
    )
    assert len(bad_warnings) == 3
