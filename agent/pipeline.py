"""End-to-end async AutoEDA analyze() pipeline."""
from __future__ import annotations

import asyncio
import uuid
from typing import Any

from autoeda_harness.llm_client import LLMClient
from autoeda_harness.tracing import traced

from agent.planner import build_plan
from agent.synthesizer import synthesize_findings
from agent.workers.base import run_worker
from agent.workers.handlers import CHART_BUILDERS
from engine.router import EngineRouter
from profiler.profiler import DatasetProfiler


@traced("agent.analyze")
async def analyze(
    dataset_ref: dict[str, Any],
    *,
    goal: str = "Find the strongest anomalies, trends, correlations, and segment differences.",
    session_id: str | None = None,
    user_id: str = "user_alice",
    use_llm: bool = True,
    router: EngineRouter | None = None,
    profiler: DatasetProfiler | None = None,
    llm_client: LLMClient | None = None,
    force_engine: str | None = None,
    max_concurrency: int = 2,
) -> dict[str, Any]:
    sid = session_id or f"s_{uuid.uuid4().hex[:8]}"
    eng_router = router or EngineRouter()
    ds_profiler = profiler or DatasetProfiler(router=eng_router)
    client = llm_client or (LLMClient() if use_llm else None)

    profile = ds_profiler.profile(dataset_ref, force_engine=force_engine)
    plan_report = build_plan(
        profile,
        goal=goal,
        llm_client=client,
        use_llm=use_llm,
        user_id=user_id,
        session_id=sid,
    )

    sem = asyncio.Semaphore(max_concurrency)

    async def _bounded_worker(item: dict[str, Any]) -> dict[str, Any]:
        async with sem:
            atype = item["type"]
            return await run_worker(
                analysis_type=atype,
                params=item["params"],
                dataset_ref=dataset_ref,
                session_id=sid,
                filters=[],
                router=eng_router,
                chart_builder=CHART_BUILDERS[atype],
                llm_client=client,
                use_llm=use_llm,
                user_id=user_id,
                force_engine=force_engine,
            )

    raw_findings = await asyncio.gather(*[_bounded_worker(item) for item in plan_report.accepted])
    synth = synthesize_findings(list(raw_findings))
    return {
        "session_id": sid,
        "dataset_ref": dataset_ref,
        "profile": profile,
        "plan": {
            "accepted": plan_report.accepted,
            "rejected": plan_report.rejected,
            "valid_rate": round(plan_report.valid_rate, 3),
        },
        "findings": synth["findings"],
        "summary": synth["summary"],
        "narrative_stats": synth["stats"],
    }
