"""Shared worker execution pipeline: engine -> ChartSpec -> LLM -> number_guard -> retry -> fallback."""
from __future__ import annotations

import json
import logging
import uuid
from typing import Any, Callable

from autoeda_harness.llm_client import LLMClient
from autoeda_harness.number_guard import verify_narrative_numbers
from autoeda_harness.tracing import traced

from agent.budget import BudgetTracker
from agent.templates import render_fallback_narrative
from engine.router import AnalysisOutput, EngineRouter
from engine.stats.profile_check import verify_against_profile
from mcp_data import CallerContext, MCPDataClient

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
    router: EngineRouter | None = None,
    data_client: MCPDataClient | None = None,
    chart_builder: ChartBuilder,
    llm_client: LLMClient | None = None,
    use_llm: bool = True,
    user_id: str | None = None,
    force_engine: str | None = None,
    finding_id: str | None = None,
    budget_tracker: BudgetTracker | None = None,
    profile: dict[str, Any] | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    def _emit(event: dict[str, Any]) -> None:
        if on_event is not None:
            on_event(event)

    fid = finding_id or f"f_{uuid.uuid4().hex[:8]}"
    _emit(
        {
            "step": "engine",
            "status": "running",
            "finding_id": fid,
            "analysis_type": analysis_type,
            "params": params,
            "filters": list(filters or []),
        }
    )

    if data_client is None:
        if router is None:
            raise ValueError("run_worker requires either data_client or router.")
        data_client = MCPDataClient(router=router)
    caller = CallerContext(user_id=user_id or "user_alice", agent_name="eda_worker")

    if budget_tracker is not None:
        budget_tracker.consume_tool_call("data.run_analysis")

    out = data_client.run_analysis(
        dataset_ref,
        analysis_type,
        params,
        caller=caller,
        filters=filters,
        force_engine=force_engine,
    )
    if budget_tracker is not None:
        budget_tracker.record_rows_scanned(
            int(out.provenance.get("rows_scanned", 0)),
            tool_name="data.run_analysis",
        )
    chart = chart_builder(out)
    fallback_text = render_fallback_narrative(analysis_type, params, out.stats, out.numbers)
    profile_warnings = verify_against_profile(
        analysis_type, params, out.numbers, profile, sample_ratio=out.sample_ratio
    )
    all_warnings = list(out.explain_warnings) + profile_warnings

    _emit(
        {
            "step": "engine",
            "status": "done",
            "finding_id": fid,
            "analysis_type": analysis_type,
            "params": params,
            "engine": out.provenance["engine"],
            "rows_scanned": out.provenance["rows_scanned"],
            "elapsed_ms": out.provenance.get("elapsed_ms"),
            "sql_hash": out.provenance["sql_hash"],
            "signal_score": out.signal_score,
            "direction": out.direction,
            "numbers_count": len(out.numbers),
            "explain_warnings": all_warnings,
            "sql": out.sql,
            "sample_ratio": out.sample_ratio,
            "sample_method": out.provenance.get("sample_method"),
            "numbers_preview": {
                k: (v.get("value") if isinstance(v, dict) else v) for k, v in out.numbers.items()
            },
        }
    )

    narrative = fallback_text
    narrative_status = "fallback_template"
    guard_attempts: list[dict[str, Any]] = []
    guard_error: str | None = None
    guard_mode = "template"
    guard_prompt: dict[str, str] | None = None
    model_used: str | None = None
    skip_llm_empty = bool(out.stats.get("is_empty") or out.stats.get("all_null"))

    if use_llm and llm_client is not None and not skip_llm_empty:
        guard_mode = "llm"
        _emit(
            {
                "step": "guard",
                "status": "running",
                "finding_id": fid,
                "analysis_type": analysis_type,
            }
        )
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
        guard_prompt = {"system": sys_prompt, "user": usr_prompt}
        try:
            if budget_tracker is not None:
                budget_tracker.consume_llm_call("narrative_1")
            resp_1 = await llm_client.achat_with_meta(
                messages,
                role="writer",
                temperature=0.0,
                user_id=user_id,
                metadata={"session_id": session_id, "analysis_type": analysis_type, "stage": "narrative_1"},
            )
            draft = resp_1.content
            model_used = resp_1.model
            if budget_tracker is not None:
                budget_tracker.consume_tokens(resp_1.tokens_in + resp_1.tokens_out, stage="narrative_1")
            check = verify_narrative_numbers(draft, out.numbers, params=params, filters=filters)
            guard_attempts.append(
                {
                    "stage": "draft_1",
                    "draft": draft.strip(),
                    "ok": check.ok and bool(draft.strip()),
                    "matched": check.matched,
                    "unmatched": check.unmatched,
                }
            )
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
                if budget_tracker is not None:
                    budget_tracker.consume_llm_call("narrative_retry")
                resp_2 = await llm_client.achat_with_meta(
                    retry_msgs,
                    role="writer",
                    temperature=0.0,
                    user_id=user_id,
                    metadata={"session_id": session_id, "analysis_type": analysis_type, "stage": "narrative_retry"},
                )
                retry_draft = resp_2.content
                model_used = resp_2.model
                if budget_tracker is not None:
                    budget_tracker.consume_tokens(resp_2.tokens_in + resp_2.tokens_out, stage="narrative_retry")
                retry_check = verify_narrative_numbers(retry_draft, out.numbers, params=params, filters=filters)
                guard_attempts.append(
                    {
                        "stage": "retry_1",
                        "draft": retry_draft.strip(),
                        "ok": retry_check.ok and bool(retry_draft.strip()),
                        "matched": retry_check.matched,
                        "unmatched": retry_check.unmatched,
                    }
                )
                if retry_check.ok and retry_draft.strip():
                    narrative = retry_draft.strip()
                    narrative_status = "verified"
                else:
                    logger.warning("number_guard fell back to template (unmatched=%s)", retry_check.unmatched)
        except Exception as exc:
            guard_error = str(exc)
            logger.warning("Worker LLM failed (%s); using fallback template", exc)

    # Final safety assertion: NEVER emit unverified narrative numbers
    if narrative_status == "verified":
        final_check = verify_narrative_numbers(narrative, out.numbers, params=params, filters=filters)
        if not final_check.ok:
            narrative = fallback_text
            narrative_status = "fallback_template"

    _emit(
        {
            "step": "guard",
            "status": "done",
            "finding_id": fid,
            "analysis_type": analysis_type,
            "params": params,
            "mode": guard_mode,
            "model": model_used,
            "attempts": guard_attempts,
            "final_status": narrative_status,
            "final_narrative": narrative,
            "error": guard_error,
            "prompt": guard_prompt,
        }
    )

    provenance = dict(out.provenance)
    if model_used:
        provenance["model"] = model_used

    return {
        "finding_id": fid,
        "session_id": session_id,
        "analysis": {"type": analysis_type, "params": params},
        "filters": list(filters or []),
        "numbers": out.numbers,
        "signal_score": out.signal_score,
        "direction": out.direction,
        "chart": chart,
        "narrative": narrative,
        "narrative_status": narrative_status,
        "provenance": provenance,
    }
