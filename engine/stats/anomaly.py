"""Anomaly detection using weekly deseasonalization + MAD robust z-score."""
from __future__ import annotations

import statistics
from typing import Any


def _robust_zscores(values: list[float], seasonal_period: int = 7) -> tuple[list[float], list[float]]:
    n = len(values)
    if n < 3:
        return [0.0] * n, list(values)

    # Remove repeating seasonal pattern only when enough cycles exist (avoids overfitting MAD on short series)
    if n >= seasonal_period * 6:
        seasonal = [0.0] * seasonal_period
        for phase in range(seasonal_period):
            bucket = [values[i] for i in range(phase, n, seasonal_period)]
            seasonal[phase] = statistics.median(bucket)
        global_med = statistics.median(values)
        residuals = [values[i] - (seasonal[i % seasonal_period] - global_med) for i in range(n)]
    else:
        residuals = list(values)

    med = statistics.median(residuals)
    abs_devs = [abs(x - med) for x in residuals]
    mad = statistics.median(abs_devs)
    if mad <= 1e-12:
        # Fallback to IQR-scaled deviation when MAD is 0
        mean = sum(residuals) / n
        sd = (sum((x - mean) ** 2 for x in residuals) / max(n - 1, 1)) ** 0.5
        scale = sd if sd > 1e-12 else 1.0
        return [(x - mean) / scale for x in residuals], residuals

    return [0.6745 * (x - med) / mad for x in residuals], residuals


def compute_anomaly_stats(
    rows: list[dict[str, Any]],
    *,
    metric_col: str = "avg_x",
    grain: str = "day",
    z_threshold: float = 3.5,
    approx: bool = False,
    sample_ratio: float = 1.0,
) -> dict[str, Any]:
    if not rows:
        return {"points": [], "anomalies": [], "numbers": {}, "signal_score": 0.0, "direction": "flat", "is_empty": True}

    period = 24 if grain == "hour" else (7 if grain == "day" else 4)
    labels = [str(r["time_bucket"]) for r in rows]
    values = [float(r.get(metric_col) or 0.0) for r in rows]
    zscores, residuals = _robust_zscores(values, seasonal_period=period)

    points = []
    anomalies = []
    for label, val, z, res in zip(labels, values, zscores, residuals):
        is_anom = abs(z) >= z_threshold
        pt = {
            "time_bucket": label,
            "value": round(val, 4),
            "residual": round(res, 4),
            "robust_z": round(z, 3),
            "is_anomaly": is_anom,
        }
        points.append(pt)
        if is_anom:
            anomalies.append(pt)

    peak_pt = max(points, key=lambda p: abs(p["robust_z"]))
    max_abs_z = abs(peak_pt["robust_z"])
    direction = "up" if peak_pt["robust_z"] >= 0 else "down"

    numbers = {
        "max_abs_z": {
            "value": round(max_abs_z, 3),
            "approx": approx or sample_ratio < 1.0,
            "error": 0.2 if sample_ratio < 1.0 else 0.0,
            "sample_ratio": sample_ratio,
        },
        "peak_value": {
            "value": peak_pt["value"],
            "approx": approx or sample_ratio < 1.0,
            "error": round(abs(peak_pt["value"]) * (0.02 if sample_ratio < 1.0 else 0.0), 4),
            "sample_ratio": sample_ratio,
        },
        "anomaly_count": {
            "value": float(len(anomalies)),
            "approx": False,
            "error": 0.0,
            "sample_ratio": sample_ratio,
        },
        "series_points": {
            "value": float(len(points)),
            "approx": False,
            "error": 0.0,
            "sample_ratio": sample_ratio,
        },
    }

    # Normalize z-score to a comparable signal scale (z=3.5 -> ~0.7, z=5+ -> >=1.0)
    signal_score = round(max_abs_z / 5.0, 4)
    return {
        "points": points,
        "anomalies": sorted(anomalies, key=lambda p: abs(p["robust_z"]), reverse=True),
        "peak": peak_pt,
        "numbers": numbers,
        "signal_score": signal_score,
        "direction": direction,
    }
