"""Distribution statistics computed from aggregated engine outputs."""
from __future__ import annotations

import math
from typing import Any


def _num_entry(val: float, *, approx: bool, error: float | None, sample_ratio: float) -> dict[str, Any]:
    return {
        "value": round(float(val), 6),
        "approx": approx,
        "error": round(float(error), 6) if error is not None else None,
        "sample_ratio": sample_ratio,
    }


def compute_distribution_stats(
    summary_row: dict[str, Any],
    histogram_rows: list[dict[str, Any]] | None = None,
    *,
    approx: bool = False,
    sample_ratio: float = 1.0,
) -> dict[str, Any]:
    total = int(summary_row.get("total_rows") or 0)
    non_null = int(summary_row.get("non_null_rows") or 0)
    if total == 0:
        return {
            "numbers": {
                "row_count": _num_entry(0.0, approx=sample_ratio < 1.0, error=0.0, sample_ratio=sample_ratio),
            },
            "signal_score": 0.0,
            "direction": "flat",
            "histogram": [],
            "is_empty": True,
            "all_null": False,
        }
    if non_null == 0:
        return {
            "numbers": {
                "row_count": _num_entry(total, approx=sample_ratio < 1.0, error=(total * 0.02 if sample_ratio < 1.0 else 0.0), sample_ratio=sample_ratio),
                "null_rate_pct": _num_entry(100.0, approx=sample_ratio < 1.0, error=0.0, sample_ratio=sample_ratio),
                "distinct_count": _num_entry(0.0, approx=approx, error=0.0, sample_ratio=sample_ratio),
            },
            "signal_score": 0.0,
            "direction": "flat",
            "histogram": [],
            "is_empty": False,
            "all_null": True,
        }
    null_rate = (total - non_null) / total
    mean = float(summary_row.get("mean_val") or 0.0)
    min_val = float(summary_row.get("min_val") or 0.0)
    max_val = float(summary_row.get("max_val") or 0.0)
    p05 = float(summary_row.get("p05") or 0.0)
    p25 = float(summary_row.get("p25") or 0.0)
    p50 = float(summary_row.get("p50") or 0.0)
    p75 = float(summary_row.get("p75") or 0.0)
    p95 = float(summary_row.get("p95") or 0.0)
    p99 = float(summary_row.get("p99") or 0.0)
    distinct_cnt = float(summary_row.get("distinct_cnt") or 0.0)

    variance = 0.0
    skewness = 0.0
    if non_null > 1:
        sum_x2 = float(summary_row.get("sum_x2") or 0.0)
        sum_x3 = float(summary_row.get("sum_x3") or 0.0)
        variance = max(sum_x2 / non_null - mean * mean, 0.0)
        std = math.sqrt(variance)
        if std > 1e-12:
            m3 = sum_x3 / non_null - 3 * mean * (sum_x2 / non_null) + 2 * (mean**3)
            skewness = m3 / (std**3)

    iqr = max(p75 - p25, 0.0)
    upper_fence = p75 + 1.5 * iqr
    lower_fence = p25 - 1.5 * iqr
    # Approximate outlier ratio using upper/lower tail quantiles
    outlier_hint = 0.0
    if iqr > 0:
        if p99 > upper_fence:
            outlier_hint += 0.01
        if p95 > upper_fence:
            outlier_hint += 0.04
        if p05 < lower_fence:
            outlier_hint += 0.04

    rel_err = 0.02 if approx else 0.0
    se_mean = math.sqrt(variance / max(non_null, 1)) if sample_ratio < 1.0 else (0.0 if not approx else abs(mean) * 0.01)
    if sample_ratio < 1.0 and variance > 0:
        se_mean *= 1.96

    numbers = {
        "row_count": _num_entry(total, approx=sample_ratio < 1.0, error=(total * 0.02 if sample_ratio < 1.0 else 0.0), sample_ratio=sample_ratio),
        "null_rate_pct": _num_entry(null_rate * 100.0, approx=sample_ratio < 1.0, error=(0.5 if sample_ratio < 1.0 else 0.0), sample_ratio=sample_ratio),
        "distinct_count": _num_entry(distinct_cnt, approx=approx, error=(distinct_cnt * rel_err if approx else 0.0), sample_ratio=sample_ratio),
        "mean": _num_entry(mean, approx=sample_ratio < 1.0, error=se_mean, sample_ratio=sample_ratio),
        "median": _num_entry(p50, approx=approx, error=(abs(p50) * rel_err if approx else 0.0), sample_ratio=sample_ratio),
        "p95": _num_entry(p95, approx=approx, error=(abs(p95) * rel_err if approx else 0.0), sample_ratio=sample_ratio),
        "p99": _num_entry(p99, approx=approx, error=(abs(p99) * rel_err if approx else 0.0), sample_ratio=sample_ratio),
        "min": _num_entry(min_val, approx=False, error=0.0, sample_ratio=sample_ratio),
        "max": _num_entry(max_val, approx=False, error=0.0, sample_ratio=sample_ratio),
        "skewness": _num_entry(skewness, approx=sample_ratio < 1.0, error=(0.15 if sample_ratio < 1.0 else 0.0), sample_ratio=sample_ratio),
        "outlier_ratio_pct": _num_entry(outlier_hint * 100.0, approx=True, error=1.0, sample_ratio=sample_ratio),
    }

    # Signal score reflects skewness + tail outliers
    signal_score = min(abs(skewness) / 3.0 + outlier_hint * 5.0, 2.0)
    direction = "skewed" if abs(skewness) >= 0.8 else "flat"

    bins_data: list[dict[str, Any]] = []
    if histogram_rows and max_val > min_val:
        bin_count = max(int(r["bucket_idx"]) for r in histogram_rows) + 1
        width = (max_val - min_val) / max(bin_count, 1)
        count_map = {int(r["bucket_idx"]): int(r["cnt"]) for r in histogram_rows}
        for i in range(bin_count):
            lo = min_val + i * width
            hi = lo + width
            bins_data.append({"bucket": f"{lo:.1f}-{hi:.1f}", "count": count_map.get(i, 0)})

    return {
        "numbers": numbers,
        "signal_score": round(signal_score, 4),
        "direction": direction,
        "histogram": bins_data,
    }
