"""Semantic Catalog for EDA: metrics, business ontology aliases, and dataset lineage."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ColumnSemantics:
    column: str
    description: str = ""
    aliases: tuple[str, ...] = ()
    business_metric: str | None = None
    is_pii: bool = False


@dataclass(frozen=True)
class DatasetSemantics:
    dataset: str
    description: str = ""
    owner: str = ""
    upstream: tuple[str, ...] = ()
    columns: dict[str, ColumnSemantics] = field(default_factory=dict)


class SemanticCatalog:
    """In-memory catalog bridging raw column names with business terms & lineage."""

    def __init__(self, entries: list[DatasetSemantics] | None = None) -> None:
        self._entries: dict[str, DatasetSemantics] = {e.dataset: e for e in (entries or [])}

    def register(self, entry: DatasetSemantics) -> None:
        self._entries[entry.dataset] = entry

    def get(self, dataset: str) -> DatasetSemantics | None:
        return self._entries.get(dataset)

    def search(self, query: str, *, dataset: str | None = None, limit: int = 8) -> list[dict[str, Any]]:
        """Case-insensitive keyword search over dataset descriptions, columns, aliases, and metrics."""
        q = query.strip().lower()
        hits: list[dict[str, Any]] = []
        targets = [self._entries[dataset]] if dataset and dataset in self._entries else list(self._entries.values())
        for ds in targets:
            for col_sem in ds.columns.values():
                haystack = " ".join(
                    [ds.dataset, col_sem.column, col_sem.description, col_sem.business_metric or "", *col_sem.aliases]
                ).lower()
                if not q or any(tok in haystack for tok in q.split()):
                    hits.append(
                        {
                            "dataset": ds.dataset,
                            "column": col_sem.column,
                            "description": col_sem.description,
                            "aliases": list(col_sem.aliases),
                            "business_metric": col_sem.business_metric,
                            "is_pii": col_sem.is_pii,
                            "upstream": list(ds.upstream),
                        }
                    )
                    if len(hits) >= limit:
                        return hits
        return hits

    def format_hints(self, dataset: str, query: str = "", *, limit: int = 8) -> str:
        """Compact semantic block suitable for injecting into Planner / Intent Router prompts."""
        ds = self._entries.get(dataset)
        if ds is None:
            return ""
        lines = [f"Catalog ({ds.dataset}): {ds.description}" if ds.description else f"Catalog ({ds.dataset})"]
        if ds.upstream:
            lines.append(f"Lineage upstream: {', '.join(ds.upstream)}")
        hits = self.search(query, dataset=dataset, limit=limit) if query else self.search("", dataset=dataset, limit=limit)
        for h in hits:
            alias_txt = f" aliases={h['aliases']}" if h["aliases"] else ""
            metric_txt = f" metric={h['business_metric']}" if h["business_metric"] else ""
            pii_txt = " [PII]" if h["is_pii"] else ""
            lines.append(f"- {h['column']}:{alias_txt}{metric_txt}{pii_txt} {h['description']}".rstrip())
        return "\n".join(lines)


def default_demo_catalog() -> SemanticCatalog:
    """Seed semantic definitions matching the 5 local demo datasets."""
    return SemanticCatalog(
        [
            DatasetSemantics(
                dataset="demo.events_daily",
                description="Số sự kiện người dùng theo ngày và phiên bản ứng dụng.",
                owner="data-platform",
                upstream=("raw.mobile_events",),
                columns={
                    "events": ColumnSemantics("events", "Tổng số sự kiện phát sinh", ("lượt event", "activity", "sự kiện"), "daily_events"),
                    "app_version": ColumnSemantics("app_version", "Phiên bản app di động", ("phiên bản", "version")),
                    "platform": ColumnSemantics("platform", "Nền tảng thiết bị (android/ios)", ("hệ điều hành", "os")),
                },
            ),
            DatasetSemantics(
                dataset="demo.transactions",
                description="Giao dịch thanh toán phân bố lệch phải.",
                owner="payments-data",
                upstream=("raw.payment_ledger",),
                columns={
                    "amount": ColumnSemantics("amount", "Giá trị giao dịch", ("doanh thu", "revenue", "tiền", "giá trị"), "gmv"),
                    "region": ColumnSemantics("region", "Khu vực địa lý", ("vùng", "miền", "khu vực")),
                },
            ),
        ]
    )
