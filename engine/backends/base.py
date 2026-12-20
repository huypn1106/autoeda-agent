"""Common Backend interface for Doris, Spark, and DuckDB exact oracle."""
from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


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
