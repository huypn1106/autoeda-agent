"""PySpark local[*] backend for large Parquet datasets (optional dependency)."""
from __future__ import annotations

import hashlib
import time
from pathlib import Path
from typing import Any

from .base import Backend, PlanInfo, QueryResult, compute_sql_hash, validate_read_only_sql
from .duckdb_exact import resolve_parquet_path


class SparkLocalBackend(Backend):
    """PySpark local[*] execution backend."""

    name = "spark"
    supports_approx = True

    def __init__(self, data_dir: Path | str = "data", app_name: str = "autoeda-mvp") -> None:
        self.data_dir = Path(data_dir).resolve()
        self.app_name = app_name
        self._spark: Any = None
        self._registered: dict[str, str] = {}

    def _get_spark(self) -> Any:
        if self._spark is not None:
            return self._spark
        from pyspark.sql import SparkSession  # type: ignore

        self._spark = (
            SparkSession.builder.master("local[*]")
            .appName(self.app_name)
            .config("spark.sql.session.timeZone", "UTC")
            .config("spark.ui.enabled", "false")
            .getOrCreate()
        )
        return self._spark

    def table_expr(self, dataset_ref: dict[str, Any]) -> str:
        raw_path = dataset_ref.get("path") or str(self.data_dir / dataset_ref["table"])
        resolved = resolve_parquet_path(raw_path, self.data_dir)
        view_name = "v_" + hashlib.sha1(resolved.encode("utf-8")).hexdigest()[:10]
        if view_name not in self._registered:
            spark = self._get_spark()
            df = spark.read.parquet(resolved)
            df.createOrReplaceTempView(view_name)
            self._registered[view_name] = resolved
        return view_name

    def execute(
        self,
        sql: str,
        *,
        rows_scanned_hint: int | None = None,
        sample_ratio: float = 1.0,
        approx: bool = True,
    ) -> QueryResult:
        validate_read_only_sql(sql)
        spark = self._get_spark()
        t0 = time.perf_counter()
        df = spark.sql(sql)
        cols = list(df.columns)
        collected = df.collect()
        elapsed_ms = (time.perf_counter() - t0) * 1000
        rows = [dict(zip(cols, list(r))) for r in collected]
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
        spark = self._get_spark()
        df = spark.sql(f"EXPLAIN EXTENDED {sql}")
        raw_plan = "\n".join(str(r[0]) for r in df.collect())
        is_full_scan = "PushedFilters: []" in raw_plan
        warnings = ["Spark plan has no pushed filters."] if is_full_scan else []
        return PlanInfo(raw_plan=raw_plan, estimated_rows=0, is_full_scan=is_full_scan, warnings=warnings)

    def estimate_rows(self, dataset_ref: dict[str, Any]) -> int:
        view = self.table_expr(dataset_ref)
        res = self.execute(f"SELECT COUNT(*) AS cnt FROM {view}", approx=False)
        return int(res.rows[0]["cnt"]) if res.rows else 0

    def list_columns(self, dataset_ref: dict[str, Any]) -> list[tuple[str, str]]:
        view = self.table_expr(dataset_ref)
        spark = self._get_spark()
        return [(f.name, f.dataType.simpleString()) for f in spark.table(view).schema.fields]

    def list_partitions(self, dataset_ref: dict[str, Any], partition_col: str = "dt") -> list[str]:
        cols = {name for name, _ in self.list_columns(dataset_ref)}
        if partition_col not in cols:
            return ["all"]
        view = self.table_expr(dataset_ref)
        res = self.execute(
            f"SELECT DISTINCT CAST({partition_col} AS STRING) AS p FROM {view} WHERE {partition_col} IS NOT NULL ORDER BY p",
            approx=False,
        )
        return [str(r["p"]) for r in res.rows]
