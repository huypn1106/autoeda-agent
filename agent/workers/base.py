"""Shared worker execution pipeline: engine -> ChartSpec -> LLM -> number_guard -> retry -> fallback."""
from __future__ import annotations

import json
import logging
import uuid
from typing import Any, Callable

from autoeda_harness.llm_client import LLMClient
from autoeda_harness.number_guard import verify_narrative_numbers
from autoeda_harness.tracing import traced

from agent.templates import render_fallback_narrative
from engine.router import AnalysisOutput, EngineRouter

logger = logging.getLogger(__name__)

ChartBuilder = Callable[[AnalysisOutput], dict[str, Any]]


def _build_numbers_block(numbers: dict[str, Any]) -> str:
    lines = []
    for k, v in numbers.items():
        val = v.get("value") if isinstance(v, dict) else v
        lines.append(f"- {k}: {val}")
    return "\n".join(lines)


@traced("worker.run")
async def run_worker(
    *,
    analysis_type: str,
    params: dict[str, Any],
    dataset_ref: dict[str, Any],
    session_id: str,
    filters: list[dict[str, Any]] | None,
    router: EngineRouter,
    chart_builder: ChartBuilder,
    llm_client: LLMClient | None = None,
    use_llm: bool = True,
    user_id: str | None = None,
    force_engine: str | None = None,
    finding_id: str | None = None,
) -> dict[str, Any]:
    out = router.run_analysis(
        dataset_ref,
        analysis_type,
        params,
        filters=filters,
        force_engine=force_engine,
    )
    chart = chart_builder(out)
    fallback_text = render_fallback_narrative(analysis_type, params, out.stats, out.numbers)

    narrative = fallback_text
    narrative_status = "fallback_template"

    if use_llm and llm_client is not None:
        nums_block = _build_numbers_block(out.numbers)
        sys_prompt = (
            "Bạn là chuyên gia phân tích dữ liệu. Viết 1–2 câu diễn giải ngắn gọn bằng tiếng Việt "
            "chỉ dùng ĐÚNG các con số được cung cấp (dùng dấu chấm cho số thập phân, ví dụ 182.4 hoặc 12.5%). "
            "Tuyệt đối KHÔNG bịa thêm số, không tự tính thêm phần trăm hay tỷ lệ mới."
        )
        usr_prompt = (
            f"Loại phân tích: {analysis_type}\n"
            f"Tham số: {json.dumps(params, ensure_ascii=False)}\n"
            f"Bộ lọc: {json.dumps(filters or [], ensure_ascii=False)}\n"
            f"Chiều hướng: {out.direction}\n"
            f"Số liệu duy nhất được phép dùng:\n{nums_block}\n"
            f"Tham chiếu ngắn: {fallback_text}"
        )
        messages = [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": usr_prompt},
        ]
        try:
            draft = await llm_client.achat(
                messages,
                temperature=0.0,
                user_id=user_id,
                metadata={"session_id": session_id, "analysis_type": analysis_type, "stage": "narrative_1"},
            )
            check = verify_narrative_numbers(draft, out.numbers, params=params, filters=filters)
            if check.ok and draft.strip():
                narrative = draft.strip()
                narrative_status = "verified"
            else:
                logger.info("number_guard retry triggered (unmatched=%s)", check.unmatched)
                retry_msgs = messages + [
                    {"role": "assistant", "content": draft},
                    {
                        "role": "user",
                        "content": (
                            f"Các con số sau KHÔNG khớp với dữ liệu: {check.unmatched}. "
                            f"Hãy viết lại 1–2 câu chỉ dùng đúng các số trong danh sách:\n{nums_block}"
                        ),
                    },
                ]
                retry_draft = await llm_client.achat(
                    retry_msgs,
                    temperature=0.0,
                    user_id=user_id,
                    metadata={"session_id": session_id, "analysis_type": analysis_type, "stage": "narrative_retry"},
                )
                retry_check = verify_narrative_numbers(retry_draft, out.numbers, params=params, filters=filters)
                if retry_check.ok and retry_draft.strip():
                    narrative = retry_draft.strip()
                    narrative_status = "verified"
                else:
                    logger.warning("number_guard fell back to template (unmatched=%s)", retry_check.unmatched)
        except Exception as exc:
            logger.warning("Worker LLM failed (%s); using fallback template", exc)

    # Final safety assertion: NEVER emit unverified narrative numbers
    if narrative_status == "verified":
        final_check = verify_narrative_numbers(narrative, out.numbers, params=params, filters=filters)
        if not final_check.ok:
            narrative = fallback_text
            narrative_status = "fallback_template"

    return {
        "finding_id": finding_id or f"f_{uuid.uuid4().hex[:8]}",
        "session_id": session_id,
        "analysis": {"type": analysis_type, "params": params},
        "filters": list(filters or []),
        "numbers": out.numbers,
        "signal_score": out.signal_score,
        "direction": out.direction,
        "chart": chart,
        "narrative": narrative,
        "narrative_status": narrative_status,
        "provenance": out.provenance,
    }
