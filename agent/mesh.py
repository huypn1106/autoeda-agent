"""EDA Agent Mesh definitions: explicit roles and workflow stage metadata.

Maps the EDA lane of the AI Agent Mesh:
- analytics_agent (orchestrator + planner)
- stats_agent (executes governed MCP statistical tools)
- verifier_agent (writes Vietnamese narrative + runs number_guard)
- synthesizer (deterministic dedup + ranking)
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AgentRoleSpec:
    name: str
    mesh_group: str
    description: str
    uses_llm: bool
    allowed_mcp_tools: tuple[str, ...] = ()


EDA_MESH_ROLES: dict[str, AgentRoleSpec] = {
    "eda_pipeline": AgentRoleSpec(
        name="eda_pipeline",
        mesh_group="analytics_agent",
        description="Coordinates profile -> plan -> stats workers -> guard -> synthesize inside a RunBudget.",
        uses_llm=False,
        allowed_mcp_tools=("data.profile", "catalog.search"),
    ),
    "eda_planner": AgentRoleSpec(
        name="eda_planner",
        mesh_group="analytics_agent",
        description="Selects constrained analysis tasks from profile + semantic context using guided JSON Schema.",
        uses_llm=True,
        allowed_mcp_tools=("catalog.search",),
    ),
    "eda_worker": AgentRoleSpec(
        name="eda_worker",
        mesh_group="stats_agent",
        description="Executes one statistical analysis via MCPDataClient and attaches ChartSpec + provenance.",
        uses_llm=False,
        allowed_mcp_tools=("data.run_analysis",),
    ),
    "eda_narrative_guard": AgentRoleSpec(
        name="eda_narrative_guard",
        mesh_group="analytics_agent",
        description="Drafts concise Vietnamese explanation and enforces hard number_guard verification/fallback.",
        uses_llm=True,
        allowed_mcp_tools=(),
    ),
    "eda_synthesizer": AgentRoleSpec(
        name="eda_synthesizer",
        mesh_group="analytics_agent",
        description="Deterministically deduplicates findings and ranks by signal_score.",
        uses_llm=False,
        allowed_mcp_tools=(),
    ),
}
