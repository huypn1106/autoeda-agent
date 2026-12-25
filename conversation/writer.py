"""Answer writer with report-wide + profile context, number guard, retry, and causal check."""
from __future__ import annotations

import logging
import re
from typing import Any

from autoeda_harness.llm_client import LLMClient
from autoeda_harness.number_guard import verify_narrative_numbers

logger = logging.getLogger(__name__)

# Flag causal wording when summarizing a contribution (decomposition) finding
_CAUSAL_WORDS_RE = re.compile(r"\b(?:nguyên nhân|gây ra|bởi vì|do là)\b", re.IGNORECASE)


def collect_report_numbers(report: dict[str, Any]) -> dict[str, Any]:
    """Flatten numeric values across every finding AND profile stats for report-wide number guard."""
    merged: dict[str, Any] = {}
    for h in report.get("hydrated_findings") or []:
        f = h["finding"]
        fid = f["finding_id"]
        for k, v in (f.get("numbers") or {}).items():
            merged[f"{fid}.{k}"] = v

    profile = report.get("profile") or {}
    if profile.get("row_count") is not None:
        merged["profile.row_count"] = float(profile["row_count"])
    cols = profile.get("columns") or []
    if cols:
        merged["profile.column_count"] = float(len(cols))
    for c in cols:
        cname = c.get("name", "col")
        if isinstance(c.get("null_rate"), (int, float)):
            merged[f"profile.{cname}.null_rate"] = float(c["null_rate"])
            merged[f"profile.{cname}.null_pct"] = round(float(c["null_rate"]) * 100.0, 2)
        dc = (c.get("distinct_count") or {}).get("value")
        if isinstance(dc, (int, float)):
            merged[f"profile.{cname}.distinct"] = float(dc)
        for edge in ("min_value", "max_value"):
            if isinstance(c.get(edge), (int, float)):
                merged[f"profile.{cname}.{edge}"] = float(c[edge])
        for qk, qv in (c.get("quantiles") or {}).items():
            val = qv.get("value") if isinstance(qv, dict) else qv
            if isinstance(val, (int, float)):
                merged[f"profile.{cname}.{qk}"] = float(val)
        for tk in (c.get("top_k") or [])[:5]:
            tval = str(tk.get("value", "v"))
            if isinstance(tk.get("count"), (int, float)):
                merged[f"profile.{cname}.topk.{tval}.count"] = float(tk["count"])
            if isinstance(tk.get("share"), (int, float)):
                merged[f"profile.{cname}.topk.{tval}.share"] = float(tk["share"])
    return merged


def _build_context_block(
    report: dict[str, Any],
    focus_finding: dict[str, Any] | None,
    extra_numbers: dict[str, Any] | None = None,
) -> str:
    """Build compact prompt context containing focus numbers, all findings, and profile stats."""
    lines: list[str] = []
    if focus_finding is not None:
        focus_nums = focus_finding.get("numbers") or {}
        lines.append(
            f"Focus finding {focus_finding['finding_id']} ({focus_finding['analysis']['type']} "
            f"params={focus_finding['analysis'].get('params')} filters={focus_finding.get('filters', [])}):"
        )
        for k, v in focus_nums.items():
            val = v.get("value") if isinstance(v, dict) else v
            lines.append(f"- {k}: {val}")

    if extra_numbers:
        lines.append("Derived / extra numbers:")
        for k, v in extra_numbers.items():
            val = v.get("value") if isinstance(v, dict) else v
            lines.append(f"- {k}: {val}")

    visible = [h for h in (report.get("hydrated_findings") or []) if not h.get("hidden")]
    others = [
        h for h in visible if focus_finding is None or h["finding_id"] != focus_finding["finding_id"]
    ]
    if others:
        lines.append("Other findings in report:")
        for h in others[:8]:
            f = h["finding"]
            short_nums = ", ".join(
                f"{k}={round(float(v['value']), 2) if isinstance(v, dict) and isinstance(v.get('value'), (int, float)) else (v.get('value') if isinstance(v, dict) else v)}"
                for k, v in list((f.get("numbers") or {}).items())[:5]
            )
            lines.append(
                f"- {f['finding_id']} ({f['analysis']['type']}, score={f.get('signal_score')}): "
                f"{f['analysis'].get('params')} | {short_nums}"
            )

    profile = report.get("profile") or {}
    if profile:
        cols = profile.get("columns") or []
        missing = profile.get("missing_partitions") or []
        lines.append(
            f"Profile: rows={profile.get('row_count')}, cols={len(cols)}, "
            f"missing_partitions={missing}"
        )
        for c in cols[:15]:
            parts = [f"role={c.get('role')}"]
            if c.get("null_rate"):
                parts.append(f"null={round(float(c['null_rate']) * 100, 1)}%")
            if isinstance(c.get("min_value"), (int, float)) and isinstance(c.get("max_value"), (int, float)):
                parts.append(f"min={round(float(c['min_value']), 2)}, max={round(float(c['max_value']), 2)}")
            qs = c.get("quantiles") or {}
            if qs.get("p50", {}).get("value") is not None:
                parts.append(f"p50={round(float(qs['p50']['value']), 2)}")
            if qs.get("p95", {}).get("value") is not None:
                parts.append(f"p95={round(float(qs['p95']['value']), 2)}")
            tks = c.get("top_k") or []
            if tks:
                parts.append(f"top={[(t['value'], t['count']) for t in tks[:3]]}")
            lines.append(f"- col {c.get('name')}: {', '.join(parts)}")
    return "\n".join(lines)


def has_causal_claim(text: str) -> bool:
    return bool(_CAUSAL_WORDS_RE.search(text))


def build_smart_fallback(
    question: str,
    report: dict[str, Any],
    focus_finding: dict[str, Any] | None,
    default_fallback: str,
) -> str:
    """Deterministic fallback that answers profile/overview questions instead of repeating one card."""
    q_low = (question or "").lower()
    profile = report.get("profile") or {}
    cols = profile.get("columns") or []
    visible = [h for h in (report.get("hydrated_findings") or []) if not h.get("hidden")]

    # 1. Missing partition / row count / column stats
    if any(kw in q_low for kw in ("thiếu ngày", "thiếu partition", "missing")):
        missing = profile.get("missing_partitions") or []
        return (
            f"Các partition bị thiếu: {', '.join(missing)}."
            if missing
            else "Dataset không ghi nhận partition bị thiếu."
        )
    if any(kw in q_low for kw in ("bao nhiêu dòng", "bao nhiêu cột", "quy mô")):
        return (
            f"Dataset có {int(profile.get('row_count', 0)):,} dòng và {len(cols)} cột "
            f"({len(visible)} finding đang hiển thị trong report)."
        )

    mentioned_col = next(
        (c for c in sorted(cols, key=lambda x: len(x["name"]), reverse=True) if c["name"].lower() in q_low),
        None,
    )
    if mentioned_col and any(kw in q_low for kw in ("min", "max", "p50", "p95", "phân vị", "null", "nhỏ nhất", "lớn nhất")):
        parts = [f"Cột {mentioned_col['name']} (role={mentioned_col.get('role')})"]
        if isinstance(mentioned_col.get("null_rate"), (int, float)):
            parts.append(f"null={round(float(mentioned_col['null_rate']) * 100, 2)}%")
        if isinstance(mentioned_col.get("min_value"), (int, float)):
            parts.append(f"min={round(float(mentioned_col['min_value']), 2)}")
        if isinstance(mentioned_col.get("max_value"), (int, float)):
            parts.append(f"max={round(float(mentioned_col['max_value']), 2)}")
        qs = mentioned_col.get("quantiles") or {}
        if isinstance((qs.get("p50") or {}).get("value"), (int, float)):
            parts.append(f"p50={round(float(qs['p50']['value']), 2)}")
        if isinstance((qs.get("p95") or {}).get("value"), (int, float)):
            parts.append(f"p95={round(float(qs['p95']['value']), 2)}")
        return ", ".join(parts) + "."

    # 2. Report-wide overview
    if focus_finding is None or any(
        kw in q_low for kw in ("tổng quan", "có gì nổi bật", "phát hiện nào", "finding nào", "tóm tắt report", "tất cả")
    ):
        if not visible:
            return "Report hiện chưa có finding nào."
        top_lines = [
            f"{h['finding_id']} ({h['finding']['analysis']['type']}, score={h['finding'].get('signal_score')})"
            for h in visible[:4]
        ]
        return (
            f"Report v{report.get('version')} có {len(visible)} finding trên "
            f"{int(profile.get('row_count', 0)):,} dòng. Mạnh nhất: {', '.join(top_lines)}."
        )

    return default_fallback


async def write_grounded_answer(
    *,
    question: str,
    focus_finding: dict[str, Any] | None,
    report: dict[str, Any],
    fallback_text: str,
    extra_numbers: dict[str, Any] | None = None,
    llm_client: LLMClient | None = None,
    use_llm: bool = True,
    user_id: str | None = None,
    session_id: str | None = None,
) -> tuple[str, str, list[dict[str, Any]]]:
    """Write a grounded Vietnamese answer using focus + report + profile numbers, with 1 retry.

    Returns (final_text, narrative_status, guard_attempts).
    """
    is_contribution = bool(focus_finding and focus_finding.get("analysis", {}).get("type") == "contribution")
    label_suffix = (
        " [Phân rã đóng góp theo segment, không phải kết luận nhân quả.]" if is_contribution else ""
    )
    smart_fb = build_smart_fallback(question, report, focus_finding, fallback_text)

    if not use_llm or llm_client is None:
        text = smart_fb + (label_suffix if is_contribution and "không phải" not in smart_fb.lower() else "")
        return text, "verified", []

    report_nums = collect_report_numbers(report)
    focus_nums = (focus_finding.get("numbers") or {}) if focus_finding else {}
    context_block = _build_context_block(report, focus_finding, extra_numbers=extra_numbers)

    causal_rule = (
        " KHÔNG dùng các từ nhân quả như 'nguyên nhân', 'gây ra', 'bởi vì'." if is_contribution else ""
    )
    sys_prompt = (
        "Bạn là chuyên gia phân tích dữ liệu. Trả lời TRỰC TIẾP câu hỏi của người dùng trong 1–3 câu tiếng Việt ngắn gọn, "
        "KHÔNG chép lại nguyên văn mô tả cũ nếu câu hỏi hỏi góc nhìn mới. "
        "CHỈ dùng ĐÚNG các số có trong context được cung cấp (dấu chấm cho thập phân). "
        "Tuyệt đối KHÔNG tự cộng trừ hay bịa thêm số mới." + causal_rule
    )
    usr_prompt = f"Câu hỏi: {question}\n\nContext & số liệu được phép dùng:\n{context_block}\n\nGợi ý tham chiếu: {smart_fb}"
    messages = [{"role": "system", "content": sys_prompt}, {"role": "user", "content": usr_prompt}]
    params = focus_finding["analysis"].get("params") if focus_finding else None
    filters = focus_finding.get("filters") if focus_finding else None
    guard_extra = {**report_nums, **(extra_numbers or {})}

    attempts: list[dict[str, Any]] = []
    try:
        for stage in ("draft_1", "retry_1"):
            draft = await llm_client.achat(
                messages,
                role="writer",
                temperature=0.0,
                user_id=user_id,
                metadata={"session_id": session_id, "stage": f"conv_answer_{stage}"},
            )
            chk = verify_narrative_numbers(
                draft,
                focus_nums,
                params=params,
                filters=filters,
                extra_numbers=guard_extra,
            )
            causal_bad = is_contribution and has_causal_claim(draft)
            ok = chk.ok and not causal_bad and bool(draft.strip())
            attempts.append(
                {
                    "stage": stage,
                    "draft": draft.strip(),
                    "ok": ok,
                    "matched": chk.matched,
                    "unmatched": chk.unmatched + (["causal_word"] if causal_bad else []),
                }
            )
            if ok:
                text = draft.strip()
                if is_contribution and "không phải" not in text.lower():
                    text += label_suffix
                return text, "verified", attempts

            # Prepare one bounded retry explaining exactly what failed
            if stage == "draft_1":
                reasons = []
                if chk.unmatched:
                    reasons.append(f"Các số KHÔNG khớp với dữ liệu: {chk.unmatched}")
                if causal_bad:
                    reasons.append("Không dùng từ ngữ nhân quả ('nguyên nhân', 'gây ra', 'bởi vì')")
                messages = messages + [
                    {"role": "assistant", "content": draft},
                    {
                        "role": "user",
                        "content": ". ".join(reasons) + ". Hãy viết lại 1–3 câu CHỈ dùng đúng các số trong context trên.",
                    },
                ]
    except Exception as exc:
        logger.warning("Conversation writer LLM failed (%s); using smart fallback", exc)

    final_fb = smart_fb + (label_suffix if is_contribution and "không phải" not in smart_fb.lower() else "")
    return final_fb, "fallback_template", attempts
