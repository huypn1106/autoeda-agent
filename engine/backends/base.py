"""Common Backend interface for Doris, Spark, and DuckDB exact oracle."""
from __future__ import annotations

import hashlib
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


class ReadOnlyViolationError(ValueError):
    """Raised when a non-read-only or multi-statement SQL query reaches an execution backend."""


_ALLOWED_LEADING_KEYWORDS = frozenset({"select", "with", "explain", "describe", "desc", "show"})
_FORBIDDEN_SQL_KEYWORDS_RE = re.compile(
    r"\b("
    r"insert|update|delete|drop|alter|create|truncate|replace|merge|"
    r"copy|attach|detach|grant|revoke|call|exec|execute|pragma|set|use|load|export|import"
    r")\b",
    re.IGNORECASE,
)


def _strip_sql_literals_and_comments(sql: str) -> str:
    """Replace comments and quoted literals/identifiers with spaces for safe keyword scanning."""
    out: list[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""
        # Line comment: -- ...
        if ch == "-" and nxt == "-":
            i += 2
            while i < n and sql[i] != "\n":
                i += 1
            out.append(" ")
            continue
        # Block comment: /* ... */
        if ch == "/" and nxt == "*":
            end = sql.find("*/", i + 2)
            if end == -1:
                raise ReadOnlyViolationError("Unterminated block comment in SQL query.")
            i = end + 2
            out.append(" ")
            continue
        # Single-quoted string literal (handles '' escape)
        if ch == "'":
            i += 1
            while i < n:
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            else:
                raise ReadOnlyViolationError("Unterminated string literal in SQL query.")
            out.append(" '' ")
            continue
        # Double-quoted or backtick identifier
        if ch in ('"', "`"):
            quote = ch
            i += 1
            while i < n:
                if sql[i] == quote:
                    if i + 1 < n and sql[i + 1] == quote:
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            else:
                raise ReadOnlyViolationError(f"Unterminated {quote} identifier in SQL query.")
            out.append(" _id_ ")
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def validate_read_only_sql(sql: str) -> None:
    """Enforce single read-only SQL statement at the backend execution boundary."""
    if not isinstance(sql, str) or not sql.strip():
        raise ReadOnlyViolationError("SQL query must be a non-empty string.")

    cleaned = _strip_sql_literals_and_comments(sql).strip()
    if cleaned.endswith(";"):
        cleaned = cleaned[:-1].strip()
    if not cleaned:
        raise ReadOnlyViolationError("SQL query contains no executable statement.")
    if ";" in cleaned:
        raise ReadOnlyViolationError("Multi-statement SQL queries are blocked (read-only guard).")

    first_match = re.match(r"([A-Za-z_][A-Za-z0-9_]*)", cleaned)
    if not first_match:
        raise ReadOnlyViolationError(f"Unable to determine SQL statement verb: {cleaned[:40]!r}")
    verb = first_match.group(1).lower()
    if verb not in _ALLOWED_LEADING_KEYWORDS:
        raise ReadOnlyViolationError(
            f"Only read-only statements {sorted(_ALLOWED_LEADING_KEYWORDS)} are allowed; got {verb.upper()!r}."
        )

    forbidden = _FORBIDDEN_SQL_KEYWORDS_RE.search(cleaned)
    if forbidden:
        raise ReadOnlyViolationError(
            f"Blocked forbidden SQL keyword {forbidden.group(1).upper()!r} (read-only guard)."
        )


def compute_sql_hash(sql: str) -> str:
    return hashlib.sha256(sql.strip().encode("utf-8")).hexdigest()[:16]


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[dict[str, Any]]
    engine: str
    sql: str
    sql_hash: str
    rows_scanned: int
    elapsed_ms: float
    approx: bool = False
    sample_ratio: float = 1.0
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class PlanInfo:
    raw_plan: str
    estimated_rows: int
    is_full_scan: bool
    warnings: list[str] = field(default_factory=list)


class Backend(ABC):
    """Unified execution backend interface."""

    name: str
    supports_approx: bool

    @abstractmethod
    def execute(
        self,
        sql: str,
        *,
        rows_scanned_hint: int | None = None,
        sample_ratio: float = 1.0,
        approx: bool = False,
    ) -> QueryResult:
        """Execute rendered SQL and return normalized row dicts."""

    @abstractmethod
    def explain(self, sql: str) -> PlanInfo:
        """Inspect execution plan before running heavy queries."""

    @abstractmethod
    def estimate_rows(self, dataset_ref: dict[str, Any]) -> int:
        """Return estimated (or exact) row count for the dataset reference."""

    @abstractmethod
    def list_columns(self, dataset_ref: dict[str, Any]) -> list[tuple[str, str]]:
        """Return list of (column_name, dtype) for a dataset."""

    @abstractmethod
    def list_partitions(self, dataset_ref: dict[str, Any], partition_col: str = "dt") -> list[str]:
        """Return sorted partition values present in the dataset."""

    @abstractmethod
    def table_expr(self, dataset_ref: dict[str, Any]) -> str:
        """Return SQL FROM expression for the dataset reference."""
