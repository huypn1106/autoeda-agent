"""Deterministic arithmetic derivations on existing report numbers (diff, pct_change, ratio, share)."""
from __future__ import annotations

from typing import Any


def compute_derive(
    op: str,
    left_key: str,
    right_key: str,
    numbers: dict[str, Any],
) -> dict[str, Any]:
    if left_key not in numbers or right_key not in numbers:
        raise KeyError(f"Missing keys for derive: {left_key!r}, {right_key!r}")

    def _val(key: str) -> float:
        entry = numbers[key]
        return float(entry["value"]) if isinstance(entry, dict) else float(entry)

    left = _val(left_key)
    right = _val(right_key)

    if op == "diff":
        result = right - left
        text = f"Chênh lệch ({right_key} − {left_key}) = {result:.2f} (từ {left:.2f} sang {right:.2f})."
    elif op == "pct_change":
        if left == 0:
            raise ValueError("Cannot compute pct_change with left=0")
        result = ((right - left) / abs(left)) * 100.0
        direction = "tăng" if result > 0 else ("giảm" if result < 0 else "không đổi")
        text = f"Mức thay đổi ({left_key} → {right_key}): {direction} {abs(result):.2f}% (từ {left:.2f} sang {right:.2f})."
    elif op == "ratio":
        if left == 0:
            raise ValueError("Cannot compute ratio with left=0")
        result = right / left
        text = f"Tỷ lệ ({right_key} / {left_key}) = {result:.2f} lần ({right:.2f} so với {left:.2f})."
    elif op == "share":
        if right == 0:
            raise ValueError("Cannot compute share with right=0")
        result = (left / right) * 100.0
        text = f"Tỷ trọng ({left_key} / {right_key}) = {result:.2f}% ({left:.2f} trên {right:.2f})."
    else:
        raise ValueError(f"Unsupported derive op: {op!r}")

    return {
        "op": op,
        "left_key": left_key,
        "right_key": right_key,
        "left_value": round(left, 4),
        "right_value": round(right, 4),
        "result": round(result, 4),
        "derived_numbers": {
            f"derive_{op}": {"value": round(result, 4), "approx": False, "error": 0.0, "sample_ratio": 1.0},
            left_key: {"value": round(left, 4), "approx": False, "error": 0.0, "sample_ratio": 1.0},
            right_key: {"value": round(right, 4), "approx": False, "error": 0.0, "sample_ratio": 1.0},
        },
        "text": text,
    }
