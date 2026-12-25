"""Pearson correlation matrix computed purely from aggregated sums (engine-agnostic)."""
from __future__ import annotations

import math
from typing import Any


def compute_pearson_from_sums(
    n: float, sx: float, sy: float, sxx: float, syy: float, sxy: float
) -> float | None:
    if n < 2:
        return None
    cov = n * sxy - sx * sy
    vx = n * sxx - sx * sx
    vy = n * syy - sy * sy
    if vx <= 1e-12 or vy <= 1e-12:
        return None
    r = cov / math.sqrt(vx * vy)
    return max(-1.0, min(1.0, r))


def compute_correlation_stats(
    row: dict[str, Any],
    columns: list[str],
    pairs: list[tuple[int, int]],
    *,
    approx: bool = False,
    sample_ratio: float = 1.0,
) -> dict[str, Any]:
    pair_results: list[dict[str, Any]] = []
    for i, j in pairs:
        n = float(row.get(f"n_{i}_{j}") or 0)
        sx = float(row.get(f"sx_{i}_{j}") or 0)
        sy = float(row.get(f"sy_{i}_{j}") or 0)
        sxx = float(row.get(f"sxx_{i}_{j}") or 0)
        syy = float(row.get(f"syy_{i}_{j}") or 0)
        sxy = float(row.get(f"sxy_{i}_{j}") or 0)
        r = compute_pearson_from_sums(n, sx, sy, sxx, syy, sxy)
        if r is not None:
            pair_results.append(
                {
                    "col_x": columns[i],
                    "col_y": columns[j],
                    "r": round(r, 4),
                    "abs_r": round(abs(r), 4),
                    "n": int(n),
                }
            )

    pair_results.sort(key=lambda x: x["abs_r"], reverse=True)
    numbers: dict[str, Any] = {}
    if pair_results:
        top = pair_results[0]
        se_r = math.sqrt(max(1.0 - top["r"] ** 2, 0.0) / max(top["n"] - 2, 1)) if sample_ratio < 1.0 else 0.0
        numbers["top_r"] = {
            "value": round(top["r"], 4),
            "approx": approx or sample_ratio < 1.0,
            "error": round(1.96 * se_r, 4),
            "sample_ratio": sample_ratio,
        }
        numbers["pair_n"] = {
            "value": float(top["n"]),
            "approx": sample_ratio < 1.0,
            "error": 0.0,
            "sample_ratio": sample_ratio,
        }
        for idx, p in enumerate(pair_results[:3]):
            numbers[f"r_{idx + 1}"] = {
                "value": round(p["r"], 4),
                "approx": approx or sample_ratio < 1.0,
                "error": round(1.96 * se_r, 4),
                "sample_ratio": sample_ratio,
            }
        signal_score = float(top["abs_r"])
        direction = "positive" if top["r"] >= 0 else "negative"
    else:
        signal_score = 0.0
        direction = "flat"

    return {
        "pairs": pair_results,
        "top_pair": pair_results[0] if pair_results else None,
        "numbers": numbers,
        "signal_score": round(signal_score, 4),
        "direction": direction,
        "is_empty": len(pair_results) == 0,
    }
