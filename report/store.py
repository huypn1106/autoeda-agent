"""Report & Turn persistence (Postgres primary, in-memory/JSON fallback)."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any


class ReportStore:
    """Immutable versioned report store with optional Postgres persistence."""

    def __init__(self, pg_dsn: str | None = None, local_dir: Path | str = "data/_reports") -> None:
        self.pg_dsn = pg_dsn or os.getenv("POSTGRES_DSN", "postgresql://autoeda:autoeda@127.0.0.1:5432/autoeda")
        self.local_dir = Path(local_dir)
        self._reports: dict[str, dict[int, dict[str, Any]]] = {}
        self._findings: dict[str, dict[str, dict[str, Any]]] = {}  # report_id -> finding_id -> Finding
        self._profiles: dict[str, dict[str, Any]] = {}  # report_id -> profile
        self._turns: dict[str, list[dict[str, Any]]] = {}  # report_id -> list[Turn]
        self._pending_actions: dict[str, dict[str, Any]] = {}  # turn_id -> pending execution payload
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

    def _ensure_tables(self, conn: Any) -> None:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS reports (
                    report_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    dataset_ref JSONB NOT NULL,
                    latest_version INTEGER NOT NULL DEFAULT 1,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );
                CREATE TABLE IF NOT EXISTS report_versions (
                    report_id TEXT NOT NULL REFERENCES reports(report_id) ON DELETE CASCADE,
                    version INTEGER NOT NULL,
                    parent_version INTEGER,
                    change_kind TEXT NOT NULL DEFAULT 'initial',
                    created_by_turn TEXT,
                    version_json JSONB NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    PRIMARY KEY (report_id, version)
                );
                CREATE TABLE IF NOT EXISTS turns (
                    turn_id TEXT PRIMARY KEY,
                    report_id TEXT NOT NULL REFERENCES reports(report_id) ON DELETE CASCADE,
                    base_version INTEGER NOT NULL,
                    new_version INTEGER,
                    status TEXT NOT NULL DEFAULT 'completed',
                    turn_json JSONB NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );
                """
            )

    def save_version(self, report_version: dict[str, Any]) -> None:
        rid = report_version["report_id"]
        ver = int(report_version["version"])
        self._reports.setdefault(rid, {})[ver] = copy.deepcopy(report_version)

        conn = self._pg_conn()
        if conn is not None:
            try:
                self._ensure_tables(conn)
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO reports (report_id, session_id, user_id, dataset_ref, latest_version)
                        VALUES (%s, %s, %s, %s::jsonb, %s)
                        ON CONFLICT (report_id) DO UPDATE SET latest_version = GREATEST(reports.latest_version, EXCLUDED.latest_version)
                        """,
                        (
                            rid,
                            report_version["session_id"],
                            report_version["user_id"],
                            json.dumps(report_version["dataset_ref"]),
                            ver,
                        ),
                    )
                    cur.execute(
                        """
                        INSERT INTO report_versions (report_id, version, parent_version, change_kind, created_by_turn, version_json)
                        VALUES (%s, %s, %s, %s, %s, %s::jsonb)
                        ON CONFLICT (report_id, version) DO NOTHING
                        """,
                        (
                            rid,
                            ver,
                            report_version.get("parent_version"),
                            report_version.get("change_kind", "initial"),
                            report_version.get("created_by_turn"),
                            json.dumps(report_version),
                        ),
                    )
            except Exception:
                self._pg_available = False
            finally:
                conn.close()

    def get_version(self, report_id: str, version: int | None = None) -> dict[str, Any] | None:
        versions = self._reports.get(report_id)
        if versions:
            target = max(versions.keys()) if version is None else version
            found = versions.get(target)
            return copy.deepcopy(found) if found is not None else None
        return None

    def list_versions(self, report_id: str) -> list[dict[str, Any]]:
        versions = self._reports.get(report_id) or {}
        return [copy.deepcopy(versions[v]) for v in sorted(versions.keys())]

    def latest_version_number(self, report_id: str) -> int | None:
        versions = self._reports.get(report_id)
        return max(versions.keys()) if versions else None

    def put_finding(self, report_id: str, finding: dict[str, Any]) -> None:
        self._findings.setdefault(report_id, {})[finding["finding_id"]] = copy.deepcopy(finding)

    def get_finding(self, report_id: str, finding_id: str) -> dict[str, Any] | None:
        f = (self._findings.get(report_id) or {}).get(finding_id)
        return copy.deepcopy(f) if f is not None else None

    def get_all_findings(self, report_id: str) -> dict[str, dict[str, Any]]:
        return copy.deepcopy(self._findings.get(report_id) or {})

    def put_profile(self, report_id: str, profile: dict[str, Any]) -> None:
        self._profiles[report_id] = copy.deepcopy(profile)

    def get_profile(self, report_id: str) -> dict[str, Any] | None:
        p = self._profiles.get(report_id)
        return copy.deepcopy(p) if p is not None else None

    def save_turn(self, turn: dict[str, Any], *, status: str = "completed") -> None:
        rid = turn["report_id"]
        turns = self._turns.setdefault(rid, [])
        existing_idx = next((i for i, t in enumerate(turns) if t["turn_id"] == turn["turn_id"]), None)
        if existing_idx is not None:
            turns[existing_idx] = copy.deepcopy(turn)
        else:
            turns.append(copy.deepcopy(turn))

        conn = self._pg_conn()
        if conn is not None:
            try:
                self._ensure_tables(conn)
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO turns (turn_id, report_id, base_version, new_version, status, turn_json)
                        VALUES (%s, %s, %s, %s, %s, %s::jsonb)
                        ON CONFLICT (turn_id) DO UPDATE SET
                            new_version = EXCLUDED.new_version,
                            status = EXCLUDED.status,
                            turn_json = EXCLUDED.turn_json
                        """,
                        (
                            turn["turn_id"],
                            rid,
                            turn["base_version"],
                            turn.get("new_version"),
                            status,
                            json.dumps(turn),
                        ),
                    )
            except Exception:
                self._pg_available = False
            finally:
                conn.close()

    def list_turns(self, report_id: str) -> list[dict[str, Any]]:
        return copy.deepcopy(self._turns.get(report_id) or [])

    def get_turn(self, report_id: str, turn_id: str) -> dict[str, Any] | None:
        for t in self._turns.get(report_id) or []:
            if t["turn_id"] == turn_id:
                return copy.deepcopy(t)
        return None

    def save_pending_action(self, turn_id: str, payload: dict[str, Any]) -> None:
        self._pending_actions[turn_id] = copy.deepcopy(payload)

    def pop_pending_action(self, turn_id: str) -> dict[str, Any] | None:
        return self._pending_actions.pop(turn_id, None)
