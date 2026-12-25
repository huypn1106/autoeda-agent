"""Enforce architectural boundary: engine/ must never import agent/ or LLM clients."""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENGINE_DIR = ROOT / "engine"
MCP_DATA_DIR = ROOT / "mcp_data"
FORBIDDEN_PREFIXES = (
    "agent",
    "autoeda_harness.llm_client",
    "autoeda_harness.structured",
    "openai",
    "litellm",
)
MCP_FORBIDDEN_PREFIXES = (
    "agent",
    "conversation",
    "autoeda_harness.llm_client",
    "autoeda_harness.structured",
    "openai",
    "litellm",
)


def _iter_imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.append(node.module)
    return imports


def test_engine_has_no_llm_or_agent_imports() -> None:
    violations: list[str] = []
    for py_file in ENGINE_DIR.rglob("*.py"):
        for mod in _iter_imports(py_file):
            if any(mod == prefix or mod.startswith(prefix + ".") for prefix in FORBIDDEN_PREFIXES):
                violations.append(f"{py_file.relative_to(ROOT)} imports forbidden module '{mod}'")
    assert not violations, "Boundary violations found:\n" + "\n".join(violations)


def test_mcp_data_has_no_agent_or_llm_imports() -> None:
    violations: list[str] = []
    for py_file in MCP_DATA_DIR.rglob("*.py"):
        for mod in _iter_imports(py_file):
            if any(mod == prefix or mod.startswith(prefix + ".") for prefix in MCP_FORBIDDEN_PREFIXES):
                violations.append(f"{py_file.relative_to(ROOT)} imports forbidden module '{mod}'")
    assert not violations, "MCP data boundary violations found:\n" + "\n".join(violations)


def test_agents_do_not_call_engine_router_directly() -> None:
    """Agent workers and pipeline must go through MCPDataClient, not EngineRouter methods directly."""
    checked = [
        ROOT / "agent" / "pipeline.py",
        ROOT / "agent" / "workers" / "base.py",
        ROOT / "conversation" / "validator.py",
        ROOT / "conversation" / "orchestrator.py",
    ]
    forbidden_calls = (".run_analysis(", ".run_topk(", "ds_profiler.profile(")
    violations: list[str] = []
    for py_file in checked:
        text = py_file.read_text(encoding="utf-8")
        for line_no, line in enumerate(text.splitlines(), start=1):
            if "data_client." in line or "data." in line:
                continue
            for pat in forbidden_calls:
                if pat in line:
                    violations.append(f"{py_file.relative_to(ROOT)}:{line_no} calls '{pat}' directly")
    assert not violations, "Direct engine/profiler bypass found:\n" + "\n".join(violations)
