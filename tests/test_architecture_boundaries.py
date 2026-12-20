"""Enforce architectural boundary: engine/ must never import agent/ or LLM clients."""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENGINE_DIR = ROOT / "engine"
FORBIDDEN_PREFIXES = (
    "agent",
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
