"""Intent Router: guided decoding into 8 fixed intents + deterministic heuristic fallback."""
from __future__ import annotations

import logging
import re
from typing import Any

from autoeda_harness.llm_client import LLMClient
from autoeda_harness.structured import call_structured
from autoeda_harness.tracing import traced

from .context import format_context_for_prompt

logger = logging.getLogger(__name__)

# Flat JSON Schema friendly to Ollama / vLLM / llama.cpp guided decoding
GUIDED_INTENT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["intent", "slots", "needs_clarification"],
    "properties": {
        "intent": {
            "type": "string",
            "enum": [
                "explain_finding",
                "provenance",
                "derive",
                "drill",
                "compare",
                "new_analysis",
                "report_edit",
                "out_of_scope",
            ],
        },
        "slots": {
            "type": "object",
            "properties": {
                "target_finding_id": {"type": ["string", "null"]},
                "add_filters": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": ["col", "op", "value"],
                        "properties": {
                            "col": {"type": "string"},
                            "op": {"type": "string", "enum": ["=", "!=", ">", ">=", "<", "<=", "in"]},
                            "value": {},
                        },
                    },
                },
                "split_by": {"type": ["string", "null"]},
                "compare_dimension": {"type": ["string", "null"]},
                "derive_op": {"type": ["string", "null"], "enum": ["diff", "pct_change", "ratio", "share", None]},
                "left_key": {"type": ["string", "null"]},
                "right_key": {"type": ["string", "null"]},
                "analysis_type": {
                    "type": ["string", "null"],
                    "enum": ["distribution", "correlation", "segment_compare", "anomaly", "trend", "contribution", None],
                },
                "analysis_params": {"type": ["object", "null"]},
                "edit_op": {"type": ["string", "null"], "enum": ["pin", "unpin", "hide", "unhide", "note", None]},
                "note_text": {"type": ["string", "null"]},
                "refuse_reason": {"type": ["string", "null"]},
                "scope": {"type": ["string", "null"], "enum": ["finding", "report", None]},
            },
        },
        "needs_clarification": {"type": "boolean"},
        "clarify_reason": {"type": ["string", "null"]},
    },
}


def _find_mentioned_col(text_low: str, cols: list[dict[str, Any]], *, role: str | None = None) -> str | None:
    for c in sorted(cols, key=lambda x: len(x["name"]), reverse=True):
        if role and c["role"] != role:
            continue
        if c["name"].lower() in text_low:
            return c["name"]
    return None


def _find_mentioned_filter(text_low: str, cols: list[dict[str, Any]]) -> list[dict[str, Any]]:
    filters: list[dict[str, Any]] = []
    for c in cols:
        for tv in c.get("top_values") or []:
            tv_str = str(tv)
            if tv_str and len(tv_str) >= 2 and re.search(rf"\b{re.escape(tv_str.lower())}\b", text_low):
                filters.append({"col": c["name"], "op": "=", "value": tv_str})
                break
    return filters


def classify_intent_heuristic(user_text: str, ctx: dict[str, Any]) -> dict[str, Any]:
    """Deterministic fallback intent classifier for --no-llm / offline tests."""
    text_low = user_text.strip().lower()
    cols = ctx.get("columns") or []
    focus_id = ctx.get("focus_finding_id")
    focus_finding = ctx.get("focus_finding")
    measures = [c["name"] for c in cols if c["role"] == "measure"]
    dims = [c["name"] for c in cols if c["role"] == "dimension"]
    times = [c["name"] for c in cols if c["role"] == "time"]

    # 1. Out of scope: forecasting / strict causation
    if any(kw in text_low for kw in ("dự báo", "forecast", "tháng sau", "tương lai", "tạo metric", "tạo stat", "nhân quả", "nguyên nhân gốc")):
        return {
            "intent": "out_of_scope",
            "slots": {"refuse_reason": "Hệ thống không dự báo tương lai hay kết luận nhân quả."},
            "needs_clarification": False,
        }

    # 2. Report edit
    if any(kw in text_low for kw in ("ghim", "pin")):
        return {"intent": "report_edit", "slots": {"target_finding_id": focus_id, "edit_op": "pin"}, "needs_clarification": False}
    if any(kw in text_low for kw in ("bỏ ghim", "unpin")):
        return {"intent": "report_edit", "slots": {"target_finding_id": focus_id, "edit_op": "unpin"}, "needs_clarification": False}
    if any(kw in text_low for kw in ("ẩn", "hide")):
        return {"intent": "report_edit", "slots": {"target_finding_id": focus_id, "edit_op": "hide"}, "needs_clarification": False}
    if "ghi chú" in text_low or text_low.startswith("note:"):
        note = re.sub(r"^(?:ghi chú|note)\s*:?\s*", "", user_text.strip(), flags=re.IGNORECASE)
        return {
            "intent": "report_edit",
            "slots": {"target_finding_id": focus_id, "edit_op": "note", "note_text": note or user_text.strip()},
            "needs_clarification": False,
        }

    # 3. Provenance
    if any(kw in text_low for kw in ("tính thế nào", "tính như nào", "sample", "lấy mẫu", "nguồn gốc", "provenance", "partition", "sql")):
        return {"intent": "provenance", "slots": {"target_finding_id": focus_id}, "needs_clarification": False}

    # 4. Derive (use word boundaries so 'ratio' does not match 'duration_sec')
    if (
        any(kw in text_low for kw in ("giảm bao nhiêu %", "tăng bao nhiêu %", "bao nhiêu phần trăm", "gấp mấy lần", "tỷ lệ", "chênh lệch bao nhiêu", "hiệu số"))
        or re.search(r"\b(?:pct|ratio|diff)\b", text_low)
    ):
        if any(kw in text_low for kw in ("gấp mấy lần", "lần")) or re.search(r"\bratio\b", text_low):
            op = "ratio"
        elif any(kw in text_low for kw in ("chênh lệch", "hiệu số")) or re.search(r"\bdiff\b", text_low):
            op = "diff"
        else:
            op = "pct_change"
        lk, rk = None, None
        if focus_finding:
            keys = set((focus_finding.get("numbers") or {}).keys())
            if {"before_mean", "after_mean"}.issubset(keys):
                lk, rk = "before_mean", "after_mean"
            elif {"rest_mean", "top_mean"}.issubset(keys):
                lk, rk = "rest_mean", "top_mean"
            elif {"total_before", "total_after"}.issubset(keys):
                lk, rk = "total_before", "total_after"
        return {
            "intent": "derive",
            "slots": {"target_finding_id": focus_id, "derive_op": op, "left_key": lk, "right_key": rk},
            "needs_clarification": False,
        }

    # 5. "Tại sao" -> contribution decomposition (NEVER causal conclusion)
    if any(kw in text_low for kw in ("tại sao", "vì sao", "why", "đóng góp")):
        tc = times[0] if times else None
        m = _find_mentioned_col(text_low, cols, role="measure") or (
            focus_finding["params"].get("measure") if focus_finding else (measures[0] if measures else None)
        )
        d = _find_mentioned_col(text_low, cols, role="dimension") or (dims[0] if dims else None)
        if tc and m and d:
            split_at = "2026-11-15"
            date_m = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", text_low)
            if date_m:
                split_at = date_m.group(1)
            return {
                "intent": "new_analysis",
                "slots": {
                    "target_finding_id": focus_id,
                    "analysis_type": "contribution",
                    "analysis_params": {"time_col": tc, "measure": m, "dimension": d, "split_at": split_at, "agg": "mean"},
                },
                "needs_clarification": False,
            }
        return {
            "intent": "out_of_scope",
            "slots": {"refuse_reason": "Dataset không có đủ cột time/measure/dimension để phân rã đóng góp."},
            "needs_clarification": False,
        }

    # 6. Drill (supports "tách cái này theo <col>" as well as "tách theo <col>")
    if (
        re.search(r"\btách\b.*?\btheo\b", text_low)
        or any(kw in text_low for kw in ("split by", "chỉ xem", "lọc", "filter", "riêng"))
    ):
        split_dim = None
        split_m = re.search(r"(?:\btách\b.*?\btheo|\bsplit by)\s+([A-Za-z0-9_]+)", text_low)
        if split_m:
            raw_tok = split_m.group(1)
            # Match exact column name case-insensitively, or keep raw token for validator clarification
            exact_col = next((c["name"] for c in cols if c["name"].lower() == raw_tok.lower()), None)
            if exact_col:
                split_dim = exact_col
            else:
                # Handle "tách theo cột fake_column_xyz"
                col_after = re.search(r"(?:\btách\b.*?\btheo\s+cột|\bsplit by)\s+([A-Za-z0-9_]+)", text_low)
                split_dim = col_after.group(1) if col_after else raw_tok
        filters = _find_mentioned_filter(text_low, cols)
        return {
            "intent": "drill",
            "slots": {"target_finding_id": focus_id, "add_filters": filters, "split_by": split_dim},
            "needs_clarification": False,
        }

    # 7. New analysis (check BEFORE compare so "tương quan với X" doesn't hit " với ")
    if any(kw in text_low for kw in ("tương quan", "correlation")):
        m = _find_mentioned_col(text_low, cols, role="measure")
        target_cols = [m] + [x for x in measures if x != m] if m else measures
        return {
            "intent": "new_analysis",
            "slots": {"analysis_type": "correlation", "analysis_params": {"columns": target_cols[:6]}},
            "needs_clarification": False,
        }
    if any(kw in text_low for kw in ("phân phối", "distribution", "histogram", "skew")):
        m = _find_mentioned_col(text_low, cols, role="measure") or (measures[0] if measures else None)
        return {
            "intent": "new_analysis",
            "slots": {"analysis_type": "distribution", "analysis_params": {"column": m}},
            "needs_clarification": False,
        }

    # 8. Compare (leave compare_dimension=None if omitted so orchestrator picks an unanalyzed dimension)
    if any(kw in text_low for kw in ("so ", "so sánh", "compare", " với ", " vs ")):
        dim = _find_mentioned_col(text_low, cols, role="dimension")
        return {
            "intent": "compare",
            "slots": {"target_finding_id": focus_id, "compare_dimension": dim},
            "needs_clarification": False,
        }

    # 8b. Report-wide overview / profile stats question (don't force focus_finding_id)
    if any(
        kw in text_low
        for kw in (
            "tổng quan",
            "có gì nổi bật",
            "phát hiện nào",
            "finding nào",
            "min",
            "max",
            "p50",
            "p95",
            "phân vị",
            "bao nhiêu dòng",
            "bao nhiêu cột",
            "thiếu ngày",
            "thiếu partition",
            "missing",
            "null",
            "cột nào",
            "lớn nhất",
            "nhỏ nhất",
            "cao nhất",
            "thấp nhất",
            "tất cả",
            "so với các",
        )
    ):
        return {
            "intent": "explain_finding",
            "slots": {"target_finding_id": focus_id, "scope": "report"},
            "needs_clarification": False,
        }

    # 9. Explain finding
    if any(kw in text_low for kw in ("giải thích", "nói gì", "tốt hay xấu", "ý nghĩa", "explain", "tóm tắt")):
        return {"intent": "explain_finding", "slots": {"target_finding_id": focus_id}, "needs_clarification": False}

    # Unknown column trap check
    unknown_col_match = re.search(r"cột\s+([A-Za-z_][A-Za-z0-9_]*)", text_low)
    if unknown_col_match:
        cand = unknown_col_match.group(1)
        if cand not in {c["name"].lower() for c in cols}:
            return {
                "intent": "drill",
                "slots": {"target_finding_id": focus_id, "split_by": cand},
                "needs_clarification": False,
            }

    return {"intent": "explain_finding", "slots": {"target_finding_id": focus_id}, "needs_clarification": False}


@traced("conversation.route_intent")
def route_intent(
    user_text: str,
    ctx: dict[str, Any],
    *,
    llm_client: LLMClient | None = None,
    use_llm: bool = True,
    user_id: str | None = None,
    session_id: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Classify user question into one of 8 intents. Returns (intent_obj, debug_info)."""
    if not use_llm or llm_client is None:
        return classify_intent_heuristic(user_text, ctx), {"source": "heuristic", "attempts": 0}

    prompt_ctx = format_context_for_prompt(ctx)
    system_prompt = (
        "You are an AutoEDA Intent Router. Classify the user's follow-up question (Vietnamese or mixed English) "
        "STRICTLY into one of 8 intents:\n"
        "- explain_finding: explain the focused finding, answer report-wide/profile questions (set slots.scope='report' for overview/min/max/p95/missing/other findings), or whether it's good/bad\n"
        "- provenance: how a number was computed, filters, sampling, partition, engine\n"
        "- derive: arithmetic on existing numbers (diff, pct_change, ratio, share)\n"
        "- drill: filter by a value or split_by a dimension on the focused finding\n"
        "- compare: compare segments/dimensions or two groups\n"
        "- new_analysis: run a new analysis from enum (distribution, correlation, segment_compare, anomaly, trend, contribution). "
        "IMPORTANT: for 'why' / 'tại sao' drop/rise questions, choose new_analysis with analysis_type='contribution' (segment decomposition, NOT causation).\n"
        "- report_edit: pin, unpin, hide, unhide, or add note to a finding\n"
        "- out_of_scope: forecasting future ('tháng sau', 'dự báo'), causal claims, creating new metrics/stats\n\n"
        "Few-shot examples:\n"
        "1) 'tách cái này theo app_version' -> {\"intent\":\"drill\",\"slots\":{\"target_finding_id\":\"<focus>\",\"split_by\":\"app_version\"},\"needs_clarification\":false}\n"
        "2) 'giảm bao nhiêu %?' -> {\"intent\":\"derive\",\"slots\":{\"target_finding_id\":\"<focus>\",\"derive_op\":\"pct_change\",\"left_key\":\"before_mean\",\"right_key\":\"after_mean\"},\"needs_clarification\":false}\n"
        "3) 'số này có sample không?' -> {\"intent\":\"provenance\",\"slots\":{\"target_finding_id\":\"<focus>\"},\"needs_clarification\":false}\n"
        "4) 'tại sao events giảm?' -> {\"intent\":\"new_analysis\",\"slots\":{\"analysis_type\":\"contribution\",\"analysis_params\":{\"time_col\":\"dt\",\"measure\":\"events\",\"dimension\":\"platform\",\"split_at\":\"2026-11-15\",\"agg\":\"mean\"}},\"needs_clarification\":false}\n"
        "5) 'ghim cái này' -> {\"intent\":\"report_edit\",\"slots\":{\"target_finding_id\":\"<focus>\",\"edit_op\":\"pin\"},\"needs_clarification\":false}\n"
        "6) 'dự báo tháng sau?' -> {\"intent\":\"out_of_scope\",\"slots\":{\"refuse_reason\":\"Không hỗ trợ dự báo\"},\"needs_clarification\":false}\n\n"
        "Use ONLY exact column names and values from the context below. Return JSON matching the schema only."
    )
    user_prompt = f"Context:\n{prompt_ctx}\n\nUser question: {user_text}"

    try:
        raw, attempts = call_structured(
            llm_client,
            messages=[{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
            json_schema=GUIDED_INTENT_SCHEMA,
            schema_name="autoeda_intent",
            role="router",
            user_id=user_id,
            session_id=session_id,
        )
        return raw, {
            "source": "llm",
            "attempts": attempts,
            "system_prompt": system_prompt,
            "user_prompt": user_prompt,
            "raw_output": raw,
        }
    except Exception as exc:
        logger.warning("Intent Router LLM failed (%s); falling back to heuristic", exc)
        fb = classify_intent_heuristic(user_text, ctx)
        return fb, {
            "source": "llm_fallback",
            "attempts": 0,
            "error": str(exc),
            "system_prompt": system_prompt,
            "user_prompt": user_prompt,
        }
