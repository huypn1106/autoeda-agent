"""End-to-end async AutoEDA analyze() pipeline."""
from __future__ import annotations

import asyncio
import time
import uuid
from collections import Counter
from typing import Any, Callable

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
    on_event: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    sid = session_id or f"s_{uuid.uuid4().hex[:8]}"
    eng_router = router or EngineRouter()
    ds_profiler = profiler or DatasetProfiler(router=eng_router)
    client = llm_client or (LLMClient() if use_llm else None)
    trace: list[dict[str, Any]] = []
    t_total = time.perf_counter()

    def _emit(event: dict[str, Any]) -> None:
        enriched = {"ts_ms": round((time.perf_counter() - t_total) * 1000, 1), **event}
        trace.append(enriched)
        if on_event is not None:
            on_event(enriched)

    # Step 1: Profile dataset
    _emit({"step": "profile", "status": "running", "dataset_ref": dataset_ref})
    t0 = time.perf_counter()
    profile = await asyncio.to_thread(ds_profiler.profile, dataset_ref, force_engine=force_engine)
    role_counts = dict(Counter(c.get("role", "unknown") for c in profile.get("columns", [])))
    _emit(
        {
            "step": "profile",
            "status": "done",
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
            "row_count": profile.get("row_count", 0),
            "column_count": len(profile.get("columns", [])),
            "role_counts": role_counts,
            "partitions_scanned": profile.get("partitions_scanned", []),
            "missing_partitions": profile.get("missing_partitions", []),
            "sample_ratio": profile.get("sample_ratio", 1.0),
            "row_count_exact": profile.get("row_count_exact", True),
            "dataset_ref": dataset_ref,
        }
    )

    # Step 2: Planner (guided decoding + deterministic code validator)
    _emit({"step": "plan", "status": "running", "goal": goal, "use_llm": use_llm})
    t1 = time.perf_counter()
    plan_report = await asyncio.to_thread(
        build_plan,
        profile,
        goal=goal,
        llm_client=client,
        use_llm=use_llm,
        user_id=user_id,
        session_id=sid,
    )
    _emit(
        {
            "step": "plan",
            "status": "done",
            "elapsed_ms": round((time.perf_counter() - t1) * 1000, 1),
            "source": plan_report.source,
            "error": plan_report.error,
            "accepted": plan_report.accepted,
            "rejected": plan_report.rejected,
            "total_proposed": plan_report.total_proposed,
            "valid_rate": round(plan_report.valid_rate, 3),
            "debug": plan_report.debug,
        }
    )

    # Steps 3 & 4: Workers (Engine -> ChartSpec -> LLM -> Number Guard -> Fallback)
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
                on_event=_emit,
            )

    raw_findings = await asyncio.gather(*[_bounded_worker(item) for item in plan_report.accepted])

    # Step 5: Synthesize (dedup + rank by signal_score)
    _emit({"step": "synthesize", "status": "running", "candidate_count": len(raw_findings)})
    t2 = time.perf_counter()
    synth = synthesize_findings(list(raw_findings))
    _emit(
        {
            "step": "synthesize",
            "status": "done",
            "elapsed_ms": round((time.perf_counter() - t2) * 1000, 1),
            "total": synth["stats"]["total"],
            "verified": synth["stats"]["verified"],
            "fallback_template": synth["stats"]["fallback_template"],
            "ranking": [
                {
                    "finding_id": f["finding_id"],
                    "analysis_type": f["analysis"]["type"],
                    "signal_score": f["signal_score"],
                    "direction": f.get("direction"),
                    "narrative_status": f["narrative_status"],
                    "engine": f["provenance"]["engine"],
                    "title": f["chart"].get("title", f["analysis"]["type"]),
                }
                for f in synth["findings"]
            ],
        }
    )

    return {
        "session_id": sid,
        "dataset_ref": dataset_ref,
        "profile": profile,
        "plan": {
            "accepted": plan_report.accepted,
            "rejected": plan_report.rejected,
            "valid_rate": round(plan_report.valid_rate, 3),
            "source": plan_report.source,
            "error": plan_report.error,
        },
        "findings": synth["findings"],
        "summary": synth["summary"],
        "narrative_stats": synth["stats"],
        "trace": trace,
        "total_elapsed_ms": round((time.perf_counter() - t_total) * 1000, 1),
    }
