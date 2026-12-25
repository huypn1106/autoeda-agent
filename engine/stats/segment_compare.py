"""Segment comparison using Cohen's d vs. rest of dataset weighted by sample size."""
from __future__ import annotations

import math
from typing import Any


def compute_segment_compare_stats(
    rows: list[dict[str, Any]],
    *,
    agg: str = "mean",
    approx: bool = False,
    sample_ratio: float = 1.0,
) -> dict[str, Any]:
    cleaned = [
        {
            "segment": str(r["segment"]),
            "n": float(r["n"] or 0),
            "sum_x": float(r["sum_x"] or 0),
            "sum_x2": float(r["sum_x2"] or 0),
        }
        for r in rows
        if (r.get("n") or 0) > 0
    ]
    total_n = sum(r["n"] for r in cleaned)
    total_sx = sum(r["sum_x"] for r in cleaned)
    total_sx2 = sum(r["sum_x2"] for r in cleaned)

    segments: list[dict[str, Any]] = []
    for r in cleaned:
        n1 = r["n"]
        n2 = total_n - n1
        mean1 = r["sum_x"] / n1
        var1 = max(r["sum_x2"] / n1 - mean1 * mean1, 0.0)
        if n2 > 1:
            mean2 = (total_sx - r["sum_x"]) / n2
            var2 = max((total_sx2 - r["sum_x2"]) / n2 - mean2 * mean2, 0.0)
            pooled_var = ((n1 - 1) * var1 + (n2 - 1) * var2) / max(n1 + n2 - 2, 1)
            pooled_sd = math.sqrt(max(pooled_var, 0.0))
            cohen_d = (mean1 - mean2) / pooled_sd if pooled_sd > 1e-12 else 0.0
        else:
            mean2 = mean1
            cohen_d = 0.0

        share = n1 / total_n if total_n > 0 else 0.0
        # Sample-size weight dampens tiny noisy categories (< 0.5% share)
        weight = min(math.sqrt(share / 0.05), 1.0)
        score = abs(cohen_d) * weight
        metric_value = mean1 if agg == "mean" else (r["sum_x"] if agg == "sum" else n1)
        segments.append(
            {
                "segment": r["segment"],
                "n": int(n1),
                "share": round(share, 4),
                "mean": round(mean1, 4),
                "rest_mean": round(mean2, 4),
                "sum": round(r["sum_x"], 2),
                "metric_value": round(metric_value, 4),
                "cohen_d": round(cohen_d, 4),
                "weighted_score": round(score, 4),
                "se_mean": round(math.sqrt(var1 / max(n1, 1)), 4),
            }
        )

    segments.sort(key=lambda x: x["weighted_score"], reverse=True)
    numbers: dict[str, Any] = {}
    if segments:
        top = segments[0]
        err = 1.96 * top["se_mean"] if sample_ratio < 1.0 else top["se_mean"]
        numbers = {
            "top_mean": {
                "value": top["mean"],
                "approx": approx or sample_ratio < 1.0,
                "error": round(err, 4),
                "sample_ratio": sample_ratio,
            },
            "rest_mean": {
                "value": top["rest_mean"],
                "approx": approx or sample_ratio < 1.0,
                "error": 0.0,
                "sample_ratio": sample_ratio,
            },
            "cohen_d": {
                "value": top["cohen_d"],
                "approx": approx or sample_ratio < 1.0,
                "error": 0.05 if sample_ratio < 1.0 else 0.0,
                "sample_ratio": sample_ratio,
            },
            "segment_share_pct": {
                "value": round(top["share"] * 100.0, 2),
                "approx": sample_ratio < 1.0,
                "error": 0.5 if sample_ratio < 1.0 else 0.0,
                "sample_ratio": sample_ratio,
            },
            "segment_n": {
                "value": float(top["n"]),
                "approx": sample_ratio < 1.0,
                "error": 0.0,
                "sample_ratio": sample_ratio,
            },
        }
        signal_score = float(top["weighted_score"])
        direction = "up" if top["cohen_d"] >= 0 else "down"
    else:
        signal_score = 0.0
        direction = "flat"

    return {
        "segments": segments,
        "top_segment": segments[0] if segments else None,
        "numbers": numbers,
        "signal_score": round(signal_score, 4),
        "direction": direction,
        "is_empty": len(segments) == 0,
    }
