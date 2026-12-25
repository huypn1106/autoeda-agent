"""Compact per-turn context builder: summary, focus finding, last 3 intents, compact columns."""
from __future__ import annotations

from typing import Any

from autoeda_harness.gateway import contains_pii
from profiler.profiler import is_sensitive_column


def build_turn_context(
    report: dict[str, Any],
    *,
    focus_finding_id: str | None = None,
    max_recent_turns: int = 3,
    max_cols: int = 30,
    semantic_hints: str | None = None,
) -> dict[str, Any]:
    hydrated = report.get("hydrated_findings") or []
    visible = [h for h in hydrated if not h.get("hidden")]

    focus_finding: dict[str, Any] | None = None
    if focus_finding_id:
        for h in hydrated:
            if h["finding_id"] == focus_finding_id:
                focus_finding = h["finding"]
                break

    # Compact recent turns as Intent JSON (never full raw transcript)
    raw_turns = report.get("turns") or []
    recent_turns = [
        {
            "turn_id": t["turn_id"],
            "intent": t["intent"]["intent"],
            "slots": t["intent"]["slots"],
            "result_kind": t["result"]["kind"],
            "finding_ids": t["result"].get("finding_ids", []),
        }
        for t in raw_turns[-max_recent_turns:]
    ]

    profile = report.get("profile") or {}
    cols = profile.get("columns") or []
    ranked_cols = sorted(
        cols,
        key=lambda c: (
            0 if c["role"] == "time" else (1 if c["role"] == "dimension" and not c.get("is_constant") else (2 if c["role"] == "measure" else 3)),
            c.get("null_rate", 0.0),
        ),
    )[:max_cols]
    compact_cols = [
        {
            "name": c["name"],
            "role": c["role"],
            "distinct": c.get("distinct_count", {}).get("value"),
            "top_values": (
                []
                if is_sensitive_column(c["name"])
                else [
                    tk["value"]
                    for tk in (c.get("top_k") or [])[:6]
                    if not contains_pii(str(tk.get("value", "")))
                ]
            ),
        }
        for c in ranked_cols
    ]

    finding_summaries = [
        {
            "finding_id": h["finding_id"],
            "type": h["finding"]["analysis"]["type"],
            "params": h["finding"]["analysis"]["params"],
            "filters": h["finding"].get("filters", []),
            "signal_score": h["finding"].get("signal_score"),
            "number_keys": list((h["finding"].get("numbers") or {}).keys()),
        }
        for h in visible[:12]
    ]

    return {
        "report_id": report["report_id"],
        "version": report["version"],
        "summary": (report.get("summary") or {}).get("text", ""),
        "focus_finding_id": focus_finding_id,
        "focus_finding": (
            {
                "finding_id": focus_finding["finding_id"],
                "type": focus_finding["analysis"]["type"],
                "params": focus_finding["analysis"]["params"],
                "filters": focus_finding.get("filters", []),
                "direction": focus_finding.get("direction"),
                "numbers": focus_finding.get("numbers", {}),
                "provenance": focus_finding.get("provenance", {}),
            }
            if focus_finding
            else None
        ),
        "findings": finding_summaries,
        "recent_turns": recent_turns,
        "columns": compact_cols,
        "total_columns": len(cols),
        "semantic_hints": semantic_hints or "",
    }


def format_context_for_prompt(ctx: dict[str, Any]) -> str:
    lines = [
        f"Report: {ctx['report_id']} v{ctx['version']} | Summary: {ctx['summary']}",
        f"Focus finding: {ctx['focus_finding_id'] or 'NONE'}",
    ]
    if ctx["focus_finding"]:
        ff = ctx["focus_finding"]
        lines.append(
            f"Focus detail: type={ff['type']} params={ff['params']} filters={ff['filters']} "
            f"direction={ff.get('direction')} numbers={list(ff['numbers'].keys())}"
        )
    lines.append("Available findings:")
    for f in ctx["findings"][:8]:
        lines.append(f"- {f['finding_id']}: {f['type']} {f['params']} filters={f['filters']} keys={f['number_keys']}")
    if ctx["recent_turns"]:
        lines.append("Last turns (Intent JSON):")
        for t in ctx["recent_turns"]:
            lines.append(f"- {t['turn_id']}: {t['intent']} {t['slots']} -> {t['finding_ids']}")
    lines.append(f"Columns ({len(ctx['columns'])}/{ctx['total_columns']}):")
    for c in ctx["columns"]:
        tv = f" values={c['top_values']}" if c["top_values"] else ""
        lines.append(f"- {c['name']} (role={c['role']}, distinct={c['distinct']}{tv})")
    if ctx.get("semantic_hints"):
        lines.append("Semantic context & memory:")
        lines.append(ctx["semantic_hints"])
    return "\n".join(lines)
