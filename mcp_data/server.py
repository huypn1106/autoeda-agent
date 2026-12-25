"""In-process MCP Data Server tool layer for EDA.

Agents and conversation handlers call these named tools instead of calling
EngineRouter or DatasetProfiler directly:
- data.profile
- data.run_analysis
- data.topk
- data.estimate_rows

Every call passes through `verify_tool_access(...)` and emits a lightweight audit record.
"""
from __future__ import annotations

import logging
import time
from dataclasses import asdict, dataclass
from typing import Any, Callable

from context.catalog import SemanticCatalog
from engine.router import AnalysisOutput, EngineRouter
from profiler.profiler import DatasetProfiler

from .access import AccessPolicy, CallerContext, dataset_label, verify_tool_access

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ToolCallRecord:
    tool: str
    user_id: str
    agent_name: str
    dataset: str
    allowed: bool
    elapsed_ms: float
    error: str | None = None
    rows_scanned: int | None = None
    engine: str | None = None

    def to_event(self) -> dict[str, Any]:
        return {"step": "mcp_tool", "status": "done" if self.allowed else "denied", **asdict(self)}


class MCPDataClient:
    """Single governed gateway for Data APIs (profile, run_analysis, topk, estimate_rows)."""

    def __init__(
        self,
        *,
        router: EngineRouter,
        profiler: DatasetProfiler | None = None,
        catalog: SemanticCatalog | None = None,
        policy: AccessPolicy | None = None,
        on_tool_call: Callable[[ToolCallRecord], None] | None = None,
    ) -> None:
        self.router = router
        self.profiler = profiler or DatasetProfiler(router=router)
        self.catalog = catalog
        self.policy = policy
        self.on_tool_call = on_tool_call
        self.audit_log: list[ToolCallRecord] = []

    def _record(
        self,
        *,
        tool: str,
        ctx: CallerContext,
        dataset_ref: dict[str, Any],
        allowed: bool,
        elapsed_ms: float,
        error: str | None = None,
        rows_scanned: int | None = None,
        engine: str | None = None,
    ) -> None:
        rec = ToolCallRecord(
            tool=tool,
            user_id=ctx.user_id,
            agent_name=ctx.agent_name,
            dataset=dataset_label(dataset_ref),
            allowed=allowed,
            elapsed_ms=round(elapsed_ms, 2),
            error=error,
            rows_scanned=rows_scanned,
            engine=engine,
        )
        self.audit_log.append(rec)
        logger.debug("mcp_tool %s allowed=%s ds=%s user=%s (%.1f ms)", tool, allowed, rec.dataset, ctx.user_id, elapsed_ms)
        if self.on_tool_call is not None:
            self.on_tool_call(rec)

    def _authorize(
        self,
        tool: str,
        ctx: CallerContext,
        dataset_ref: dict[str, Any],
        *,
        params: dict[str, Any] | None = None,
        filters: list[dict[str, Any]] | None = None,
        columns: list[str] | None = None,
    ) -> None:
        try:
            verify_tool_access(
                ctx,
                tool,
                dataset_ref,
                policy=self.policy,
                params=params,
                filters=filters,
                columns=columns,
            )
        except Exception as exc:
            self._record(
                tool=tool,
                ctx=ctx,
                dataset_ref=dataset_ref,
                allowed=False,
                elapsed_ms=0.0,
                error=str(exc),
            )
            raise

    def profile(
        self,
        dataset_ref: dict[str, Any],
        *,
        caller: CallerContext | None = None,
        force_refresh: bool = False,
        force_engine: str | None = None,
    ) -> dict[str, Any]:
        ctx = caller or CallerContext()
        tool = "data.profile"
        self._authorize(tool, ctx, dataset_ref)
        pii_cols: set[str] | None = None
        if self.catalog is not None:
            ds_sem = self.catalog.get(dataset_label(dataset_ref))
            if ds_sem is not None:
                pii_cols = {name for name, col in ds_sem.columns.items() if col.is_pii}
        t0 = time.perf_counter()
        doc = self.profiler.profile(
            dataset_ref,
            force_refresh=force_refresh,
            force_engine=force_engine,
            pii_columns=pii_cols,
        )
        self._record(
            tool=tool,
            ctx=ctx,
            dataset_ref=dataset_ref,
            allowed=True,
            elapsed_ms=(time.perf_counter() - t0) * 1000,
            rows_scanned=int(doc.get("row_count", 0)),
        )
        return doc

    def run_analysis(
        self,
        dataset_ref: dict[str, Any],
        analysis_type: str,
        params: dict[str, Any],
        *,
        caller: CallerContext | None = None,
        filters: list[dict[str, Any]] | None = None,
        sample_ratio: float | None = None,
        force_engine: str | None = None,
        sample_seed: int = 42,
    ) -> AnalysisOutput:
        ctx = caller or CallerContext()
        tool = "data.run_analysis"
        self._authorize(tool, ctx, dataset_ref, params=params, filters=filters)
        t0 = time.perf_counter()
        out = self.router.run_analysis(
            dataset_ref,
            analysis_type,
            params,
            filters=filters,
            sample_ratio=sample_ratio,
            force_engine=force_engine,
            sample_seed=sample_seed,
        )
        self._record(
            tool=tool,
            ctx=ctx,
            dataset_ref=dataset_ref,
            allowed=True,
            elapsed_ms=(time.perf_counter() - t0) * 1000,
            rows_scanned=int(out.provenance.get("rows_scanned", 0)),
            engine=str(out.provenance.get("engine", "")),
        )
        return out

    def topk(
        self,
        dataset_ref: dict[str, Any],
        column: str,
        *,
        caller: CallerContext | None = None,
        k: int = 10,
        filters: list[dict[str, Any]] | None = None,
        force_engine: str | None = None,
    ) -> list[dict[str, Any]]:
        ctx = caller or CallerContext()
        tool = "data.topk"
        self._authorize(tool, ctx, dataset_ref, filters=filters, columns=[column])
        t0 = time.perf_counter()
        rows = self.router.run_topk(dataset_ref, column, k=k, filters=filters, force_engine=force_engine)
        self._record(
            tool=tool,
            ctx=ctx,
            dataset_ref=dataset_ref,
            allowed=True,
            elapsed_ms=(time.perf_counter() - t0) * 1000,
        )
        return rows

    def estimate_rows(
        self,
        dataset_ref: dict[str, Any],
        *,
        caller: CallerContext | None = None,
        force_engine: str | None = None,
    ) -> dict[str, Any]:
        ctx = caller or CallerContext()
        tool = "data.estimate_rows"
        self._authorize(tool, ctx, dataset_ref)
        t0 = time.perf_counter()
        backend = self.router.select_backend(dataset_ref, force_engine=force_engine)
        try:
            est_rows = int(backend.estimate_rows(dataset_ref))
        except Exception:
            est_rows = 0
        self._record(
            tool=tool,
            ctx=ctx,
            dataset_ref=dataset_ref,
            allowed=True,
            elapsed_ms=(time.perf_counter() - t0) * 1000,
            rows_scanned=est_rows,
            engine=backend.name,
        )
        return {"engine": backend.name, "estimated_rows": est_rows}

    def search_catalog(
        self,
        dataset_ref: dict[str, Any],
        query: str = "",
        *,
        caller: CallerContext | None = None,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        """Data API: search semantic metrics, business aliases, and lineage for a dataset."""
        ctx = caller or CallerContext()
        tool = "catalog.search"
        self._authorize(tool, ctx, dataset_ref)
        t0 = time.perf_counter()
        hits = (
            self.catalog.search(query, dataset=dataset_label(dataset_ref), limit=limit)
            if self.catalog is not None
            else []
        )
        self._record(
            tool=tool,
            ctx=ctx,
            dataset_ref=dataset_ref,
            allowed=True,
            elapsed_ms=(time.perf_counter() - t0) * 1000,
        )
        return hits
