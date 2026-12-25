"""DuckDB exact oracle backend (used for tests, eval, and local fallback)."""
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import duckdb

from .base import Backend, PlanInfo, QueryResult, compute_sql_hash, validate_read_only_sql


def resolve_parquet_path(raw_path: str, base_dir: Path | None = None) -> str:
    """Convert file:// URI or relative path to a DuckDB-friendly absolute path."""
    if raw_path.startswith("file://"):
        parsed = urlparse(raw_path)
        path_str = unquote(parsed.path)
        # Handle Windows URIs like file:///D:/data/foo
        if re.match(r"^/[A-Za-z]:/", path_str):
            path_str = path_str[1:]
        p = Path(path_str)
    else:
        p = Path(raw_path)
    if not p.is_absolute() and base_dir is not None:
        p = (base_dir / p).resolve()
    return p.as_posix()


class DuckDBExactBackend(Backend):
    """Exact computation backend powered by in-process DuckDB."""

    name = "duckdb"
    supports_approx = False

    def __init__(self, data_dir: Path | str = "data", db_path: str = ":memory:", *, max_result_rows: int = 50_000) -> None:
        self.data_dir = Path(data_dir).resolve()
        self.max_result_rows = max_result_rows
        self.con = duckdb.connect(db_path) if db_path == ":memory:" else duckdb.connect(db_path, read_only=True)

    def _source_for_ref(self, dataset_ref: dict[str, Any]) -> str:
        kind = dataset_ref["kind"]
        if kind == "parquet":
            p = resolve_parquet_path(dataset_ref["path"], self.data_dir)
            return f"read_parquet('{p}/**/*.parquet', hive_partitioning=true)"
        # For Doris tables in local oracle/tests, look up matching generated parquet file
        table = dataset_ref["table"]
        parquet_dir = self.data_dir / table
        parquet_file = self.data_dir / f"{table}.parquet"
        if parquet_dir.is_dir():
            p = parquet_dir.as_posix()
            return f"read_parquet('{p}/**/*.parquet', hive_partitioning=true)"
        if parquet_file.is_file():
            return f"read_parquet('{parquet_file.as_posix()}')"
        raise FileNotFoundError(f"DuckDB oracle could not locate local data for {dataset_ref}")

    def table_expr(self, dataset_ref: dict[str, Any]) -> str:
        return self._source_for_ref(dataset_ref)

    def execute(
        self,
        sql: str,
        *,
        rows_scanned_hint: int | None = None,
        sample_ratio: float = 1.0,
        approx: bool = False,
    ) -> QueryResult:
        validate_read_only_sql(sql)
        t0 = time.perf_counter()
        rel = self.con.execute(sql)
        cols = [d[0] for d in (rel.description or [])]
        raw_rows = rel.fetchmany(self.max_result_rows + 1)
        if len(raw_rows) > self.max_result_rows:
            raise ValueError(
                f"Query returned more than max_result_rows={self.max_result_rows}; add aggregation or LIMIT."
            )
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
        rows = self.con.execute(f"EXPLAIN {sql}").fetchall()
        raw_plan = "\n".join(str(r[1]) if len(r) > 1 else str(r[0]) for r in rows)
        is_full_scan = "SEQ_SCAN" in raw_plan.upper() or "READ_PARQUET" in raw_plan.upper()
        warnings: list[str] = []
        if "FILTER" not in raw_plan.upper() and is_full_scan:
            warnings.append("Query appears to scan without partition/row filter.")
        return PlanInfo(raw_plan=raw_plan, estimated_rows=0, is_full_scan=is_full_scan, warnings=warnings)

    def estimate_rows(self, dataset_ref: dict[str, Any]) -> int:
        src = self._source_for_ref(dataset_ref)
        where = _build_partition_where(dataset_ref)
        sql = f"SELECT COUNT(*) AS cnt FROM {src}{where}"
        row = self.con.execute(sql).fetchone()
        return int(row[0]) if row else 0

    def list_columns(self, dataset_ref: dict[str, Any]) -> list[tuple[str, str]]:
        src = self._source_for_ref(dataset_ref)
        rows = self.con.execute(f"DESCRIBE SELECT * FROM {src} LIMIT 0").fetchall()
        return [(str(r[0]), str(r[1])) for r in rows]

    def list_partitions(self, dataset_ref: dict[str, Any], partition_col: str = "dt") -> list[str]:
        cols = {name for name, _ in self.list_columns(dataset_ref)}
        if partition_col not in cols:
            return ["all"]
        src = self._source_for_ref(dataset_ref)
        rows = self.con.execute(
            f"SELECT DISTINCT CAST({partition_col} AS VARCHAR) AS p FROM {src} WHERE {partition_col} IS NOT NULL ORDER BY p"
        ).fetchall()
        return [str(r[0]) for r in rows]


def _build_partition_where(dataset_ref: dict[str, Any]) -> str:
    parts = dataset_ref.get("partitions") or {}
    if not parts:
        return ""
    clauses: list[str] = []
    for col, bounds in parts.items():
        if isinstance(bounds, (list, tuple)) and len(bounds) == 2:
            lo, hi = bounds
            clauses.append(f"CAST({col} AS VARCHAR) BETWEEN '{lo}' AND '{hi}'")
    return f" WHERE {' AND '.join(clauses)}" if clauses else ""
