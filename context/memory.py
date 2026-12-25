"""Knowledge & Memory store for EDA: golden examples, runbooks, and user corrections.

Uses append-only JSONL locally; clean interface ready to swap in a vector index later.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class MemoryEntry:
    kind: str  # "golden_query" | "user_correction" | "runbook" | "glossary"
    dataset: str
    text: str
    user_id: str = "system"
    metadata: dict[str, Any] | None = None
    created_at: str = ""


class KnowledgeMemory:
    """Stores and retrieves lightweight organizational context for EDA agents."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else None
        self._entries: list[MemoryEntry] = []
        if self.path is not None and self.path.is_file():
            self._load()

    def _load(self) -> None:
        assert self.path is not None
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            raw = json.loads(line)
            self._entries.append(MemoryEntry(**raw))

    def add(
        self,
        *,
        kind: str,
        dataset: str,
        text: str,
        user_id: str = "system",
        metadata: dict[str, Any] | None = None,
    ) -> MemoryEntry:
        entry = MemoryEntry(
            kind=kind,
            dataset=dataset,
            text=text.strip(),
            user_id=user_id,
            metadata=metadata,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        self._entries.append(entry)
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(asdict(entry), ensure_ascii=False) + "\n")
        return entry

    def search(
        self,
        query: str = "",
        *,
        dataset: str | None = None,
        kinds: set[str] | None = None,
        limit: int = 5,
    ) -> list[MemoryEntry]:
        tokens = [t for t in query.lower().split() if t]
        scored: list[tuple[int, MemoryEntry]] = []
        for entry in self._entries:
            if dataset and entry.dataset not in ("*", dataset):
                continue
            if kinds and entry.kind not in kinds:
                continue
            text_low = entry.text.lower()
            score = sum(1 for t in tokens if t in text_low) if tokens else 1
            if score > 0:
                scored.append((score, entry))
        scored.sort(key=lambda pair: (pair[0], pair[1].created_at), reverse=True)
        return [e for _, e in scored[:limit]]

    def format_hints(self, dataset: str, query: str = "", *, limit: int = 4) -> str:
        entries = self.search(query, dataset=dataset, limit=limit)
        if not entries:
            return ""
        lines = ["Knowledge & Memory:"]
        for e in entries:
            lines.append(f"- [{e.kind}] {e.text}")
        return "\n".join(lines)
