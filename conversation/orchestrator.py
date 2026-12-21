"""End-to-end conversational turn orchestrator over versioned AutoEDA reports."""
from __future__ import annotations

import asyncio
import copy
import os
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from autoeda_harness.llm_client import LLMClient

from agent.templates import render_fallback_narrative
from agent.workers.base import run_worker
from agent.workers.handlers import CHART_BUILDERS
from engine.router import EngineRouter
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


class ConversationOrchestrator:
    """Executes one conversational turn: context -> intent -> validate -> handler -> new version."""

    def __init__(
        self,
        *,
        report_service: ReportService,
        session_manager: SessionManager,
        router: EngineRouter,
        cache: ResultCache | None = None,
        llm_client: LLMClient | None = None,
        confirm_row_threshold: int | None = None,
    ) -> None:
        self.reports = report_service
        self.sessions = session_manager
        self.router = router
        self.cache = cache or session_manager.cache
        self.llm_client = llm_client
        self.confirm_row_threshold = (
            confirm_row_threshold
            if confirm_row_threshold is not None
            else int(os.getenv("CONFIRM_ROW_THRESHOLD", "1000000"))
        )

    def _estimate_cost(self, dataset_ref: dict[str, Any]) -> dict[str, Any]:
        backend = self.router.select_backend(dataset_ref)
        try:
            est_rows = backend.estimate_rows(dataset_ref)
        except Exception:
            est_rows = 0
        return {"engine": backend.name, "estimated_rows": int(est_rows)}

    async def _run_engine_action(
        self,
        *,
        report: dict[str, Any],
        intent_obj: dict[str, Any],
        user_id: str,
        use_llm: bool,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> tuple[list[dict[str, Any]], str]:
        intent = intent_obj["intent"]
        slots = intent_obj["slots"]
        dataset_ref = report["dataset_ref"]
        session_id = report["session_id"]
        partitions = (report.get("profile") or {}).get("partitions_scanned", [])

        parent_finding = None
        if slots.get("target_finding_id"):
            parent_finding = self.reports.store.get_finding(report["report_id"], slots["target_finding_id"])

        # Build worker spec strictly through existing session.drill / run_worker
        if intent == "drill" and parent_finding is not None:
            try:
                f = await self.sessions.drill(
                    session_id,
                    finding_id=parent_finding["finding_id"],
                    add_filters=slots.get("add_filters") or [],
                    split_by=slots.get("split_by"),
                    use_llm=use_llm,
                )
                return [f], f["narrative"]
            except KeyError:
                atype = parent_finding["analysis"]["type"]
                params = copy.deepcopy(parent_finding["analysis"]["params"])
                filters = copy.deepcopy(parent_finding.get("filters", [])) + list(slots.get("add_filters") or [])
                if slots.get("split_by") and atype == "anomaly":
                    params["split_by"] = slots["split_by"]
                f = await run_worker(
                    analysis_type=atype,
                    params=params,
                    dataset_ref=dataset_ref,
                    session_id=session_id,
                    filters=filters,
                    router=self.router,
                    chart_builder=CHART_BUILDERS[atype],
                    llm_client=self.llm_client if use_llm else None,
                    use_llm=use_llm,
                    user_id=user_id,
                    on_event=on_event,
                )
                return [f], f["narrative"]

        if intent == "compare":
            measure = None
            dim = slots.get("compare_dimension")
            if parent_finding is not None:
                p = parent_finding["analysis"]["params"]
                measure = p.get("measure") or p.get("column")
            if not measure:
                cols = (report.get("profile") or {}).get("columns") or []
                measures = [c["name"] for c in cols if c["role"] == "measure"]
                measure = measures[0] if measures else None
            if not dim:
                cols = (report.get("profile") or {}).get("columns") or []
                dims = [c["name"] for c in cols if c["role"] == "dimension" and not c.get("is_constant")]
                dim = dims[0] if dims else None
            if not measure or not dim:
                raise ValueError("Missing measure or dimension for compare.")
            params = {"measure": measure, "dimension": dim, "agg": "mean"}
            atype = "segment_compare"
            filters = list(slots.get("left_filters") or [])
        elif intent == "new_analysis":
            atype = str(slots["analysis_type"])
            params = dict(slots.get("analysis_params") or {})
            filters = []
        else:
            raise ValueError(f"Unsupported engine intent: {intent!r}")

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
                router=self.router,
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

        # 2. Intent Router
        _emit({"step": "conv_intent", "status": "running", "user_text": user_text})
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
            router=self.router,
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
            f = self.reports.store.get_finding(report_id, slots["target_finding_id"])
            assert f is not None
            fb = f.get("narrative") or render_fallback_narrative(
                f["analysis"]["type"], f["analysis"]["params"], {}, f.get("numbers") or {}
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
            _emit({"step": "guard", "status": "done", "finding_id": f["finding_id"], "attempts": attempts, "final_status": n_status})
            labels = ["explain"]
            if f["analysis"]["type"] == "contribution":
                labels.append("non_causal")
            result = {
                "kind": "answer",
                "finding_ids": [f["finding_id"]],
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
            if not allow_engine:
                result = {
                    "kind": "refused",
                    "finding_ids": [],
                    "answer": "Chế độ hiện tại (MCP allow_engine=False) chỉ cho phép trả lời từ report có sẵn, chưa chạy thêm truy vấn engine.",
                    "narrative_status": "verified",
                    "labels": ["engine_disabled"],
                }
            else:
                cost = self._estimate_cost(report["dataset_ref"])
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
