"""Engine router: backend selection, SQL rendering, EXPLAIN guard, sampling, and 5 analysis runners."""
from __future__ import annotations

import itertools
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader

from .backends.base import Backend
from .backends.doris import DorisBackend
from .backends.duckdb_exact import DuckDBExactBackend
from .backends.spark import SparkLocalBackend
from .stats import (
    compute_anomaly_stats,
    compute_contribution_stats,
    compute_correlation_stats,
    compute_distribution_stats,
    compute_segment_compare_stats,
    compute_trend_stats,
)

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _safe_ident(name: str) -> str:
    if not _IDENT_RE.match(name):
        raise ValueError(f"Invalid SQL identifier: {name!r}")
    return name


def _format_literal(val: Any) -> str:
    if val is None:
        return "NULL"
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    if isinstance(val, (int, float)):
        return str(val)
    escaped = str(val).replace("'", "''")
    return f"'{escaped}'"


def build_where_clause(
    dataset_ref: dict[str, Any],
    filters: list[dict[str, Any]] | None = None,
    *,
    sample_ratio: float = 1.0,
    sample_seed: int = 42,
    engine: str = "duckdb",
) -> str:
    clauses: list[str] = []
    parts = dataset_ref.get("partitions") or {}
    for col, bounds in parts.items():
        sc = _safe_ident(col)
        if isinstance(bounds, (list, tuple)) and len(bounds) == 2:
            lo, hi = bounds
            clauses.append(f"CAST({sc} AS VARCHAR) BETWEEN {_format_literal(lo)} AND {_format_literal(hi)}")

    for f in filters or []:
        col = _safe_ident(str(f["col"]))
        op = str(f["op"]).lower()
        val = f["value"]
        if op not in {"=", "!=", ">", ">=", "<", "<=", "in"}:
            raise ValueError(f"Unsupported filter operator: {op!r}")
        if op == "in":
            vals = ", ".join(_format_literal(v) for v in val)
            clauses.append(f"{col} IN ({vals})")
        else:
            clauses.append(f"{col} {op} {_format_literal(val)}")

    if 0.0 < sample_ratio < 1.0:
        # Deterministic portable sampling clause (hash-independent fallback to random())
        if engine == "duckdb":
            # Modulo on rowid-free deterministic fallback via hash works cleanly if needed; simple bernoulli:
            clauses.append(f"random() < {sample_ratio:.6f}")
        elif engine == "spark":
            clauses.append(f"rand({sample_seed}) < {sample_ratio:.6f}")
        else:
            clauses.append(f"RAND({sample_seed}) < {sample_ratio:.6f}")

    return " AND ".join(clauses)


def _dialect_exprs(engine: str, column: str, time_col: str | None = None, grain: str = "day") -> dict[str, str]:
    if engine == "doris":
        exprs = {
            "approx_distinct_expr": f"APPROX_COUNT_DISTINCT({column})",
            "p05_expr": f"PERCENTILE_APPROX(CAST({column} AS DOUBLE), 0.05)",
            "p25_expr": f"PERCENTILE_APPROX(CAST({column} AS DOUBLE), 0.25)",
            "p50_expr": f"PERCENTILE_APPROX(CAST({column} AS DOUBLE), 0.50)",
            "p75_expr": f"PERCENTILE_APPROX(CAST({column} AS DOUBLE), 0.75)",
            "p95_expr": f"PERCENTILE_APPROX(CAST({column} AS DOUBLE), 0.95)",
            "p99_expr": f"PERCENTILE_APPROX(CAST({column} AS DOUBLE), 0.99)",
        }
    elif engine == "spark":
        exprs = {
            "approx_distinct_expr": f"APPROX_COUNT_DISTINCT({column})",
            "p05_expr": f"PERCENTILE_APPROX(CAST({column} AS DOUBLE), 0.05)",
            "p25_expr": f"PERCENTILE_APPROX(CAST({column} AS DOUBLE), 0.25)",
            "p50_expr": f"PERCENTILE_APPROX(CAST({column} AS DOUBLE), 0.50)",
            "p75_expr": f"PERCENTILE_APPROX(CAST({column} AS DOUBLE), 0.75)",
            "p95_expr": f"PERCENTILE_APPROX(CAST({column} AS DOUBLE), 0.95)",
            "p99_expr": f"PERCENTILE_APPROX(CAST({column} AS DOUBLE), 0.99)",
        }
    else:
        exprs = {
            "approx_distinct_expr": f"COUNT(DISTINCT {column})",
            "p05_expr": f"QUANTILE_CONT(CAST({column} AS DOUBLE), 0.05)",
            "p25_expr": f"QUANTILE_CONT(CAST({column} AS DOUBLE), 0.25)",
            "p50_expr": f"QUANTILE_CONT(CAST({column} AS DOUBLE), 0.50)",
            "p75_expr": f"QUANTILE_CONT(CAST({column} AS DOUBLE), 0.75)",
            "p95_expr": f"QUANTILE_CONT(CAST({column} AS DOUBLE), 0.95)",
            "p99_expr": f"QUANTILE_CONT(CAST({column} AS DOUBLE), 0.99)",
        }

    if time_col:
        tc = _safe_ident(time_col)
        if grain == "hour":
            if engine == "duckdb":
                exprs["bucket_expr"] = f"STRFTIME(DATE_TRUNC('hour', CAST({tc} AS TIMESTAMP)), '%Y-%m-%d %H:00')"
            elif engine == "spark":
                exprs["bucket_expr"] = f"DATE_FORMAT(DATE_TRUNC('hour', CAST({tc} AS TIMESTAMP)), 'yyyy-MM-dd HH:00')"
            else:
                exprs["bucket_expr"] = f"DATE_FORMAT(CAST({tc} AS DATETIME), '%Y-%m-%d %H:00')"
        elif grain == "week":
            if engine == "duckdb":
                exprs["bucket_expr"] = f"STRFTIME(DATE_TRUNC('week', CAST({tc} AS DATE)), '%Y-%m-%d')"
            elif engine == "spark":
                exprs["bucket_expr"] = f"DATE_FORMAT(DATE_TRUNC('week', CAST({tc} AS DATE)), 'yyyy-MM-dd')"
            else:
                exprs["bucket_expr"] = f"DATE_FORMAT(DATE_TRUNC(CAST({tc} AS DATE), 'week'), '%Y-%m-%d')"
        else:
            if engine == "duckdb":
                exprs["bucket_expr"] = f"STRFTIME(DATE_TRUNC('day', CAST({tc} AS DATE)), '%Y-%m-%d')"
            elif engine == "spark":
                exprs["bucket_expr"] = f"DATE_FORMAT(CAST({tc} AS DATE), 'yyyy-MM-dd')"
            else:
                exprs["bucket_expr"] = f"DATE_FORMAT(CAST({tc} AS DATE), '%Y-%m-%d')"
    return exprs


@dataclass
class AnalysisOutput:
    analysis_type: str
    params: dict[str, Any]
    filters: list[dict[str, Any]]
    stats: dict[str, Any]
    numbers: dict[str, Any]
    signal_score: float
    direction: str
    provenance: dict[str, Any]
    explain_warnings: list[str]
    sql: str = ""
    sample_ratio: float = 1.0


class EngineRouter:
    """Routes analyses across Doris, Spark, and DuckDB oracle with EXPLAIN guard & sampling."""

    def __init__(
        self,
        *,
        data_dir: Path | str = "data",
        doris_to_spark_rows: int = 5_000_000,
        sampling_threshold_rows: int = 2_000_000,
        default_sample_ratio: float = 0.2,
        prefer_duckdb: bool = False,
        doris_backend: DorisBackend | None = None,
        spark_backend: SparkLocalBackend | None = None,
        duckdb_backend: DuckDBExactBackend | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.doris_to_spark_rows = doris_to_spark_rows
        self.sampling_threshold_rows = sampling_threshold_rows
        self.default_sample_ratio = default_sample_ratio
        self.prefer_duckdb = prefer_duckdb
        self._env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)), autoescape=False)
        self.duckdb = duckdb_backend or DuckDBExactBackend(data_dir=self.data_dir)
        self.doris = doris_backend or DorisBackend()
        self.spark = spark_backend or SparkLocalBackend(data_dir=self.data_dir)
        self._doris_up: bool | None = None

    def _doris_available(self) -> bool:
        if self._doris_up is None:
            self._doris_up = self.doris.is_available()
        return self._doris_up

    def select_backend(self, dataset_ref: dict[str, Any], *, force_engine: str | None = None) -> Backend:
        if force_engine == "duckdb":
            return self.duckdb
        if force_engine == "doris":
            return self.doris
        if force_engine == "spark":
            return self.spark
        if self.prefer_duckdb:
            return self.duckdb

        kind = dataset_ref["kind"]
        if kind == "parquet":
            # Use Spark when PySpark is importable and row count is large; otherwise DuckDB
            est = self.duckdb.estimate_rows(dataset_ref)
            if est >= self.doris_to_spark_rows:
                try:
                    import pyspark  # noqa: F401

                    return self.spark
                except ImportError:
                    return self.duckdb
            return self.duckdb

        # Doris dataset
        if self._doris_available():
            est = self.doris.estimate_rows(dataset_ref)
            if est >= self.doris_to_spark_rows:
                try:
                    import pyspark  # noqa: F401

                    return self.spark
                except ImportError:
                    return self.doris
            return self.doris
        return self.duckdb

    def _render(self, template_name: str, **kwargs: Any) -> str:
        return self._env.get_template(template_name).render(**kwargs)

    def _guard_and_execute(
        self,
        backend: Backend,
        sql: str,
        *,
        rows_scanned: int,
        sample_ratio: float,
        approx: bool,
    ) -> tuple[Any, list[str]]:
        warnings: list[str] = []
        try:
            plan = backend.explain(sql)
            warnings.extend(plan.warnings)
        except Exception as exc:
            warnings.append(f"EXPLAIN skipped: {exc}")
        res = backend.execute(
            sql,
            rows_scanned_hint=rows_scanned,
            sample_ratio=sample_ratio,
            approx=approx,
        )
        return res, warnings

    def run_analysis(
        self,
        dataset_ref: dict[str, Any],
        analysis_type: str,
        params: dict[str, Any],
        *,
        filters: list[dict[str, Any]] | None = None,
        sample_ratio: float | None = None,
        force_engine: str | None = None,
        sample_seed: int = 42,
    ) -> AnalysisOutput:
        backend = self.select_backend(dataset_ref, force_engine=force_engine)
        est_rows = backend.estimate_rows(dataset_ref)
        if sample_ratio is None:
            effective_sample = (
                self.default_sample_ratio if est_rows > self.sampling_threshold_rows and force_engine != "duckdb" else 1.0
            )
        else:
            effective_sample = float(sample_ratio)

        source = backend.table_expr(dataset_ref)
        where_clause = build_where_clause(
            dataset_ref,
            filters,
            sample_ratio=effective_sample,
            sample_seed=sample_seed,
            engine=backend.name,
        )
        approx = backend.supports_approx or effective_sample < 1.0
        rows_scanned = int(est_rows * effective_sample)

        if analysis_type == "distribution":
            col = _safe_ident(params["column"])
            exprs = _dialect_exprs(backend.name, col)
            sql = self._render("distribution.sql.j2", source=source, column=col, where_clause=where_clause, **exprs)
            res, warnings = self._guard_and_execute(
                backend, sql, rows_scanned=rows_scanned, sample_ratio=effective_sample, approx=approx
            )
            summary = res.rows[0] if res.rows else {}
            hist_rows: list[dict[str, Any]] = []
            min_v = summary.get("min_val")
            max_v = summary.get("max_val")
            if min_v is not None and max_v is not None and float(max_v) > float(min_v):
                bins = 12
                width = (float(max_v) - float(min_v)) / bins
                h_sql = self._render(
                    "histogram.sql.j2",
                    source=source,
                    column=col,
                    min_val=float(min_v),
                    bin_width=width,
                    bins=bins,
                    where_clause=where_clause,
                )
                h_res = backend.execute(h_sql, rows_scanned_hint=rows_scanned, sample_ratio=effective_sample, approx=approx)
                hist_rows = h_res.rows
            stats = compute_distribution_stats(summary, hist_rows, approx=approx, sample_ratio=effective_sample)

        elif analysis_type == "correlation":
            cols = [_safe_ident(c) for c in params["columns"][:12]]
            pairs = list(itertools.combinations(range(len(cols)), 2))
            sql = self._render("correlation.sql.j2", source=source, columns=cols, pairs=pairs, where_clause=where_clause)
            res, warnings = self._guard_and_execute(
                backend, sql, rows_scanned=rows_scanned, sample_ratio=effective_sample, approx=approx
            )
            row = res.rows[0] if res.rows else {}
            stats = compute_correlation_stats(row, cols, pairs, approx=approx, sample_ratio=effective_sample)

        elif analysis_type == "segment_compare":
            measure = _safe_ident(params["measure"])
            dimension = _safe_ident(params["dimension"])
            agg = params.get("agg", "mean")
            sql = self._render(
                "segment_compare.sql.j2",
                source=source,
                measure=measure,
                dimension=dimension,
                where_clause=where_clause,
            )
            res, warnings = self._guard_and_execute(
                backend, sql, rows_scanned=rows_scanned, sample_ratio=effective_sample, approx=approx
            )
            stats = compute_segment_compare_stats(res.rows, agg=agg, approx=approx, sample_ratio=effective_sample)

        elif analysis_type == "anomaly":
            time_col = _safe_ident(params["time_col"])
            measure = _safe_ident(params["measure"])
            grain = params.get("grain", "day")
            split_by = _safe_ident(params["split_by"]) if params.get("split_by") else None
            exprs = _dialect_exprs(backend.name, measure, time_col=time_col, grain=grain)
            sql = self._render(
                "anomaly.sql.j2",
                source=source,
                measure=measure,
                split_by=split_by,
                bucket_expr=exprs["bucket_expr"],
                where_clause=where_clause,
            )
            res, warnings = self._guard_and_execute(
                backend, sql, rows_scanned=rows_scanned, sample_ratio=effective_sample, approx=approx
            )
            rows_for_stats = res.rows
            if split_by:
                # Focus on the split value with the strongest peak anomaly
                grouped: dict[str, list[dict[str, Any]]] = {}
                for r in res.rows:
                    grouped.setdefault(str(r["split_val"]), []).append(r)
                best_stats = None
                best_split = None
                for sval, srows in grouped.items():
                    cand = compute_anomaly_stats(srows, grain=grain, approx=approx, sample_ratio=effective_sample)
                    if best_stats is None or cand["signal_score"] > best_stats["signal_score"]:
                        best_stats = cand
                        best_split = sval
                stats = best_stats or compute_anomaly_stats([], grain=grain, approx=approx, sample_ratio=effective_sample)
                stats["best_split"] = best_split
            else:
                stats = compute_anomaly_stats(rows_for_stats, grain=grain, approx=approx, sample_ratio=effective_sample)

        elif analysis_type == "trend":
            time_col = _safe_ident(params["time_col"])
            measure = _safe_ident(params["measure"])
            grain = params.get("grain", "day")
            exprs = _dialect_exprs(backend.name, measure, time_col=time_col, grain=grain)
            sql = self._render(
                "trend.sql.j2",
                source=source,
                measure=measure,
                bucket_expr=exprs["bucket_expr"],
                where_clause=where_clause,
            )
            res, warnings = self._guard_and_execute(
                backend, sql, rows_scanned=rows_scanned, sample_ratio=effective_sample, approx=approx
            )
            stats = compute_trend_stats(res.rows, approx=approx, sample_ratio=effective_sample)

        elif analysis_type == "contribution":
            time_col = _safe_ident(params["time_col"])
            measure = _safe_ident(params["measure"])
            dimension = _safe_ident(params["dimension"])
            split_at = str(params["split_at"])
            agg = params.get("agg", "mean")
            sql = self._render(
                "contribution.sql.j2",
                source=source,
                measure=measure,
                dimension=dimension,
                time_col=time_col,
                split_at_literal=_format_literal(split_at),
                where_clause=where_clause,
            )
            res, warnings = self._guard_and_execute(
                backend, sql, rows_scanned=rows_scanned, sample_ratio=effective_sample, approx=approx
            )
            stats = compute_contribution_stats(res.rows, agg=agg, approx=approx, sample_ratio=effective_sample)

        else:
            raise ValueError(f"Unsupported analysis type: {analysis_type!r}")

        provenance = {
            "engine": res.engine,
            "sql_hash": res.sql_hash,
            "rows_scanned": int(res.rows_scanned),
            "cache_hit": False,
            "elapsed_ms": round(res.elapsed_ms, 2),
            "sql": res.sql,
            "sample_method": "bernoulli" if effective_sample < 1.0 else "none",
        }
        return AnalysisOutput(
            analysis_type=analysis_type,
            params=params,
            filters=list(filters or []),
            stats=stats,
            numbers=stats["numbers"],
            signal_score=float(stats["signal_score"]),
            direction=str(stats["direction"]),
            provenance=provenance,
            explain_warnings=warnings,
            sql=res.sql,
            sample_ratio=effective_sample,
        )

    def run_topk(
        self,
        dataset_ref: dict[str, Any],
        column: str,
        *,
        k: int = 10,
        filters: list[dict[str, Any]] | None = None,
        force_engine: str | None = None,
    ) -> list[dict[str, Any]]:
        backend = self.select_backend(dataset_ref, force_engine=force_engine)
        col = _safe_ident(column)
        where_clause = build_where_clause(dataset_ref, filters, engine=backend.name)
        sql = self._render("topk.sql.j2", source=backend.table_expr(dataset_ref), column=col, k=k, where_clause=where_clause)
        res = backend.execute(sql, approx=False)
        return [{"value": r["value"], "count": int(r["cnt"])} for r in res.rows]
