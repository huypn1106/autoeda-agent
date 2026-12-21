"""Answer writer with report-wide number guard and causal-language check for contribution."""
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
    """Flatten numeric values across every finding in the report for report-wide number guard."""
    merged: dict[str, Any] = {}
    for h in report.get("hydrated_findings") or []:
        f = h["finding"]
        fid = f["finding_id"]
        for k, v in (f.get("numbers") or {}).items():
            merged[f"{fid}.{k}"] = v
    return merged


def has_causal_claim(text: str) -> bool:
    return bool(_CAUSAL_WORDS_RE.search(text))


async def write_grounded_answer(
    *,
    question: str,
    focus_finding: dict[str, Any],
    report: dict[str, Any],
    fallback_text: str,
    extra_numbers: dict[str, Any] | None = None,
    llm_client: LLMClient | None = None,
    use_llm: bool = True,
    user_id: str | None = None,
    session_id: str | None = None,
) -> tuple[str, str, list[dict[str, Any]]]:
    """Write a short Vietnamese explanation grounded in report numbers + derive output.

    Returns (final_text, narrative_status, guard_attempts).
    """
    is_contribution = focus_finding.get("analysis", {}).get("type") == "contribution"
    label_suffix = (
        " [Phân rã đóng góp theo segment, không phải kết luận nhân quả.]" if is_contribution else ""
    )

    if not use_llm or llm_client is None:
        return fallback_text + (label_suffix if is_contribution and "không phải" not in fallback_text.lower() else ""), "verified", []

    report_nums = collect_report_numbers(report)
    focus_nums = focus_finding.get("numbers") or {}
    allowed_block = "\n".join(
        f"- {k}: {v['value'] if isinstance(v, dict) else v}"
        for k, v in {**focus_nums, **(extra_numbers or {})}.items()
    )

    causal_rule = (
        " KHÔNG dùng các từ nhân quả như 'nguyên nhân', 'gây ra', 'bởi vì'." if is_contribution else ""
    )
    sys_prompt = (
        "Bạn là chuyên gia phân tích dữ liệu. Trả lời câu hỏi người dùng trong 1–3 câu tiếng Việt ngắn gọn, "
        "CHỈ dùng ĐÚNG các số có trong danh sách được cung cấp (dấu chấm cho thập phân). "
        "Tuyệt đối KHÔNG tự cộng trừ hay bịa thêm số mới." + causal_rule
    )
    usr_prompt = (
        f"Câu hỏi: {question}\n"
        f"Finding đang chọn: {focus_finding['finding_id']} ({focus_finding['analysis']['type']})\n"
        f"Số liệu được phép dùng:\n{allowed_block}\n"
        f"Tham chiếu: {fallback_text}"
    )

    attempts: list[dict[str, Any]] = []
    try:
        draft = await llm_client.achat(
            [{"role": "system", "content": sys_prompt}, {"role": "user", "content": usr_prompt}],
            temperature=0.0,
            user_id=user_id,
            metadata={"session_id": session_id, "stage": "conv_answer"},
        )
        chk = verify_narrative_numbers(
            draft,
            focus_nums,
            params=focus_finding["analysis"].get("params"),
            filters=focus_finding.get("filters"),
            extra_numbers={**report_nums, **(extra_numbers or {})},
        )
        causal_bad = is_contribution and has_causal_claim(draft)
        attempts.append(
            {
                "stage": "draft_1",
                "draft": draft.strip(),
                "ok": chk.ok and not causal_bad and bool(draft.strip()),
                "matched": chk.matched,
                "unmatched": chk.unmatched + (["causal_word"] if causal_bad else []),
            }
        )
        if chk.ok and not causal_bad and draft.strip():
            text = draft.strip()
            if is_contribution and "không phải" not in text.lower():
                text += label_suffix
            return text, "verified", attempts
    except Exception as exc:
        logger.warning("Conversation writer LLM failed (%s); using template", exc)

    final_fb = fallback_text + (label_suffix if is_contribution and "không phải" not in fallback_text.lower() else "")
    return final_fb, "fallback_template", attempts
