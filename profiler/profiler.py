"""Dataset profiler generating strict Profile JSON v1 with incremental partition awareness."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import re
from typing import Any

from autoeda_harness.gateway import contains_pii
from engine.router import EngineRouter, _safe_ident, build_where_clause

from .roles import infer_column_role, is_numeric_dtype
from .store import ContextSink, ProfileStore, make_profile_key

_SENSITIVE_COL_RE = re.compile(
    r"(phone|mobile|tel|email|mail|cccd|cmnd|ssn|passport|address|addr|password|secret|token|note|comment|message|remark)",
    re.IGNORECASE,
)


def is_sensitive_column(name: str, pii_columns: set[str] | None = None) -> bool:
    if pii_columns and name.lower() in {c.lower() for c in pii_columns}:
        return True
    return bool(_SENSITIVE_COL_RE.search(name))


def _detect_missing_dates(partitions: list[str]) -> list[str]:
    parsed: list[date] = []
    for p in partitions:
        try:
            parsed.append(date.fromisoformat(p))
        except ValueError:
            return []
    if len(parsed) < 2:
        return []
    present = set(parsed)
    missing: list[str] = []
    cur = min(parsed)
    end = max(parsed)
    while cur <= end:
        if cur not in present:
            missing.append(cur.isoformat())
        cur += timedelta(days=1)
    return missing


class DatasetProfiler:
    """Computes, caches, and publishes ProfileV1 documents."""

    def __init__(
        self,
        router: EngineRouter | None = None,
        store: ProfileStore | None = None,
        context_sink: ContextSink | None = None,
    ) -> None:
        self.router = router or EngineRouter()
        self.store = store or ProfileStore()
        self.context_sink = context_sink or ContextSink()

    def profile(
        self,
        dataset_ref: dict[str, Any],
        *,
        force_refresh: bool = False,
        force_engine: str | None = None,
        max_exact_topk: int = 8,
        pii_columns: set[str] | None = None,
    ) -> dict[str, Any]:
        backend = self.router.select_backend(dataset_ref, force_engine=force_engine)
        partitions = backend.list_partitions(dataset_ref, partition_col="dt")
        profile_key = make_profile_key(dataset_ref)

        if not force_refresh:
            cached = self.store.get(profile_key)
            if cached is not None and cached.get("partitions_scanned") == partitions:
                return cached

        cols = backend.list_columns(dataset_ref)
        source = backend.table_expr(dataset_ref)
        where_clause = build_where_clause(dataset_ref, engine=backend.name)
        where_sql = f" WHERE {where_clause}" if where_clause else ""

        row_count = backend.estimate_rows(dataset_ref)
        approx = backend.supports_approx
        distinct_expr = "APPROX_COUNT_DISTINCT" if backend.supports_approx else "COUNT(DISTINCT"
        rel_err = 0.02 if approx else 0.0

        # Build column profiles cleanly; batch basic metrics for wide tables
        col_profiles: list[dict[str, Any]] = []
        batch_size = 25
        for start in range(0, len(cols), batch_size):
            batch = cols[start : start + batch_size]
            select_parts: list[str] = []
            for idx, (col_name, dtype) in enumerate(batch):
                sc = _safe_ident(col_name)
                if backend.supports_approx:
                    select_parts.append(f"{distinct_expr}({sc}) AS d_{idx}")
                else:
                    select_parts.append(f"{distinct_expr} {sc}) AS d_{idx}")
                select_parts.append(f"COUNT({sc}) AS nn_{idx}")
                if is_numeric_dtype(dtype):
                    select_parts.append(f"MIN(CAST({sc} AS DOUBLE)) AS min_{idx}")
                    select_parts.append(f"MAX(CAST({sc} AS DOUBLE)) AS max_{idx}")
                    if backend.supports_approx:
                        select_parts.append(f"PERCENTILE_APPROX(CAST({sc} AS DOUBLE), 0.5) AS p50_{idx}")
                        select_parts.append(f"PERCENTILE_APPROX(CAST({sc} AS DOUBLE), 0.95) AS p95_{idx}")
                    else:
                        select_parts.append(f"QUANTILE_CONT(CAST({sc} AS DOUBLE), 0.5) AS p50_{idx}")
                        select_parts.append(f"QUANTILE_CONT(CAST({sc} AS DOUBLE), 0.95) AS p95_{idx}")
                else:
                    select_parts.append(f"MIN(CAST({sc} AS VARCHAR)) AS min_{idx}")
                    select_parts.append(f"MAX(CAST({sc} AS VARCHAR)) AS max_{idx}")

            sql = f"SELECT {', '.join(select_parts)} FROM {source}{where_sql}"
            row = backend.execute(sql, rows_scanned_hint=row_count, approx=approx).rows[0]

            for idx, (col_name, dtype) in enumerate(batch):
                non_null = int(row.get(f"nn_{idx}") or 0)
                distinct_val = float(row.get(f"d_{idx}") or 0)
                null_rate = round((row_count - non_null) / row_count, 4) if row_count > 0 else 0.0
                is_const = distinct_val <= 1 and non_null > 0
                role = infer_column_role(
                    col_name,
                    dtype,
                    distinct_count=distinct_val,
                    row_count=row_count,
                    is_constant=is_const,
                )

                quantiles: dict[str, Any] = {}
                top_k: list[dict[str, Any]] = []
                if is_numeric_dtype(dtype) and non_null > 0:
                    p50 = row.get(f"p50_{idx}")
                    p95 = row.get(f"p95_{idx}")
                    quantiles = {
                        "p50": {"value": float(p50) if p50 is not None else None, "approx": approx, "error": rel_err if approx else 0.0, "error_unit": "rank"},
                        "p95": {"value": float(p95) if p95 is not None else None, "approx": approx, "error": rel_err if approx else 0.0, "error_unit": "rank"},
                    }

                sensitive_col = is_sensitive_column(col_name, pii_columns)
                if role == "dimension" and not sensitive_col and distinct_val <= 50 and non_null > 0 and len(cols) <= 60:
                    tk_rows = self.router.run_topk(dataset_ref, col_name, k=max_exact_topk, force_engine=backend.name)
                    top_k = [
                        {
                            "value": item["value"],
                            "count": item["count"],
                            "share": round(item["count"] / row_count, 4) if row_count > 0 else 0.0,
                        }
                        for item in tk_rows
                        if not contains_pii(str(item["value"]))
                    ]

                min_raw = row.get(f"min_{idx}")
                max_raw = row.get(f"max_{idx}")
                redact_minmax = (not is_numeric_dtype(dtype)) and (
                    sensitive_col
                    or role == "id"
                    or (min_raw is not None and contains_pii(str(min_raw)))
                    or (max_raw is not None and contains_pii(str(max_raw)))
                )
                col_profiles.append(
                    {
                        "name": col_name,
                        "dtype": dtype,
                        "role": role,
                        "null_rate": null_rate,
                        "distinct_count": {
                            "value": distinct_val,
                            "approx": approx,
                            "error": rel_err if approx else 0.0,
                            "error_unit": "rel",
                        },
                        "is_constant": is_const,
                        "min_value": (
                            None
                            if redact_minmax
                            else (
                                float(min_raw)
                                if is_numeric_dtype(dtype) and min_raw is not None
                                else (str(min_raw) if min_raw is not None else None)
                            )
                        ),
                        "max_value": (
                            None
                            if redact_minmax
                            else (
                                float(max_raw)
                                if is_numeric_dtype(dtype) and max_raw is not None
                                else (str(max_raw) if max_raw is not None else None)
                            )
                        ),
                        "quantiles": quantiles,
                        "top_k": top_k,
                        "freshness_lag_hours": None,
                    }
                )

        missing_parts = _detect_missing_dates(partitions) if partitions != ["all"] else []
        profile_doc: dict[str, Any] = {
            "schema_version": "1",
            "dataset_ref": dataset_ref,
            "row_count": int(row_count),
            "row_count_exact": True,
            "sample_ratio": 1.0,
            "sample_method": "none",
            "partitions_scanned": partitions,
            "missing_partitions": missing_parts,
            "computed_at": datetime.now(timezone.utc).isoformat(),
            "columns": col_profiles,
        }
        self.store.put(profile_key, dataset_ref, profile_doc)
        self.context_sink.write(profile_key, dataset_ref, profile_doc)
        return profile_doc
