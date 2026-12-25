"""MCP server exposing `profile` and `analyze` tools over the shared AutoEDA service layer.

Install optional dependency: pip install "mcp>=1.0"
Run: python -m api.mcp_server
"""
from __future__ import annotations

import json
import os
from typing import Any

from autoeda_harness.config import get_settings
from autoeda_harness.gateway import AIGateway
from autoeda_harness.llm_client import LLMClient
from autoeda_harness.tracing import AuditCollector

from agent.pipeline import analyze as run_analyze
from conversation.orchestrator import ConversationOrchestrator
from engine.router import EngineRouter
from mcp_data import CallerContext, MCPDataClient
from profiler.profiler import DatasetProfiler
from report.service import ReportService
from session.cache import ResultCache
from session.manager import SessionManager


def create_mcp_server() -> Any:
    from mcp.server.fastmcp import FastMCP  # type: ignore

    mcp = FastMCP("autoeda-mvp")
    settings = get_settings()
    gateway = AIGateway.from_settings(settings)
    audit_collector = AuditCollector()
    router = EngineRouter(data_dir=os.getenv("DATA_DIR", "data"))
    profiler = DatasetProfiler(router=router)
    data_client = MCPDataClient(router=router, profiler=profiler)
    cache = ResultCache()
    llm_client = LLMClient(settings=settings, gateway=gateway, audit=audit_collector)
    sessions = SessionManager(router=router, profiler=profiler, data_client=data_client, cache=cache, llm_client=llm_client)
    reports = ReportService()
    conversations = ConversationOrchestrator(
        report_service=reports,
        session_manager=sessions,
        router=router,
        data_client=data_client,
        cache=cache,
        llm_client=llm_client,
    )

    @mcp.tool()
    def profile(dataset_ref: dict[str, Any], force_refresh: bool = False, user_id: str = "user_alice") -> str:
        """Data API: compute Profile JSON v1 via the governed MCP Data layer."""
        doc = data_client.profile(
            dataset_ref,
            caller=CallerContext(user_id=user_id, agent_name="mcp_external"),
            force_refresh=force_refresh,
        )
        return json.dumps(doc, ensure_ascii=False)

    @mcp.tool()
    def topk(dataset_ref: dict[str, Any], column: str, k: int = 10, user_id: str = "user_alice") -> str:
        """Data API: fetch top-k values for a column via the governed MCP Data layer."""
        rows = data_client.topk(
            dataset_ref,
            column,
            caller=CallerContext(user_id=user_id, agent_name="mcp_external"),
            k=k,
        )
        return json.dumps(rows, ensure_ascii=False)

    @mcp.tool()
    def estimate_rows(dataset_ref: dict[str, Any], user_id: str = "user_alice") -> str:
        """Data API: estimate scanned rows and selected engine via the governed MCP Data layer."""
        info = data_client.estimate_rows(
            dataset_ref,
            caller=CallerContext(user_id=user_id, agent_name="mcp_external"),
        )
        return json.dumps(info, ensure_ascii=False)

    @mcp.tool()
    async def analyze(
        dataset_ref: dict[str, Any],
        goal: str = "Find the strongest anomalies, trends, correlations, and segment differences.",
        use_llm: bool = True,
        user_id: str = "user_alice",
    ) -> str:
        """Run end-to-end AutoEDA analysis and return ranked, number-guarded findings."""
        res = await run_analyze(
            dataset_ref,
            goal=goal,
            user_id=user_id,
            use_llm=use_llm,
            router=router,
            profiler=profiler,
            data_client=data_client,
            llm_client=llm_client if use_llm else None,
        )
        rep = reports.create_from_session(res, user_id=user_id)
        return json.dumps({"report_id": rep["report_id"], **res}, ensure_ascii=False)

    @mcp.tool()
    async def ask_report(
        report_id: str,
        question: str,
        focus_finding_id: str | None = None,
        allow_engine: bool = False,
        use_llm: bool = True,
        user_id: str = "user_alice",
    ) -> str:
        """Ask a follow-up question on an existing versioned report (engine off by default)."""
        out = await conversations.ask(
            report_id,
            user_text=question,
            focus_finding_id=focus_finding_id,
            allow_engine=allow_engine,
            use_llm=use_llm,
            user_id=user_id,
        )
        return json.dumps(out["turn"], ensure_ascii=False)

    return mcp


def main() -> None:
    server = create_mcp_server()
    server.run()


if __name__ == "__main__":
    main()
