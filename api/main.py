"""FastAPI REST API for AutoEDA MVP."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from autoeda_harness.llm_client import LLMClient

from agent.pipeline import analyze
from engine.router import EngineRouter
from profiler.profiler import DatasetProfiler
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
router = EngineRouter(data_dir=DATA_DIR)
profiler = DatasetProfiler(router=router)
cache = ResultCache()
llm_client = LLMClient()
sessions = SessionManager(router=router, profiler=profiler, cache=cache, llm_client=llm_client)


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


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "service": "autoeda-mvp"}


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
