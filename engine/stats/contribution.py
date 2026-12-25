"""Contribution decomposition between two periods by dimension (decomposition, NOT causation)."""
from __future__ import annotations

from typing import Any


def compute_contribution_stats(
    rows: list[dict[str, Any]],
    *,
    agg: str = "mean",
    approx: bool = False,
    sample_ratio: float = 1.0,
) -> dict[str, Any]:
    segments: list[dict[str, Any]] = []
    total_before_sum = 0.0
    total_after_sum = 0.0
    total_before_n = 0
    total_after_n = 0

    for r in rows:
        bn = int(r.get("before_n") or 0)
        an = int(r.get("after_n") or 0)
        bs = float(r.get("before_sum") or 0.0)
        as_ = float(r.get("after_sum") or 0.0)
        if bn == 0 and an == 0:
            continue
        total_before_n += bn
        total_after_n += an
        total_before_sum += bs
        total_after_sum += as_

        if agg == "sum":
            b_val = bs
            a_val = as_
            delta = a_val - b_val
        else:
            b_val = (bs / bn) if bn > 0 else 0.0
            a_val = (as_ / an) if an > 0 else 0.0
            delta = a_val - b_val

        segments.append(
            {
                "segment": str(r["segment"]),
                "before_n": bn,
                "after_n": an,
                "before_value": round(b_val, 4),
                "after_value": round(a_val, 4),
                "delta": round(delta, 4),
                "before_sum": bs,
                "after_sum": as_,
            }
        )

    if agg == "sum":
        total_before = total_before_sum
        total_after = total_after_sum
    else:
        total_before = (total_before_sum / total_before_n) if total_before_n > 0 else 0.0
        total_after = (total_after_sum / total_after_n) if total_after_n > 0 else 0.0

    total_delta = total_after - total_before
    total_pct_change = ((total_delta / abs(total_before)) * 100.0) if total_before != 0 else 0.0

    # Weighted impact on overall mean/sum so contribution percentages sum cleanly toward 100%
    sum_abs_weight = 0.0
    for s in segments:
        if agg == "sum":
            impact = s["delta"]
        else:
            w_after = (s["after_n"] / total_after_n) if total_after_n > 0 else 0.0
            w_before = (s["before_n"] / total_before_n) if total_before_n > 0 else 0.0
            impact = (s["after_value"] * w_after) - (s["before_value"] * w_before)
        s["impact"] = round(impact, 4)
        sum_abs_weight += abs(impact)

    for s in segments:
        if total_delta != 0:
            s["contribution_pct"] = round((s["impact"] / total_delta) * 100.0, 2)
        elif sum_abs_weight > 0:
            s["contribution_pct"] = round((s["impact"] / sum_abs_weight) * 100.0, 2)
        else:
            s["contribution_pct"] = 0.0

    # Rank segments that move in the same direction as total_delta by magnitude of impact
    def _sort_key(s: dict[str, Any]) -> tuple[int, float]:
        aligned = 1 if (total_delta == 0 or (s["impact"] * total_delta) >= 0) else 0
        return (aligned, abs(s["impact"]))

    segments.sort(key=_sort_key, reverse=True)
    top = segments[0] if segments else None

    if total_delta > 1e-9:
        direction = "up"
    elif total_delta < -1e-9:
        direction = "down"
    else:
        direction = "flat"

    signal_score = min(1.0, abs(total_pct_change) / 40.0) if total_before != 0 else 0.0
    if top and abs(top["delta"]) > 0 and total_before != 0:
        signal_score = max(signal_score, min(1.0, abs(top["delta"] / max(abs(total_before), 1.0))))

    numbers: dict[str, Any] = {
        "total_before": {"value": round(total_before, 4), "approx": approx, "error": 0.0, "sample_ratio": sample_ratio},
        "total_after": {"value": round(total_after, 4), "approx": approx, "error": 0.0, "sample_ratio": sample_ratio},
        "total_delta": {"value": round(total_delta, 4), "approx": approx, "error": 0.0, "sample_ratio": sample_ratio},
        "total_pct_change": {"value": round(total_pct_change, 2), "approx": approx, "error": 0.0, "sample_ratio": sample_ratio},
    }
    if top:
        numbers.update(
            {
                "top_before": {"value": top["before_value"], "approx": approx, "error": 0.0, "sample_ratio": sample_ratio},
                "top_after": {"value": top["after_value"], "approx": approx, "error": 0.0, "sample_ratio": sample_ratio},
                "top_delta": {"value": top["delta"], "approx": approx, "error": 0.0, "sample_ratio": sample_ratio},
                "top_contribution_pct": {
                    "value": top["contribution_pct"],
                    "approx": approx,
                    "error": 0.0,
                    "sample_ratio": sample_ratio,
                },
            }
        )

    return {
        "segments": segments,
        "top_segment": top,
        "agg": agg,
        "total_before": round(total_before, 4),
        "total_after": round(total_after, 4),
        "total_delta": round(total_delta, 4),
        "total_pct_change": round(total_pct_change, 2),
        "direction": direction,
        "signal_score": round(float(signal_score), 4),
        "numbers": numbers,
        "non_causal_note": "Phân rã đóng góp theo segment — không phải kết luận nhân quả.",
        "is_empty": len(segments) == 0,
    }
