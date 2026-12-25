"""FastAPI REST API for AutoEDA MVP."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from autoeda_harness.config import get_settings
from autoeda_harness.gateway import AIGateway
from autoeda_harness.llm_client import LLMClient
from autoeda_harness.tracing import AuditCollector

from agent.pipeline import analyze
from conversation.orchestrator import ConversationOrchestrator
from engine.router import EngineRouter
from mcp_data import MCPDataClient
from profiler.profiler import DatasetProfiler
from report.service import ReportConflictError, ReportService
from session.cache import ResultCache
from session.manager import SessionManager

app = FastAPI(title="AutoEDA MVP API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173", "*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

DATA_DIR = Path(os.getenv("DATA_DIR", "data"))
settings = get_settings()
gateway = AIGateway.from_settings(settings)
audit_collector = AuditCollector()
router = EngineRouter(data_dir=DATA_DIR)
profiler = DatasetProfiler(router=router)
data_client = MCPDataClient(router=router, profiler=profiler)
cache = ResultCache()
llm_client = LLMClient(settings=settings, gateway=gateway, audit=audit_collector)
sessions = SessionManager(router=router, profiler=profiler, data_client=data_client, cache=cache, llm_client=llm_client)
report_service = ReportService()
conversations = ConversationOrchestrator(
    report_service=report_service,
    session_manager=sessions,
    router=router,
    data_client=data_client,
    cache=cache,
    llm_client=llm_client,
)


class ProfileRequest(BaseModel):
    dataset_ref: dict[str, Any]
    force_refresh: bool = False


class AnalyzeRequest(BaseModel):
    dataset_ref: dict[str, Any]
    goal: str = "Find the strongest anomalies, trends, correlations, and segment differences."
    use_llm: bool = True


class CreateSessionRequest(BaseModel):
    dataset_ref: dict[str, Any]
    goal: str = "Find the strongest anomalies, trends, correlations, and segment differences."
    use_llm: bool = True


class DrillRequest(BaseModel):
    finding_id: str
    add_filters: list[dict[str, Any]] = Field(default_factory=list)
    split_by: str | None = None
    compare_dimension: str | None = None
    use_llm: bool = True


class CreateReportRequest(BaseModel):
    session_id: str | None = None
    dataset_ref: dict[str, Any] | None = None
    goal: str = "Find the strongest anomalies, trends, correlations, and segment differences."
    use_llm: bool = True


class PatchReportRequest(BaseModel):
    base_version: int
    pin_finding_id: str | None = None
    unpin_finding_id: str | None = None
    hide_finding_id: str | None = None
    unhide_finding_id: str | None = None
    reorder_finding_ids: list[str] | None = None
    note: dict[str, str] | None = None


class AskTurnRequest(BaseModel):
    user_text: str
    base_version: int | None = None
    focus_finding_id: str | None = None
    use_llm: bool = True


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "service": "autoeda-mvp"}


@app.get("/audit")
def get_audit_summary() -> dict[str, Any]:
    return {
        "llm_audit": audit_collector.summary(),
        "gateway": gateway.usage_snapshot(),
        "mcp_tool_calls": len(data_client.audit_log),
    }


@app.get("/datasets")
def list_demo_datasets() -> list[dict[str, Any]]:
    pq_path = str((DATA_DIR / "sessions_pq").resolve())
    return [
        {"name": "events_daily", "label": "events_daily (Doris · time-series)", "dataset_ref": {"kind": "doris", "db": "demo", "table": "events_daily"}},
        {"name": "users_wide", "label": "users_wide (Doris · 200 cols)", "dataset_ref": {"kind": "doris", "db": "demo", "table": "users_wide"}},
        {"name": "transactions", "label": "transactions (Doris · skewed/cat)", "dataset_ref": {"kind": "doris", "db": "demo", "table": "transactions"}},
        {"name": "sessions_pq", "label": "sessions_pq (Parquet · partitioned)", "dataset_ref": {"kind": "parquet", "path": pq_path}},
        {"name": "noise_only", "label": "noise_only (Doris · negative control)", "dataset_ref": {"kind": "doris", "db": "demo", "table": "noise_only"}},
    ]


@app.post("/profile")
def post_profile(req: ProfileRequest) -> dict[str, Any]:
    try:
        return profiler.profile(req.dataset_ref, force_refresh=req.force_refresh)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/analyze")
async def post_analyze(
    req: AnalyzeRequest,
    x_user_id: str | None = Header(default="user_alice", alias="X-User-Id"),
) -> dict[str, Any]:
    try:
        return await analyze(
            req.dataset_ref,
            goal=req.goal,
            user_id=x_user_id or "user_alice",
            use_llm=req.use_llm,
            router=router,
            profiler=profiler,
            data_client=data_client,
            llm_client=llm_client if req.use_llm else None,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/sessions")
async def create_session(
    req: CreateSessionRequest,
    x_user_id: str | None = Header(default="user_alice", alias="X-User-Id"),
) -> dict[str, Any]:
    try:
        return await sessions.open_session(
            req.dataset_ref,
            goal=req.goal,
            user_id=x_user_id or "user_alice",
            use_llm=req.use_llm,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/sessions/stream")
async def stream_session(
    req: CreateSessionRequest,
    x_user_id: str | None = Header(default="user_alice", alias="X-User-Id"),
) -> StreamingResponse:
    """SSE endpoint streaming real-time AutoEDA step events and final session payload."""
    user_id = x_user_id or "user_alice"
    queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

    def _on_event(event: dict[str, Any]) -> None:
        queue.put_nowait(("trace", event))

    async def _runner() -> None:
        try:
            sess = await sessions.open_session(
                req.dataset_ref,
                goal=req.goal,
                user_id=user_id,
                use_llm=req.use_llm,
                on_event=_on_event,
            )
            queue.put_nowait(("complete", sess))
        except Exception as exc:
            queue.put_nowait(("error", {"detail": str(exc)}))
        finally:
            queue.put_nowait(None)

    async def _event_gen():
        task = asyncio.create_task(_runner())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                event_name, payload = item
                yield f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(
        _event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/sessions/{session_id}")
def get_session(session_id: str) -> dict[str, Any]:
    try:
        return sessions.get_session(session_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/sessions/{session_id}/drill")
async def drill_session(session_id: str, req: DrillRequest) -> dict[str, Any]:
    try:
        return await sessions.drill(
            session_id,
            finding_id=req.finding_id,
            add_filters=req.add_filters,
            split_by=req.split_by,
            compare_dimension=req.compare_dimension,
            use_llm=req.use_llm,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/sessions/{session_id}")
def delete_session(session_id: str) -> dict[str, Any]:
    try:
        return sessions.close_session(session_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# --- Report Versioning & Conversational Follow-up Endpoints ---


@app.post("/reports")
async def create_report(
    req: CreateReportRequest,
    x_user_id: str | None = Header(default="user_alice", alias="X-User-Id"),
) -> dict[str, Any]:
    user_id = x_user_id or "user_alice"
    try:
        if req.session_id:
            sess = sessions.get_session(req.session_id)
        elif req.dataset_ref:
            sess = await sessions.open_session(
                req.dataset_ref,
                goal=req.goal,
                user_id=user_id,
                use_llm=req.use_llm,
            )
        else:
            raise HTTPException(status_code=400, detail="Provide either session_id or dataset_ref.")
        return report_service.create_from_session(sess, user_id=user_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/reports/{report_id}")
def get_report(report_id: str, version: int | None = None) -> dict[str, Any]:
    try:
        return report_service.get_report(report_id, version=version)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.patch("/reports/{report_id}")
def patch_report(
    report_id: str,
    req: PatchReportRequest,
    x_user_id: str | None = Header(default="user_alice", alias="X-User-Id"),
) -> dict[str, Any]:
    try:
        return report_service.patch_report(
            report_id,
            base_version=req.base_version,
            user_id=x_user_id or "user_alice",
            pin_finding_id=req.pin_finding_id,
            unpin_finding_id=req.unpin_finding_id,
            hide_finding_id=req.hide_finding_id,
            unhide_finding_id=req.unhide_finding_id,
            reorder_finding_ids=req.reorder_finding_ids,
            note=req.note,
        )
    except ReportConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/reports/{report_id}/diff")
def diff_report(report_id: str, from_version: int = 1, to_version: int | None = None) -> dict[str, Any]:
    try:
        latest = report_service.store.latest_version_number(report_id)
        if latest is None:
            raise KeyError(f"Report not found: {report_id}")
        target = to_version if to_version is not None else latest
        return report_service.diff_versions(report_id, from_version, target)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/reports/{report_id}/turns")
async def post_report_turn(
    report_id: str,
    req: AskTurnRequest,
    x_user_id: str | None = Header(default="user_alice", alias="X-User-Id"),
) -> dict[str, Any]:
    try:
        return await conversations.ask(
            report_id,
            user_text=req.user_text,
            base_version=req.base_version,
            focus_finding_id=req.focus_finding_id,
            user_id=x_user_id or "user_alice",
            use_llm=req.use_llm,
        )
    except ReportConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/reports/{report_id}/turns/stream")
async def stream_report_turn(
    report_id: str,
    req: AskTurnRequest,
    x_user_id: str | None = Header(default="user_alice", alias="X-User-Id"),
) -> StreamingResponse:
    user_id = x_user_id or "user_alice"
    queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

    def _on_event(event: dict[str, Any]) -> None:
        queue.put_nowait(("trace", event))

    async def _runner() -> None:
        try:
            payload = await conversations.ask(
                report_id,
                user_text=req.user_text,
                base_version=req.base_version,
                focus_finding_id=req.focus_finding_id,
                user_id=user_id,
                use_llm=req.use_llm,
                on_event=_on_event,
            )
            queue.put_nowait(("complete", payload))
        except Exception as exc:
            queue.put_nowait(("error", {"detail": str(exc)}))
        finally:
            queue.put_nowait(None)

    async def _event_gen():
        task = asyncio.create_task(_runner())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                ev_name, data = item
                yield f"event: {ev_name}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(
        _event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/reports/{report_id}/turns/{turn_id}/confirm")
async def confirm_report_turn(
    report_id: str,
    turn_id: str,
    x_user_id: str | None = Header(default="user_alice", alias="X-User-Id"),
) -> dict[str, Any]:
    try:
        return await conversations.confirm_turn(
            report_id,
            turn_id,
            user_id=x_user_id or "user_alice",
        )
    except ReportConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
