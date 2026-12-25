"""Agent Registry: declares owner, purpose, version, status, allowed tools/data/models, and eval score."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class AgentEntry:
    name: str
    owner: str
    purpose: str
    version: str
    status: str = "active"  # "active" | "draft" | "deprecated"
    allowed_tools: frozenset[str] = field(default_factory=frozenset)
    allowed_datasets: frozenset[str] | None = None
    allowed_models: frozenset[str] = field(default_factory=frozenset)
    denied_columns: frozenset[str] = field(default_factory=frozenset)
    eval_summary: dict[str, Any] = field(default_factory=dict)

    def allows_model(self, model: str) -> bool:
        return not self.allowed_models or model in self.allowed_models

    def to_access_policy(self) -> Any:
        """Convert registry entry into an `mcp_data.AccessPolicy` (verify -> look up Registry)."""
        from mcp_data.access import AccessPolicy

        return AccessPolicy(
            allowed_tools=self.allowed_tools,
            allowed_datasets=self.allowed_datasets,
            denied_columns=self.denied_columns,
        )


class AgentRegistry:
    """Loads and serves governed agent definitions from YAML."""

    def __init__(self, entries: dict[str, AgentEntry] | None = None) -> None:
        self._entries: dict[str, AgentEntry] = dict(entries or {})

    @classmethod
    def from_yaml(cls, path: Path | str) -> "AgentRegistry":
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        entries: dict[str, AgentEntry] = {}
        for item in raw.get("agents", []):
            ds_raw = item.get("allowed_datasets")
            entry = AgentEntry(
                name=str(item["name"]),
                owner=str(item.get("owner", "unassigned")),
                purpose=str(item.get("purpose", "")),
                version=str(item.get("version", "0.1.0")),
                status=str(item.get("status", "active")),
                allowed_tools=frozenset(item.get("allowed_tools") or ()),
                allowed_datasets=frozenset(ds_raw) if ds_raw is not None else None,
                allowed_models=frozenset(item.get("allowed_models") or ()),
                denied_columns=frozenset(item.get("denied_columns") or ()),
                eval_summary=dict(item.get("eval_summary") or {}),
            )
            entries[entry.name] = entry
        return cls(entries)

    def get(self, name: str) -> AgentEntry | None:
        return self._entries.get(name)

    def list_active(self) -> list[AgentEntry]:
        return [e for e in self._entries.values() if e.status == "active"]

    def all_names(self) -> list[str]:
        return sorted(self._entries.keys())
