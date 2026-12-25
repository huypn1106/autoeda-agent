"""Deterministic sanity checks comparing analysis outputs against cached ProfileV1."""
from __future__ import annotations

from typing import Any


def verify_against_profile(
    analysis_type: str,
    params: dict[str, Any],
    numbers: dict[str, Any],
    profile: dict[str, Any] | None,
    *,
    sample_ratio: float = 1.0,
) -> list[str]:
    """Return human-readable warnings when query stats violate profile bounds (accounting for sampling)."""
    if not profile or not numbers:
        return []

    warnings: list[str] = []
    prof_rows = int(profile.get("row_count") or 0)
    col_map = {c["name"]: c for c in profile.get("columns") or []}

    rc_entry = numbers.get("row_count")
    if isinstance(rc_entry, dict) and rc_entry.get("value") is not None and prof_rows > 0:
        rc = float(rc_entry["value"])
        if rc > prof_rows * 1.001:
            warnings.append(f"Result row_count ({int(rc)}) exceeds profile row_count ({prof_rows}).")

    if analysis_type == "distribution":
        col_name = params.get("column")
        col_prof = col_map.get(col_name) if col_name else None
        if col_prof:
            p_min = col_prof.get("min_value")
            p_max = col_prof.get("max_value")
            tol_factor = 0.05 if sample_ratio < 1.0 else 0.001
            if isinstance(p_min, (int, float)) and isinstance(p_max, (int, float)):
                span = max(abs(float(p_max) - float(p_min)), 1.0)
                tol = span * tol_factor
                min_entry = numbers.get("min")
                max_entry = numbers.get("max")
                if isinstance(min_entry, dict) and min_entry.get("value") is not None:
                    if float(min_entry["value"]) < float(p_min) - tol:
                        warnings.append(
                            f"min({col_name})={min_entry['value']} is below profile min={p_min}."
                        )
                if isinstance(max_entry, dict) and max_entry.get("value") is not None:
                    if float(max_entry["value"]) > float(p_max) + tol:
                        warnings.append(
                            f"max({col_name})={max_entry['value']} exceeds profile max={p_max}."
                        )

    return warnings
