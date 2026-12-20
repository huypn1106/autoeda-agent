"""Heuristic column role classifier: time / id / measure / dimension."""
from __future__ import annotations

import re

_TIME_NAME_RE = re.compile(r"(^dt$|date|_dt$|_at$|_ts$|timestamp|time$)", re.IGNORECASE)
_ID_NAME_RE = re.compile(r"(^id$|_id$|uuid|guid|fingerprint|hash$)", re.IGNORECASE)
_NUMERIC_DTYPE_TOKENS = ("int", "bigint", "double", "float", "decimal", "numeric", "real", "hugeint")
_TIME_DTYPE_TOKENS = ("date", "timestamp", "datetime", "time")


def is_numeric_dtype(dtype: str) -> bool:
    low = dtype.lower()
    return any(tok in low for tok in _NUMERIC_DTYPE_TOKENS)


def is_temporal_dtype(dtype: str) -> bool:
    low = dtype.lower()
    return any(tok in low for tok in _TIME_DTYPE_TOKENS)


def infer_column_role(
    name: str,
    dtype: str,
    *,
    distinct_count: float,
    row_count: int,
    is_constant: bool = False,
) -> str:
    """Classify column into one of: time, id, measure, dimension."""
    if is_temporal_dtype(dtype) or _TIME_NAME_RE.search(name):
        return "time"

    ratio = (distinct_count / row_count) if row_count > 0 else 0.0
    numeric = is_numeric_dtype(dtype)

    if _ID_NAME_RE.search(name):
        if not numeric or ratio >= 0.3 or name.lower().endswith("_id") or name.lower() == "id":
            return "id"

    if is_constant:
        return "dimension"

    if numeric:
        # Very low-cardinality integer flags (e.g., is_active, is_refund) behave as dimensions
        if "int" in dtype.lower() and distinct_count <= 2 and name.lower().startswith("is_"):
            return "dimension"
        return "measure"

    # Non-numeric with near-unique cardinality behaves like an identifier
    if ratio >= 0.9 and row_count >= 100:
        return "id"

    return "dimension"
