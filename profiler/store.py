"""Profile store (Postgres primary, local JSON file fallback when Postgres is stopped)."""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def make_profile_key(dataset_ref: dict[str, Any]) -> str:
    canonical = json.dumps(dataset_ref, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


class ProfileStore:
    """Stores ProfileV1 keyed by dataset_ref + partitions_scanned."""

    def __init__(self, pg_dsn: str | None = None, local_dir: Path | str = "data/_profiles") -> None:
        self.pg_dsn = pg_dsn or os.getenv("POSTGRES_DSN", "postgresql://autoeda:autoeda@127.0.0.1:5432/autoeda")
        self.local_dir = Path(local_dir)
        self._pg_available: bool | None = None

    def _try_connect(self) -> Any:
        if self._pg_available is False:
            return None
        try:
            import psycopg

            conn = psycopg.connect(self.pg_dsn, connect_timeout=2, autocommit=True)
            self._pg_available = True
            return conn
        except Exception:
            self._pg_available = False
            return None

    def get(self, profile_key: str) -> dict[str, Any] | None:
        conn = self._try_connect()
        if conn is not None:
            with conn, conn.cursor() as cur:
                cur.execute("SELECT profile_json FROM profiles WHERE profile_key = %s", (profile_key,))
                row = cur.fetchone()
                return dict(row[0]) if row else None
        path = self.local_dir / f"{profile_key}.json"
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
        return None

    def put(self, profile_key: str, dataset_ref: dict[str, Any], profile: dict[str, Any]) -> None:
        partitions_key = ",".join(profile.get("partitions_scanned", []))
        conn = self._try_connect()
        if conn is not None:
            with conn, conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO profiles (profile_key, dataset_ref, partitions_key, schema_version, profile_json, computed_at)
                    VALUES (%s, %s::jsonb, %s, %s, %s::jsonb, NOW())
                    ON CONFLICT (profile_key) DO UPDATE SET
                        partitions_key = EXCLUDED.partitions_key,
                        profile_json = EXCLUDED.profile_json,
                        computed_at = NOW()
                    """,
                    (profile_key, json.dumps(dataset_ref), partitions_key, profile["schema_version"], json.dumps(profile)),
                )
            return
        self.local_dir.mkdir(parents=True, exist_ok=True)
        path = self.local_dir / f"{profile_key}.json"
        path.write_text(json.dumps(profile, indent=2), encoding="utf-8")


class ContextSink:
    """Stub sink representing StatsCenter's Context layer."""

    def __init__(self, pg_dsn: str | None = None, local_log: Path | str = "data/_context_sink.jsonl") -> None:
        self.pg_dsn = pg_dsn or os.getenv("POSTGRES_DSN", "postgresql://autoeda:autoeda@127.0.0.1:5432/autoeda")
        self.local_log = Path(local_log)
        self._pg_available: bool | None = None

    def write(self, profile_key: str, dataset_ref: dict[str, Any], profile: dict[str, Any]) -> str:
        dataset_name = (
            f"{dataset_ref['db']}.{dataset_ref['table']}"
            if dataset_ref["kind"] == "doris"
            else str(dataset_ref["path"])
        )
        if self._pg_available is not False:
            try:
                import psycopg

                with psycopg.connect(self.pg_dsn, connect_timeout=2, autocommit=True) as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO context_sink (profile_key, dataset_kind, dataset_name, payload, synced_at)
                            VALUES (%s, %s, %s, %s::jsonb, NOW())
                            """,
                            (profile_key, dataset_ref["kind"], dataset_name, json.dumps(profile)),
                        )
                self._pg_available = True
                return "postgres"
            except Exception:
                self._pg_available = False

        self.local_log.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "profile_key": profile_key,
            "dataset_kind": dataset_ref["kind"],
            "dataset_name": dataset_name,
            "synced_at": datetime.now(timezone.utc).isoformat(),
            "row_count": profile["row_count"],
            "column_count": len(profile["columns"]),
        }
        with self.local_log.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")
        return "local_jsonl"
