"""Number Guard: hard gate blocking unverified/hallucinated numbers in LLM narratives."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

# Dates (ISO + VN dd/mm/yyyy), versions (e.g. 5.2.0), and identifier tokens with digits (metric_001)
_DATE_RE = re.compile(
    r"\b(?:\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?|\d{1,2}/\d{1,2}/\d{4})\b"
)
_VERSION_RE = re.compile(r"\b\d+\.\d+\.\d+(?:\.\d+)?\b")
_IDENT_WITH_NUM_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\d[A-Za-z0-9_]*\b")
_ANALYSIS_LABEL_RE = re.compile(r"\b(?:top|p)\s*-?\s*(?:5|10|25|50|75|90|95|99)\b", re.IGNORECASE)

# Numeric token with optional sign, thousands/decimal separators, and optional unit/suffix
_NUMBER_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"([−-]?\d{1,3}(?:[.,]\d{3})+(?:[.,]\d+)?|[−-]?\d+(?:[.,]\d+)?)"
    r"(\s*(?:%|triệu|tỷ|nghìn|ngàn|[kKmMbB])(?![A-Za-zÀ-ỹ]))?",
    re.UNICODE,
)

_MULTIPLIERS = {
    "k": 1_000.0,
    "nghìn": 1_000.0,
    "ngàn": 1_000.0,
    "m": 1_000_000.0,
    "triệu": 1_000_000.0,
    "b": 1_000_000_000.0,
    "tỷ": 1_000_000_000.0,
}


@dataclass
class GuardResult:
    ok: bool
    checked_count: int
    matched: list[str]
    unmatched: list[str]


def _parse_number_token(raw_num: str, suffix: str | None) -> tuple[float, int, bool]:
    """Parse EN/VN formatted number -> (value, decimal_places, is_percent)."""
    s = raw_num.replace("−", "-").strip()
    sign = -1.0 if s.startswith("-") else 1.0
    if s.startswith("-"):
        s = s[1:]

    is_percent = False
    mult = 1.0
    if suffix:
        suf = suffix.strip().lower()
        if suf == "%":
            is_percent = True
        elif suf in _MULTIPLIERS:
            mult = _MULTIPLIERS[suf]

    has_dot = "." in s
    has_comma = "," in s
    decimals = 0

    if has_dot and has_comma:
        # The rightmost separator is the decimal point
        if s.rfind(",") > s.rfind("."):
            # EU/VN: 1.234,56
            s_norm = s.replace(".", "").replace(",", ".")
            decimals = len(s_norm.split(".")[1])
        else:
            # US: 1,234.56
            s_norm = s.replace(",", "")
            decimals = len(s_norm.split(".")[1])
    elif has_comma:
        parts = s.split(",")
        if len(parts) > 2 or (len(parts) == 2 and len(parts[1]) == 3 and mult == 1.0):
            # Thousands grouping: 1,234 or 1,234,567
            s_norm = s.replace(",", "")
            decimals = 0
        else:
            # Decimal comma (VN/EU): 1,2 triệu or 12,5%
            s_norm = s.replace(",", ".")
            decimals = len(s_norm.split(".")[1])
    elif has_dot:
        parts = s.split(".")
        if len(parts) > 2 or (len(parts) == 2 and len(parts[1]) == 3 and mult == 1.0 and int(parts[0]) >= 1):
            # Ambiguous 1.234: handled by caller checking both decimal and thousands if needed
            s_norm = s.replace(".", "")
            decimals = 0
        else:
            s_norm = s
            decimals = len(parts[1])
    else:
        s_norm = s
        decimals = 0

    return sign * float(s_norm) * mult, decimals, is_percent


def _build_whitelist_tokens(params: dict[str, Any] | None, filters: list[dict[str, Any]] | None) -> set[str]:
    whitelist: set[str] = set()
    for src in (params or {},):
        for k, v in src.items():
            whitelist.add(str(k).lower())
            if isinstance(v, (list, tuple)):
                for item in v:
                    whitelist.add(str(item).lower())
            elif v is not None:
                whitelist.add(str(v).lower())
    for f in filters or []:
        if "col" in f:
            whitelist.add(str(f["col"]).lower())
        if "value" in f and f["value"] is not None:
            whitelist.add(str(f["value"]).lower())
    return whitelist


def _mask_whitelisted_spans(text: str, whitelist_tokens: set[str]) -> str:
    masked = _DATE_RE.sub(" ", text)
    masked = _VERSION_RE.sub(" ", masked)
    masked = _IDENT_WITH_NUM_RE.sub(" ", masked)
    masked = _ANALYSIS_LABEL_RE.sub(" ", masked)
    # Mask explicit parameter/filter string literals containing digits
    for tok in sorted(whitelist_tokens, key=len, reverse=True):
        if tok and any(ch.isdigit() for ch in tok):
            masked = re.sub(re.escape(tok), " ", masked, flags=re.IGNORECASE)
    return masked


def _matches_reference(
    val: float,
    decimals: int,
    is_percent: bool,
    ref_values: list[float],
    *,
    is_scaled: bool,
) -> bool:
    # Half-ULP tolerance at the written decimal precision (plus small float margin)
    tol = 0.5 * (10 ** (-decimals)) + 1e-6
    for ref in ref_values:
        # Direct match after rounding to LLM's written precision
        if abs(round(ref, decimals) - round(val, decimals)) <= tol:
            return True
        if abs(ref - val) <= tol:
            return True
        # Scaled human wording like "2.3M" or "1,2 triệu" for 2,340,000
        if is_scaled and ref != 0:
            rel_diff = abs(ref - val) / max(abs(ref), 1.0)
            if rel_diff <= 0.05:
                return True
        # Percentage match: LLM writes "15%" for ratio 0.15 OR metric already stored as 15.0
        if is_percent and abs(round(ref * 100.0, decimals) - round(val, decimals)) <= tol:
            return True
    return False


def verify_narrative_numbers(
    narrative: str,
    numbers: dict[str, Any],
    *,
    params: dict[str, Any] | None = None,
    filters: list[dict[str, Any]] | None = None,
    extra_numbers: dict[str, Any] | None = None,
) -> GuardResult:
    """Verify every number in narrative maps to a value in finding.numbers, extra_numbers, or whitelist."""
    ref_values: list[float] = []
    for source in (numbers, extra_numbers or {}):
        for entry in source.values():
            if isinstance(entry, dict) and entry.get("value") is not None:
                ref_values.append(float(entry["value"]))
                # Also allow unsigned magnitude when narrative says "giảm 25%" for "-25"
                ref_values.append(abs(float(entry["value"])))
            elif isinstance(entry, (int, float)):
                ref_values.append(float(entry))
                ref_values.append(abs(float(entry)))

    whitelist = _build_whitelist_tokens(params, filters)
    cleaned = _mask_whitelisted_spans(narrative, whitelist)

    matched: list[str] = []
    unmatched: list[str] = []
    for m in _NUMBER_TOKEN_RE.finditer(cleaned):
        raw_num = m.group(1)
        suffix = m.group(2)
        token_str = m.group(0).strip()
        is_scaled = bool(suffix and suffix.strip().lower() in _MULTIPLIERS)
        try:
            val, decimals, is_percent = _parse_number_token(raw_num, suffix)
        except ValueError:
            unmatched.append(token_str)
            continue

        ok = _matches_reference(val, decimals, is_percent, ref_values, is_scaled=is_scaled)
        # Fallback for ambiguous single-dot 3-decimal tokens (e.g. 1.234 could be decimal 1.234 or 1234)
        if not ok and "." in raw_num and "," not in raw_num and len(raw_num.split(".")[-1]) == 3 and not is_scaled:
            try:
                alt_val = float(raw_num.replace("−", "-"))
                ok = _matches_reference(alt_val, 3, is_percent, ref_values, is_scaled=False)
            except ValueError:
                pass

        if ok:
            matched.append(token_str)
        else:
            unmatched.append(token_str)

    return GuardResult(
        ok=len(unmatched) == 0,
        checked_count=len(matched) + len(unmatched),
        matched=matched,
        unmatched=unmatched,
    )
