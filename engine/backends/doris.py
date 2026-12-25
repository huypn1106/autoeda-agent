"""Apache Doris execution backend (MySQL protocol + autoeda workload group)."""
from __future__ import annotations

import os
import re
import time
from typing import Any

import pymysql

from .base import Backend, PlanInfo, QueryResult, compute_sql_hash, validate_read_only_sql


class DorisBackend(Backend):
    """Doris backend using workload group 'autoeda'."""

    name = "doris"
    supports_approx = True

    def __init__(
        self,
        host: str | None = None,
        port: int | None = None,
        user: str | None = None,
        password: str | None = None,
        database: str | None = None,
        workload_group: str | None = None,
    ) -> None:
        self.host = host or os.getenv("DORIS_HOST", "127.0.0.1")
        self.port = port or int(os.getenv("DORIS_QUERY_PORT", "9030"))
        self.user = user or os.getenv("DORIS_USER", "root")
        self.password = password if password is not None else os.getenv("DORIS_PASSWORD", "")
        self.database = database or os.getenv("DORIS_DB", "demo")
        self.workload_group = workload_group or os.getenv("DORIS_WORKLOAD_GROUP", "autoeda")

    def _connect(self) -> pymysql.Connection:
        conn = pymysql.connect(
            host=self.host,
            port=self.port,
            user=self.user,
            password=self.password,
            database=self.database,
            autocommit=True,
            connect_timeout=5,
            read_timeout=60,
        )
        with conn.cursor() as cur:
            try:
                cur.execute(f"SET workload_group = '{self.workload_group}'")
            except Exception:
                # Gracefully ignore if Doris version/role does not expose the group yet
                pass
        return conn

    def is_available(self) -> bool:
        try:
            with self._connect() as conn, conn.cursor() as cur:
                cur.execute("SELECT 1")
                return True
        except Exception:
            return False

    def table_expr(self, dataset_ref: dict[str, Any]) -> str:
        return f"`{dataset_ref['db']}`.`{dataset_ref['table']}`"

    def execute(
        self,
        sql: str,
        *,
        rows_scanned_hint: int | None = None,
        sample_ratio: float = 1.0,
        approx: bool = True,
    ) -> QueryResult:
        t0 = time.perf_counter()
        validate_read_only_sql(sql)
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(sql)
            cols = [d[0] for d in (cur.description or [])]
            raw_rows = cur.fetchall()
        elapsed_ms = (time.perf_counter() - t0) * 1000
        rows = [dict(zip(cols, r)) for r in raw_rows]
        return QueryResult(
            columns=cols,
            rows=rows,
            engine=self.name,
            sql=sql,
            sql_hash=compute_sql_hash(sql),
            rows_scanned=rows_scanned_hint if rows_scanned_hint is not None else len(rows),
            elapsed_ms=elapsed_ms,
            approx=approx,
            sample_ratio=sample_ratio,
        )

    def explain(self, sql: str) -> PlanInfo:
        validate_read_only_sql(sql)
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(f"EXPLAIN {sql}")
            raw_plan = "\n".join(str(r[0]) for r in cur.fetchall())
        card_matches = re.findall(r"cardinality=(\d+)", raw_plan)
        estimated_rows = max((int(m) for m in card_matches), default=0)
        warnings: list[str] = []
        is_full_scan = "partitions=0/" not in raw_plan and "predicates:" not in raw_plan.lower()
        if is_full_scan and estimated_rows > 500_000:
            warnings.append("Doris plan scans without selective predicates.")
        return PlanInfo(
            raw_plan=raw_plan,
            estimated_rows=estimated_rows,
            is_full_scan=is_full_scan,
            warnings=warnings,
        )

    def estimate_rows(self, dataset_ref: dict[str, Any]) -> int:
        tbl = self.table_expr(dataset_ref)
        where = _build_partition_where(dataset_ref)
        res = self.execute(f"SELECT COUNT(*) AS cnt FROM {tbl}{where}", approx=False)
        return int(res.rows[0]["cnt"]) if res.rows else 0

    def list_columns(self, dataset_ref: dict[str, Any]) -> list[tuple[str, str]]:
        tbl = self.table_expr(dataset_ref)
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(f"DESCRIBE {tbl}")
            return [(str(r[0]), str(r[1])) for r in cur.fetchall()]

    def list_partitions(self, dataset_ref: dict[str, Any], partition_col: str = "dt") -> list[str]:
        cols = {name for name, _ in self.list_columns(dataset_ref)}
        if partition_col not in cols:
            return ["all"]
        tbl = self.table_expr(dataset_ref)
        res = self.execute(
            f"SELECT DISTINCT CAST({partition_col} AS VARCHAR) AS p FROM {tbl} WHERE {partition_col} IS NOT NULL ORDER BY p",
            approx=False,
        )
        return [str(r["p"]) for r in res.rows]


def _build_partition_where(dataset_ref: dict[str, Any]) -> str:
    parts = dataset_ref.get("partitions") or {}
    clauses = []
    for col, bounds in parts.items():
        if isinstance(bounds, (list, tuple)) and len(bounds) == 2:
            lo, hi = bounds
            clauses.append(f"CAST({col} AS VARCHAR) BETWEEN '{lo}' AND '{hi}'")
    return f" WHERE {' AND '.join(clauses)}" if clauses else ""
