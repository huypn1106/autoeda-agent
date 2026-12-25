"""Agent identity & access verification hook at the MCP Data API boundary."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class AccessDeniedError(PermissionError):
    """Raised when a caller is not allowed to invoke an MCP data tool on a dataset/column."""


@dataclass(frozen=True)
class CallerContext:
    """Identity propagated from entry point -> agent -> MCP data tool."""

    user_id: str = "user_alice"
    agent_name: str = "autoeda_agent"
    roles: frozenset[str] = field(default_factory=frozenset)


@dataclass(frozen=True)
class AccessPolicy:
    """Minimal policy model for allowed tools, datasets, and denied columns.

    By default (all sets empty), local demo runs permissively so existing workflows work unchanged.
    """

    allowed_tools: frozenset[str] | None = None
    allowed_datasets: frozenset[str] | None = None
    denied_columns: frozenset[str] = field(default_factory=frozenset)
    denied_dataset_columns: dict[str, frozenset[str]] = field(default_factory=dict)


def dataset_label(dataset_ref: dict[str, Any]) -> str:
    """Canonical human-readable dataset identifier for policies and audit records."""
    if dataset_ref.get("kind") == "doris":
        return f"{dataset_ref.get('db', '')}.{dataset_ref.get('table', '')}"
    return str(dataset_ref.get("path", ""))


def _extract_referenced_columns(
    params: dict[str, Any] | None = None,
    filters: list[dict[str, Any]] | None = None,
    columns: list[str] | None = None,
) -> set[str]:
    refs: set[str] = set()
    if columns:
        refs.update(str(c) for c in columns if c)
    for key in ("column", "measure", "dimension", "time_col", "split_by"):
        val = (params or {}).get(key)
        if val:
            refs.add(str(val))
    for col in (params or {}).get("columns") or []:
        if col:
            refs.add(str(col))
    for f in filters or []:
        col = f.get("col")
        if col:
            refs.add(str(col))
    return refs


def verify_tool_access(
    ctx: CallerContext,
    tool_name: str,
    dataset_ref: dict[str, Any],
    *,
    policy: AccessPolicy | None = None,
    params: dict[str, Any] | None = None,
    filters: list[dict[str, Any]] | None = None,
    columns: list[str] | None = None,
) -> None:
    """Verify caller identity and policy before executing any MCP data tool.

    Raises AccessDeniedError on policy violation.
    """
    if policy is None:
        return

    if policy.allowed_tools is not None and tool_name not in policy.allowed_tools:
        raise AccessDeniedError(
            f"Caller {ctx.agent_name} (user={ctx.user_id}) is not allowed to call tool {tool_name!r}."
        )

    ds = dataset_label(dataset_ref)
    if policy.allowed_datasets is not None and ds not in policy.allowed_datasets:
        raise AccessDeniedError(
            f"Caller {ctx.agent_name} (user={ctx.user_id}) cannot access dataset {ds!r}."
        )

    blocked = set(policy.denied_columns) | set(policy.denied_dataset_columns.get(ds, frozenset()))
    if blocked:
        referenced = _extract_referenced_columns(params=params, filters=filters, columns=columns)
        hit = sorted(referenced & blocked)
        if hit:
            raise AccessDeniedError(
                f"Caller {ctx.agent_name} (user={ctx.user_id}) cannot access restricted columns {hit} on {ds!r}."
            )
