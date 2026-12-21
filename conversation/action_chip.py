"""Deterministic action chip generator from validated Intent JSON."""
from __future__ import annotations

from typing import Any


def build_action_chip(intent_obj: dict[str, Any]) -> str:
    intent = intent_obj.get("intent", "out_of_scope")
    slots = intent_obj.get("slots") or {}
    if intent_obj.get("needs_clarification"):
        return f"clarify · {intent_obj.get('clarify_reason') or 'cần làm rõ câu hỏi'}"

    target = slots.get("target_finding_id")
    if intent == "explain_finding":
        return f"explain({target or '?'})"
    if intent == "provenance":
        return f"provenance({target or '?'})"
    if intent == "derive":
        op = slots.get("derive_op") or "pct_change"
        lk = slots.get("left_key") or "?"
        rk = slots.get("right_key") or "?"
        return f"derive({op}: {lk}, {rk})"
    if intent == "drill":
        parts = [f"drill({target or '?'})"]
        for f in slots.get("add_filters") or []:
            parts.append(f"lọc {f['col']} {f['op']} {f['value']}")
        if slots.get("split_by"):
            parts.append(f"tách theo {slots['split_by']}")
        return " · ".join(parts)
    if intent == "compare":
        if slots.get("compare_dimension"):
            return f"compare({target or '?'} · theo {slots['compare_dimension']})"
        lf = ", ".join(f"{f['col']}={f['value']}" for f in (slots.get("left_filters") or []))
        rf = ", ".join(f"{f['col']}={f['value']}" for f in (slots.get("right_filters") or []))
        return f"compare({lf or 'left'} vs {rf or 'right'})"
    if intent == "new_analysis":
        at = slots.get("analysis_type") or "?"
        p = slots.get("analysis_params") or {}
        if at == "contribution":
            return f"contribution({p.get('measure', '?')} · theo {p.get('dimension', '?')} · mốc {p.get('split_at', '?')})"
        summary = ", ".join(f"{k}={v}" for k, v in p.items())
        return f"new_analysis({at}: {summary})"
    if intent == "report_edit":
        op = slots.get("edit_op") or "pin"
        return f"report_edit({op}: {target or '?'})"
    return f"refuse · {slots.get('refuse_reason') or 'ngoài phạm vi'}"
