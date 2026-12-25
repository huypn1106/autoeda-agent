"""End-to-end conversational turn orchestrator over versioned AutoEDA reports."""
from __future__ import annotations

import asyncio
import copy
import json
import os
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from autoeda_harness.llm_client import LLMClient

from agent.templates import render_fallback_narrative
from agent.workers.base import run_worker
from agent.workers.handlers import CHART_BUILDERS
from engine.router import EngineRouter
from mcp_data import CallerContext, MCPDataClient
from report.service import ReportConflictError, ReportService
from session.cache import ResultCache, make_result_cache_key
from session.manager import SessionManager

from .action_chip import build_action_chip
from .context import build_turn_context
from .handlers import compute_derive, handle_provenance, handle_refuse, handle_report_edit_message
from .router import route_intent
from .validator import validate_intent
from .writer import write_grounded_answer

ENGINE_INTENTS = {"drill", "compare", "new_analysis"}


def _finding_spec_key(
    analysis_type: str,
    params: dict[str, Any],
    filters: list[dict[str, Any]] | None = None,
) -> str:
    norm_filters = sorted(
        (filters or []),
        key=lambda f: (str(f.get("col", "")), str(f.get("op", "")), json.dumps(f.get("value"), sort_keys=True, default=str)),
    )
    return json.dumps(
        {"type": analysis_type, "params": params, "filters": norm_filters},
        sort_keys=True,
        default=str,
    )


def _find_existing_finding(
    report: dict[str, Any],
    analysis_type: str,
    params: dict[str, Any],
    filters: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    target_key = _finding_spec_key(analysis_type, params, filters)
    for h in report.get("hydrated_findings") or []:
        f = h["finding"]
        if _finding_spec_key(f["analysis"]["type"], f["analysis"].get("params") or {}, f.get("filters")) == target_key:
            return f
    return None


def _resolve_clarify_continuation(user_text: str, report: dict[str, Any]) -> dict[str, Any] | None:
    """Resume a prior clarify turn when the user picks one of its options (e.g. 'Dùng f_abc' or 'Dùng region')."""
    turns = report.get("turns") or []
    if not turns or (turns[-1].get("result") or {}).get("kind") != "clarify":
        return None
    m = re.match(r"^\s*(?:dùng|chọn|use)\s+([A-Za-z0-9_.-]+)\s*$", user_text.strip(), flags=re.IGNORECASE)
    if not m:
        return None
    token = m.group(1)
    prev_intent = copy.deepcopy(turns[-1].get("intent") or {})
    prev_name = prev_intent.get("intent")
    slots = prev_intent.setdefault("slots", {})
    prev_intent["needs_clarification"] = False
    prev_intent["clarify_reason"] = None

    finding_ids = {h["finding_id"] for h in (report.get("hydrated_findings") or [])}
    if token in finding_ids:
        slots["target_finding_id"] = token
        return prev_intent

    col_names = {c["name"] for c in ((report.get("profile") or {}).get("columns") or [])}
    if token in col_names:
        if prev_name == "drill":
            slots["split_by"] = token
            return prev_intent
        if prev_name == "compare":
            slots["compare_dimension"] = token
            return prev_intent
        if prev_name == "new_analysis":
            params = dict(slots.get("analysis_params") or {})
            at = slots.get("analysis_type")
            if at == "distribution":
                params["column"] = token
            elif at in ("segment_compare", "contribution"):
                params["dimension"] = token
            slots["analysis_params"] = params
            return prev_intent

    # Fallback: if previous clarify was asking for a missing filter category value
    if prev_name == "drill" and (slots.get("add_filters") or []):
        slots["add_filters"] = [{**slots["add_filters"][0], "value": token}]
        return prev_intent

    return None


class ConversationOrchestrator:
    """Executes one conversational turn: context -> intent -> validate -> handler -> new version."""

    def __init__(
        self,
        *,
        report_service: ReportService,
        session_manager: SessionManager,
        router: EngineRouter,
        data_client: MCPDataClient | None = None,
        cache: ResultCache | None = None,
        llm_client: LLMClient | None = None,
        confirm_row_threshold: int | None = None,
    ) -> None:
        self.reports = report_service
        self.sessions = session_manager
        self.router = router
        self.data_client = data_client or MCPDataClient(router=router)
        self.cache = cache or session_manager.cache
        self.llm_client = llm_client
        self.confirm_row_threshold = (
            confirm_row_threshold
            if confirm_row_threshold is not None
            else int(os.getenv("CONFIRM_ROW_THRESHOLD", "1000000"))
        )

    def _estimate_cost(self, dataset_ref: dict[str, Any], *, user_id: str = "user_alice") -> dict[str, Any]:
        return self.data_client.estimate_rows(
            dataset_ref,
            caller=CallerContext(user_id=user_id, agent_name="conversation_orchestrator"),
        )

    def _resolve_engine_spec(
        self,
        *,
        report: dict[str, Any],
        intent_obj: dict[str, Any],
    ) -> tuple[str, dict[str, Any], list[dict[str, Any]], dict[str, Any] | None]:
        """Resolve (analysis_type, params, filters, parent_finding) before dedup/execution."""
        intent = intent_obj["intent"]
        slots = intent_obj["slots"]
        parent_finding = None
        if slots.get("target_finding_id"):
            parent_finding = self.reports.store.get_finding(report["report_id"], slots["target_finding_id"])

        cols = (report.get("profile") or {}).get("columns") or []
        measures = [c["name"] for c in cols if c["role"] == "measure" and not c.get("is_constant")]
        dims = [
            c["name"]
            for c in cols
            if c["role"] == "dimension"
            and not c.get("is_constant")
            and (c.get("distinct_count", {}).get("value") or 0) <= 50
        ]

        if intent == "drill" and parent_finding is not None:
            atype = parent_finding["analysis"]["type"]
            params = copy.deepcopy(parent_finding["analysis"]["params"])
            filters = copy.deepcopy(parent_finding.get("filters", [])) + list(slots.get("add_filters") or [])
            split_by = slots.get("split_by")
            if split_by:
                if atype == "anomaly":
                    params["split_by"] = split_by
                else:
                    # Do NOT silently drop split_by on trend/distribution/segment_compare
                    measure = params.get("measure") or params.get("column") or (measures[0] if measures else None)
                    if measure:
                        atype = "segment_compare"
                        params = {"measure": measure, "dimension": split_by, "agg": "mean"}
            return atype, params, filters, parent_finding

        if intent == "compare":
            measure = None
            dim = slots.get("compare_dimension")
            if parent_finding is not None:
                p = parent_finding["analysis"]["params"]
                measure = p.get("measure") or p.get("column")
            if not measure:
                measure = measures[0] if measures else None
            if not dim and dims and measure:
                # Prefer a dimension NOT already compared for this measure in the report
                used_dims = {
                    (h["finding"]["analysis"].get("params") or {}).get("dimension")
                    for h in (report.get("hydrated_findings") or [])
                    if h["finding"]["analysis"]["type"] == "segment_compare"
                    and (h["finding"]["analysis"].get("params") or {}).get("measure") == measure
                }
                dim = next((d for d in dims if d not in used_dims), dims[0])
            if not measure or not dim:
                raise ValueError("Missing measure or dimension for compare.")
            params = {"measure": measure, "dimension": dim, "agg": "mean"}
            filters = list(slots.get("left_filters") or [])
            return "segment_compare", params, filters, parent_finding

        if intent == "new_analysis":
            return (
                str(slots["analysis_type"]),
                dict(slots.get("analysis_params") or {}),
                [],
                parent_finding,
            )

        raise ValueError(f"Unsupported engine intent: {intent!r}")

    async def _run_engine_action(
        self,
        *,
        report: dict[str, Any],
        intent_obj: dict[str, Any],
        user_id: str,
        use_llm: bool,
        resolved_spec: tuple[str, dict[str, Any], list[dict[str, Any]], dict[str, Any] | None] | None = None,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> tuple[list[dict[str, Any]], str]:
        dataset_ref = report["dataset_ref"]
        session_id = report["session_id"]
        partitions = (report.get("profile") or {}).get("partitions_scanned", [])

        atype, params, filters, parent_finding = resolved_spec or self._resolve_engine_spec(
            report=report, intent_obj=intent_obj
        )

        # Keep session.drill path for pure anomaly drill when session is in memory
        if (
            intent_obj["intent"] == "drill"
            and parent_finding is not None
            and atype == parent_finding["analysis"]["type"]
        ):
            try:
                f = await self.sessions.drill(
                    session_id,
                    finding_id=parent_finding["finding_id"],
                    add_filters=intent_obj["slots"].get("add_filters") or [],
                    split_by=intent_obj["slots"].get("split_by"),
                    use_llm=use_llm,
                )
                return [f], f["narrative"]
            except KeyError:
                pass

        cache_key = make_result_cache_key(dataset_ref, atype, params, filters, partitions)
        cached = self.cache.get(cache_key)
        if cached is not None:
            f = copy.deepcopy(cached)
            f["finding_id"] = f"f_{uuid.uuid4().hex[:8]}"
            f["session_id"] = session_id
            f["provenance"]["cache_hit"] = True
        else:
            f = await run_worker(
                analysis_type=atype,
                params=params,
                dataset_ref=dataset_ref,
                session_id=session_id,
                filters=filters,
                data_client=self.data_client,
                chart_builder=CHART_BUILDERS[atype],
                llm_client=self.llm_client if use_llm else None,
                use_llm=use_llm,
                user_id=user_id,
                on_event=on_event,
            )
            self.cache.set(cache_key, f)

        answer = f["narrative"]
        if atype == "contribution" and "không phải" not in answer.lower():
            answer += " [Lưu ý: đây là phân rã đóng góp theo segment, không phải kết luận nhân quả.]"
        return [f], answer

    async def ask(
        self,
        report_id: str,
        *,
        user_text: str,
        base_version: int | None = None,
        focus_finding_id: str | None = None,
        user_id: str = "user_alice",
        use_llm: bool = True,
        allow_engine: bool = True,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        turn_id = f"t_{uuid.uuid4().hex[:8]}"
        trace: list[dict[str, Any]] = []

        def _emit(ev: dict[str, Any]) -> None:
            enriched = {"ts_ms": round((time.perf_counter() - t0) * 1000, 1), **ev}
            trace.append(enriched)
            if on_event is not None:
                on_event(enriched)

        latest_num = self.reports.store.latest_version_number(report_id)
        if latest_num is None:
            raise KeyError(f"Report not found: {report_id}")
        if base_version is not None and base_version != latest_num:
            raise ReportConflictError(f"Stale base_version={base_version}; latest is {latest_num}.")
        effective_base = latest_num

        report = self.reports.get_report(report_id, effective_base)
        if report.get("user_id") and report["user_id"] != user_id:
            raise PermissionError(f"User {user_id!r} cannot modify report owned by {report['user_id']!r}.")

        # 1. Context
        ctx = build_turn_context(report, focus_finding_id=focus_finding_id)
        _emit({"step": "conv_context", "status": "done", "focus_finding_id": focus_finding_id, "recent_turns": len(ctx["recent_turns"])})

        # 2. Intent Router (first check if user is picking an option from a prior clarify turn)
        _emit({"step": "conv_intent", "status": "running", "user_text": user_text})
        resumed = _resolve_clarify_continuation(user_text, report)
        if resumed is not None:
            raw_intent, intent_debug = resumed, {"source": "clarify_resume", "attempts": 0}
        else:
            raw_intent, intent_debug = await asyncio.to_thread(
                route_intent,
                user_text,
                ctx,
                llm_client=self.llm_client if use_llm else None,
                use_llm=use_llm,
                user_id=user_id,
                session_id=report["session_id"],
            )
        _emit({"step": "conv_intent", "status": "done", "intent": raw_intent, "debug": intent_debug})

        # 3. Validate slots against profile + report
        intent_obj, clarify_options = validate_intent(
            raw_intent,
            user_text=user_text,
            report=report,
            focus_finding_id=focus_finding_id,
            data_client=self.data_client,
            user_id=user_id,
        )
        chip = build_action_chip(intent_obj)
        _emit({"step": "conv_validate", "status": "done", "intent": intent_obj, "chip": chip, "options": clarify_options})

        intent_name = intent_obj["intent"]
        slots = intent_obj["slots"]
        new_version_num: int | None = None
        updated_report = report
        action: dict[str, Any] = {"kind": intent_name, "chip": chip, "requires_confirmation": False}
        result: dict[str, Any]

        # 4. Dispatch by branch
        if intent_obj.get("needs_clarification"):
            reason = intent_obj.get("clarify_reason") or "Cần thêm thông tin để thực hiện yêu cầu."
            result = {
                "kind": "clarify",
                "finding_ids": [],
                "answer": reason + (f" Gợi ý: {', '.join(clarify_options)}." if clarify_options else ""),
                "narrative_status": "verified",
                "options": clarify_options,
                "labels": ["clarify"],
            }
        elif intent_name == "out_of_scope":
            result = handle_refuse(slots.get("refuse_reason"))
        elif intent_name == "provenance":
            f = self.reports.store.get_finding(report_id, slots["target_finding_id"])
            result = handle_provenance(f, report.get("profile")) if f else handle_refuse("Không tìm thấy finding.")
        elif intent_name == "derive":
            f = self.reports.store.get_finding(report_id, slots["target_finding_id"])
            assert f is not None
            try:
                d = compute_derive(
                    slots.get("derive_op") or "pct_change",
                    slots["left_key"],
                    slots["right_key"],
                    f.get("numbers") or {},
                )
                result = {
                    "kind": "answer",
                    "finding_ids": [f["finding_id"]],
                    "answer": d["text"],
                    "narrative_status": "verified",
                    "derived_numbers": d["derived_numbers"],
                    "labels": ["derive", d["op"]],
                }
            except Exception as exc:
                result = {
                    "kind": "clarify",
                    "finding_ids": [f["finding_id"]],
                    "answer": f"Không tính được phép dẫn xuất: {exc}.",
                    "narrative_status": "verified",
                    "options": list((f.get("numbers") or {}).keys())[:4],
                }
        elif intent_name == "explain_finding":
            f = (
                self.reports.store.get_finding(report_id, slots["target_finding_id"])
                if slots.get("target_finding_id")
                else None
            )
            fb = (
                f.get("narrative")
                or render_fallback_narrative(
                    f["analysis"]["type"], f["analysis"]["params"], {}, f.get("numbers") or {}
                )
                if f is not None
                else (report.get("summary") or {}).get("text", "")
            )
            answer, n_status, attempts = await write_grounded_answer(
                question=user_text,
                focus_finding=f,
                report=report,
                fallback_text=fb,
                llm_client=self.llm_client if use_llm else None,
                use_llm=use_llm,
                user_id=user_id,
                session_id=report["session_id"],
            )
            _emit(
                {
                    "step": "guard",
                    "status": "done",
                    "finding_id": f["finding_id"] if f else None,
                    "attempts": attempts,
                    "final_status": n_status,
                }
            )
            labels = ["report_qa" if f is None or slots.get("scope") == "report" else "explain"]
            if f and f["analysis"]["type"] == "contribution":
                labels.append("non_causal")
            result = {
                "kind": "answer",
                "finding_ids": [f["finding_id"]] if f else [],
                "answer": answer,
                "narrative_status": n_status,
                "labels": labels,
            }
        elif intent_name == "report_edit":
            op = slots.get("edit_op") or "pin"
            fid = slots["target_finding_id"]
            note_payload = {"finding_id": fid, "text": slots.get("note_text") or user_text} if op == "note" else None
            updated_report = self.reports.patch_report(
                report_id,
                base_version=effective_base,
                user_id=user_id,
                pin_finding_id=fid if op == "pin" else None,
                unpin_finding_id=fid if op == "unpin" else None,
                hide_finding_id=fid if op == "hide" else None,
                unhide_finding_id=fid if op == "unhide" else None,
                note=note_payload,
                created_by_turn=turn_id,
            )
            new_version_num = updated_report["version"]
            result = {
                "kind": "edited",
                "finding_ids": [fid],
                "answer": handle_report_edit_message(op, fid, slots.get("note_text")),
                "narrative_status": "verified",
                "labels": ["report_edit", op],
            }
        elif intent_name in ENGINE_INTENTS:
            resolved_spec = self._resolve_engine_spec(report=report, intent_obj=intent_obj)
            spec_type, spec_params, spec_filters, _ = resolved_spec
            existing = _find_existing_finding(report, spec_type, spec_params, spec_filters)
            if existing is not None:
                # Avoid regenerating a duplicate chart/card or bumping version unnecessarily
                labels = ["existing_finding", spec_type]
                if spec_type == "contribution":
                    labels.append("non_causal")
                result = {
                    "kind": "answer",
                    "finding_ids": [existing["finding_id"]],
                    "answer": f"Phân tích này đã có trong report tại {existing['finding_id']} (không tạo chart trùng): {existing['narrative']}",
                    "narrative_status": existing.get("narrative_status", "verified"),
                    "labels": labels,
                }
            elif not allow_engine:
                result = {
                    "kind": "refused",
                    "finding_ids": [],
                    "answer": "Chế độ hiện tại (MCP allow_engine=False) chỉ cho phép trả lời từ report có sẵn, chưa chạy thêm truy vấn engine.",
                    "narrative_status": "verified",
                    "labels": ["engine_disabled"],
                }
            else:
                cost = self._estimate_cost(report["dataset_ref"], user_id=user_id)
                action["cost"] = cost
                if cost["estimated_rows"] > self.confirm_row_threshold:
                    action["requires_confirmation"] = True
                    action["confirmed"] = False
                    self.reports.store.save_pending_action(
                        turn_id,
                        {
                            "report_id": report_id,
                            "base_version": effective_base,
                            "intent_obj": intent_obj,
                            "user_id": user_id,
                            "use_llm": use_llm,
                        },
                    )
                    result = {
                        "kind": "awaiting_confirmation",
                        "finding_ids": [],
                        "answer": (
                            f"Hành động ước tính quét ~{cost['estimated_rows']:,} dòng trên {cost['engine']} "
                            f"(vượt ngưỡng {self.confirm_row_threshold:,}). Bấm Xác nhận để chạy."
                        ),
                        "narrative_status": "verified",
                        "labels": ["awaiting_confirmation"],
                    }
                else:
                    new_findings, answer = await self._run_engine_action(
                        report=report,
                        intent_obj=intent_obj,
                        user_id=user_id,
                        use_llm=use_llm,
                        resolved_spec=resolved_spec,
                        on_event=_emit,
                    )
                    updated_report = self.reports.append_findings(
                        report_id,
                        base_version=effective_base,
                        new_findings=new_findings,
                        origin_turn_id=turn_id,
                        user_id=user_id,
                    )
                    new_version_num = updated_report["version"]
                    labels = [new_findings[0]["analysis"]["type"]]
                    if new_findings[0]["analysis"]["type"] == "contribution":
                        labels.append("non_causal")
                    result = {
                        "kind": "new_findings",
                        "finding_ids": [f["finding_id"] for f in new_findings],
                        "answer": answer,
                        "narrative_status": new_findings[0]["narrative_status"],
                        "labels": labels,
                    }
        else:
            result = handle_refuse()

        turn: dict[str, Any] = {
            "turn_id": turn_id,
            "report_id": report_id,
            "base_version": effective_base,
            "new_version": new_version_num,
            "user_text": user_text,
            "focus": {"finding_id": focus_finding_id} if focus_finding_id else None,
            "intent": intent_obj,
            "action": action,
            "result": result,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        status = "awaiting_confirmation" if result["kind"] == "awaiting_confirmation" else "completed"
        self.reports.store.save_turn(turn, status=status)

        # Return fresh hydrated report so UI has latest turns + version list
        updated_report = self.reports.get_report(report_id, updated_report["version"])
        return {"turn": turn, "report": updated_report, "trace": trace}

    async def confirm_turn(
        self,
        report_id: str,
        turn_id: str,
        *,
        user_id: str = "user_alice",
    ) -> dict[str, Any]:
        pending = self.reports.store.pop_pending_action(turn_id)
        if pending is None:
            raise KeyError(f"No pending action for turn {turn_id}")
        turn = self.reports.store.get_turn(report_id, turn_id)
        if turn is None:
            raise KeyError(f"Turn {turn_id} not found in report {report_id}")

        report = self.reports.get_report(report_id, pending["base_version"])
        new_findings, answer = await self._run_engine_action(
            report=report,
            intent_obj=pending["intent_obj"],
            user_id=user_id,
            use_llm=pending["use_llm"],
        )
        updated_report = self.reports.append_findings(
            report_id,
            base_version=pending["base_version"],
            new_findings=new_findings,
            origin_turn_id=turn_id,
            user_id=user_id,
        )
        turn["new_version"] = updated_report["version"]
        turn["action"]["confirmed"] = True
        turn["action"]["requires_confirmation"] = False
        turn["result"] = {
            "kind": "new_findings",
            "finding_ids": [f["finding_id"] for f in new_findings],
            "answer": answer,
            "narrative_status": new_findings[0]["narrative_status"],
            "labels": [new_findings[0]["analysis"]["type"]],
        }
        self.reports.store.save_turn(turn, status="completed")
        return {"turn": turn, "report": self.reports.get_report(report_id, updated_report["version"])}
