"""Session manager: open / drill / close with Redis result caching."""
from __future__ import annotations

import copy
import json
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from autoeda_harness.llm_client import LLMClient

from agent.pipeline import analyze
from agent.workers.base import run_worker
from agent.workers.handlers import CHART_BUILDERS
from engine.router import EngineRouter
from mcp_data import MCPDataClient
from profiler.profiler import DatasetProfiler
from session.cache import ResultCache, make_result_cache_key


class SessionManager:
    """Manages exploration sessions (in-memory + optional Postgres persistence)."""

    def __init__(
        self,
        *,
        router: EngineRouter | None = None,
        profiler: DatasetProfiler | None = None,
        data_client: MCPDataClient | None = None,
        cache: ResultCache | None = None,
        llm_client: LLMClient | None = None,
        pg_dsn: str | None = None,
    ) -> None:
        self.router = router or EngineRouter(data_dir="data")
        self.profiler = profiler or DatasetProfiler(router=self.router)
        self.data_client = data_client or MCPDataClient(router=self.router, profiler=self.profiler)
        self.cache = cache or ResultCache()
        self.llm_client = llm_client
        self.pg_dsn = pg_dsn or os.getenv("POSTGRES_DSN", "postgresql://autoeda:autoeda@127.0.0.1:5432/autoeda")
        self._sessions: dict[str, dict[str, Any]] = {}
        self._pg_available: bool | None = None

    def _pg_conn(self) -> Any:
        if self._pg_available is False:
            return None
        try:
            import psycopg

            conn = psycopg.connect(self.pg_dsn, connect_timeout=1, autocommit=True)
            self._pg_available = True
            return conn
        except Exception:
            self._pg_available = False
            return None

    def _persist_session(self, sess: dict[str, Any]) -> None:
        conn = self._pg_conn()
        if conn is None:
            return
        with conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO sessions (session_id, user_id, dataset_ref, goal, status)
                VALUES (%s, %s, %s::jsonb, %s, %s)
                ON CONFLICT (session_id) DO UPDATE SET status = EXCLUDED.status
                """,
                (sess["session_id"], sess["user_id"], json.dumps(sess["dataset_ref"]), sess["goal"], sess["status"]),
            )

    def _persist_finding(self, finding: dict[str, Any], parent_finding_id: str | None = None) -> None:
        conn = self._pg_conn()
        if conn is None:
            return
        with conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO findings (finding_id, session_id, parent_finding_id, analysis_type, signal_score, narrative_status, finding_json)
                VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
                ON CONFLICT (finding_id) DO NOTHING
                """,
                (
                    finding["finding_id"],
                    finding["session_id"],
                    parent_finding_id,
                    finding["analysis"]["type"],
                    finding["signal_score"],
                    finding["narrative_status"],
                    json.dumps(finding),
                ),
            )

    async def open_session(
        self,
        dataset_ref: dict[str, Any],
        *,
        goal: str = "Find the strongest anomalies, trends, correlations, and segment differences.",
        user_id: str = "user_alice",
        use_llm: bool = True,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        session_id = f"s_{uuid.uuid4().hex[:8]}"
        res = await analyze(
            dataset_ref,
            goal=goal,
            session_id=session_id,
            user_id=user_id,
            use_llm=use_llm,
            router=self.router,
            profiler=self.profiler,
            data_client=self.data_client,
            llm_client=self.llm_client if use_llm else None,
            on_event=on_event,
        )
        partitions = res["profile"].get("partitions_scanned", [])
        for f in res["findings"]:
            key = make_result_cache_key(
                dataset_ref, f["analysis"]["type"], f["analysis"]["params"], f.get("filters"), partitions
            )
            self.cache.set(key, f)

        sess = {
            "session_id": session_id,
            "user_id": user_id,
            "dataset_ref": dataset_ref,
            "goal": goal,
            "status": "open",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "partitions": partitions,
            "profile": res["profile"],
            "plan": res["plan"],
            "summary": res["summary"],
            "findings": list(res["findings"]),
            "trace": list(res.get("trace", [])),
            "total_elapsed_ms": res.get("total_elapsed_ms", 0.0),
            "drill_links": {},
        }
        self._sessions[session_id] = sess
        self._persist_session(sess)
        for f in sess["findings"]:
            self._persist_finding(f)
        return sess

    def get_session(self, session_id: str) -> dict[str, Any]:
        sess = self._sessions.get(session_id)
        if not sess:
            raise KeyError(f"Session not found: {session_id}")
        return sess

    async def drill(
        self,
        session_id: str,
        *,
        finding_id: str,
        add_filters: list[dict[str, Any]] | None = None,
        split_by: str | None = None,
        compare_dimension: str | None = None,
        use_llm: bool = True,
    ) -> dict[str, Any]:
        """Drill-down reuses the EXACT same worker path with extra filters/params + Redis cache."""
        sess = self.get_session(session_id)
        parent = next((f for f in sess["findings"] if f["finding_id"] == finding_id), None)
        if parent is None:
            raise KeyError(f"Finding {finding_id} not found in session {session_id}")

        atype = parent["analysis"]["type"]
        new_params = copy.deepcopy(parent["analysis"]["params"])
        new_filters = copy.deepcopy(parent.get("filters", [])) + list(add_filters or [])

        if compare_dimension:
            # Switch to segment_compare on the same measure
            measure = new_params.get("measure") or new_params.get("column")
            if measure:
                atype = "segment_compare"
                new_params = {"measure": measure, "dimension": compare_dimension, "agg": "mean"}
        elif split_by:
            if atype == "anomaly":
                new_params["split_by"] = split_by
            else:
                measure = new_params.get("measure") or new_params.get("column")
                if measure:
                    atype = "segment_compare"
                    new_params = {"measure": measure, "dimension": split_by, "agg": "mean"}

        cache_key = make_result_cache_key(
            sess["dataset_ref"], atype, new_params, new_filters, sess.get("partitions")
        )
        cached = self.cache.get(cache_key)
        if cached is not None:
            finding = copy.deepcopy(cached)
            finding["finding_id"] = f"f_{uuid.uuid4().hex[:8]}"
            finding["session_id"] = session_id
            finding["provenance"]["cache_hit"] = True
        else:
            finding = await run_worker(
                analysis_type=atype,
                params=new_params,
                dataset_ref=sess["dataset_ref"],
                session_id=session_id,
                filters=new_filters,
                data_client=self.data_client,
                chart_builder=CHART_BUILDERS[atype],
                llm_client=self.llm_client if use_llm else None,
                use_llm=use_llm,
                user_id=sess["user_id"],
            )
            self.cache.set(cache_key, finding)

        sess["findings"].append(finding)
        sess.setdefault("drill_links", {})[finding["finding_id"]] = finding_id
        self._persist_finding(finding, parent_finding_id=finding_id)
        return finding

    def close_session(self, session_id: str) -> dict[str, Any]:
        sess = self.get_session(session_id)
        sess["status"] = "closed"
        self._persist_session(sess)
        return {"session_id": session_id, "status": "closed"}
