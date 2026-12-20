"""MCP server exposing `profile` and `analyze` tools over the shared AutoEDA service layer.

Install optional dependency: pip install "mcp>=1.0"
Run: python -m api.mcp_server
"""
from __future__ import annotations

import json
import os
from typing import Any

from autoeda_harness.llm_client import LLMClient

from agent.pipeline import analyze as run_analyze
from engine.router import EngineRouter
from profiler.profiler import DatasetProfiler


def create_mcp_server() -> Any:
    from mcp.server.fastmcp import FastMCP  # type: ignore

    mcp = FastMCP("autoeda-mvp")
    router = EngineRouter(data_dir=os.getenv("DATA_DIR", "data"))
    profiler = DatasetProfiler(router=router)
    llm_client = LLMClient()

    @mcp.tool()
    def profile(dataset_ref: dict[str, Any], force_refresh: bool = False) -> str:
        """Compute Profile JSON v1 (3 levels, error metadata) for a Doris or Parquet dataset_ref."""
        doc = profiler.profile(dataset_ref, force_refresh=force_refresh)
        return json.dumps(doc, ensure_ascii=False)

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
            llm_client=llm_client if use_llm else None,
        )
        return json.dumps(res, ensure_ascii=False)

    return mcp


def main() -> None:
    server = create_mcp_server()
    server.run()


if __name__ == "__main__":
    main()
