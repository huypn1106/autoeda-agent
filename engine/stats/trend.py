"""Trend detection using linear slope and simple CUSUM change-point analysis."""
from __future__ import annotations

import math
from typing import Any


def compute_trend_stats(
    rows: list[dict[str, Any]],
    *,
    metric_col: str = "avg_x",
    approx: bool = False,
    sample_ratio: float = 1.0,
) -> dict[str, Any]:
    if len(rows) < 4:
        return {"points": [], "numbers": {}, "signal_score": 0.0, "direction": "flat", "change_point": None, "is_empty": len(rows) == 0}

    labels = [str(r["time_bucket"]) for r in rows]
    values = [float(r.get(metric_col) or 0.0) for r in rows]
    n = len(values)
    mean_y = sum(values) / n
    var_y = sum((y - mean_y) ** 2 for y in values) / max(n - 1, 1)
    sd_y = math.sqrt(max(var_y, 0.0))

    # Ordinary least squares slope over index t = 0..n-1
    mean_x = (n - 1) / 2.0
    sxx = sum((i - mean_x) ** 2 for i in range(n))
    sxy = sum((i - mean_x) * (values[i] - mean_y) for i in range(n))
    slope = sxy / sxx if sxx > 1e-12 else 0.0
    norm_change = (slope * (n - 1)) / sd_y if sd_y > 1e-12 else 0.0

    # CUSUM change-point: maximum cumulative deviation from global mean
    cusum = []
    acc = 0.0
    for y in values:
        acc += y - mean_y
        cusum.append(acc)
    max_idx = max(range(n), key=lambda i: abs(cusum[i]))
    cusum_shift = abs(cusum[max_idx]) / (sd_y * math.sqrt(n)) if sd_y > 1e-12 else 0.0

    # Split mean before vs after detected change point
    before_vals = values[: max(max_idx + 1, 1)]
    after_vals = values[max_idx + 1 :] if max_idx + 1 < n else values[-1:]
    before_mean = sum(before_vals) / len(before_vals)
    after_mean = sum(after_vals) / len(after_vals)
    pct_change = ((after_mean - before_mean) / abs(before_mean) * 100.0) if abs(before_mean) > 1e-12 else 0.0

    direction = "up" if (after_mean - before_mean) >= 0 else "down"
    signal_score = round(max(abs(norm_change) * 0.5, cusum_shift), 4)

    points = [
        {"time_bucket": lbl, "value": round(v, 4), "cusum": round(c, 4)}
        for lbl, v, c in zip(labels, values, cusum)
    ]
    change_point = {
        "index": max_idx,
        "time_bucket": labels[max_idx],
        "before_mean": round(before_mean, 4),
        "after_mean": round(after_mean, 4),
        "pct_change": round(pct_change, 2),
        "cusum_score": round(cusum_shift, 4),
    }

    numbers = {
        "slope_per_period": {
            "value": round(slope, 4),
            "approx": approx or sample_ratio < 1.0,
            "error": 0.0,
            "sample_ratio": sample_ratio,
        },
        "before_mean": {
            "value": round(before_mean, 4),
            "approx": approx or sample_ratio < 1.0,
            "error": round(sd_y * 0.05 if sample_ratio < 1.0 else 0.0, 4),
            "sample_ratio": sample_ratio,
        },
        "after_mean": {
            "value": round(after_mean, 4),
            "approx": approx or sample_ratio < 1.0,
            "error": round(sd_y * 0.05 if sample_ratio < 1.0 else 0.0, 4),
            "sample_ratio": sample_ratio,
        },
        "pct_change": {
            "value": round(pct_change, 2),
            "approx": approx or sample_ratio < 1.0,
            "error": 1.0 if sample_ratio < 1.0 else 0.0,
            "sample_ratio": sample_ratio,
        },
        "cusum_score": {
            "value": round(cusum_shift, 3),
            "approx": approx or sample_ratio < 1.0,
            "error": 0.0,
            "sample_ratio": sample_ratio,
        },
    }

    return {
        "points": points,
        "change_point": change_point,
        "numbers": numbers,
        "signal_score": signal_score,
        "direction": direction,
    }
