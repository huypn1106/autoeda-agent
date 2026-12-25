"""Deterministic slot validator checking Intent JSON against Profile JSON v1 & report findings."""
from __future__ import annotations

import copy
from typing import Any

from engine.router import EngineRouter
from mcp_data import CallerContext, MCPDataClient

NEEDS_TARGET_INTENTS = {"explain_finding", "provenance", "derive", "drill", "report_edit"}
DEICTIC_HINTS = ("cái này", "finding này", "nó", "số này", "nhóm này", "chỗ này", "this finding", "this one")


def _extract_profile_options(profile: dict[str, Any], *, prefer_role: str = "dimension", limit: int = 4) -> list[str]:
    cols = profile.get("columns") or []
    preferred = [c["name"] for c in cols if c["role"] == prefer_role and not c.get("is_constant")]
    if preferred:
        return preferred[:limit]
    return [c["name"] for c in cols[:limit]]


def _category_exists(
    value: Any,
    col_info: dict[str, Any],
    dataset_ref: dict[str, Any] | None,
    data_client: MCPDataClient | None,
    user_id: str = "user_alice",
) -> bool:
    top_k = col_info.get("top_k") or []
    if top_k:
        known = {str(item["value"]).lower() for item in top_k}
        if str(value).lower() in known:
            return True
    if data_client is not None and dataset_ref is not None:
        try:
            rows = data_client.topk(
                dataset_ref,
                col_info["name"],
                caller=CallerContext(user_id=user_id, agent_name="conversation_validator"),
                k=100,
            )
            return str(value).lower() in {str(r["value"]).lower() for r in rows}
        except Exception:
            return False
    # If no top_k and no data_client provided, allow non-empty string
    return bool(str(value).strip())


def validate_intent(
    raw_intent: dict[str, Any],
    *,
    user_text: str,
    report: dict[str, Any],
    focus_finding_id: str | None = None,
    router: EngineRouter | None = None,
    data_client: MCPDataClient | None = None,
    user_id: str = "user_alice",
) -> tuple[dict[str, Any], list[str]]:
    """Validate & enrich intent slots against report findings and profile.

    Returns (validated_intent, clarify_options).
    Never invents column names or category values.
    """
    intent_obj = copy.deepcopy(raw_intent)
    intent_obj.setdefault("slots", {})
    intent_obj.setdefault("needs_clarification", False)
    slots = intent_obj["slots"]
    intent = intent_obj.get("intent", "out_of_scope")

    profile = report.get("profile") or {}
    col_map = {c["name"]: c for c in profile.get("columns") or []}
    dataset_ref = report.get("dataset_ref")
    hydrated = report.get("hydrated_findings") or []
    finding_ids = [h["finding_id"] for h in hydrated]
    finding_map = {h["finding_id"]: h["finding"] for h in hydrated}
    effective_data_client = data_client or (MCPDataClient(router=router) if router is not None else None)

    # Resolve target_finding_id strictly from focus (or explicit valid id in report)
    target = slots.get("target_finding_id")
    if target not in finding_map:
        target = None
    if target is None and focus_finding_id and focus_finding_id in finding_map:
        target = focus_finding_id
    slots["target_finding_id"] = target

    text_low = user_text.lower()
    is_report_scope = intent == "explain_finding" and slots.get("scope") == "report"
    has_deictic = any(h in text_low for h in DEICTIC_HINTS)
    visible_hydrated = [h for h in hydrated if not h.get("hidden")]

    if intent in NEEDS_TARGET_INTENTS and target is None and not is_report_scope:
        if has_deictic:
            # Explicit ambiguous reference ("cái này", "nó", "finding này") with no focus -> ask user
            intent_obj["needs_clarification"] = True
            intent_obj["clarify_reason"] = "Chưa rõ bạn đang hỏi về finding nào. Chọn một biểu đồ bên dưới hoặc nói rõ hơn."
            opts = [
                f"{h['finding_id']}: {h['finding']['analysis']['type']}"
                for h in visible_hydrated[:4]
            ]
            return intent_obj, opts
        if intent == "explain_finding":
            # General explanation with no focus -> answer across the whole report
            slots["scope"] = "report"
            is_report_scope = True
        elif intent in ("drill", "provenance", "derive") and visible_hydrated:
            # Non-deictic action without focus -> default cleanly to top visible finding
            slots["target_finding_id"] = visible_hydrated[0]["finding_id"]
            target = slots["target_finding_id"]
        elif len(finding_ids) == 1:
            slots["target_finding_id"] = finding_ids[0]
            target = finding_ids[0]
        else:
            intent_obj["needs_clarification"] = True
            intent_obj["clarify_reason"] = "Hãy chọn biểu đồ bạn muốn chỉnh sửa bên dưới."
            opts = [
                f"{h['finding_id']}: {h['finding']['analysis']['type']}"
                for h in visible_hydrated[:4]
            ]
            return intent_obj, opts

    if intent_obj.get("needs_clarification"):
        opts = _extract_profile_options(profile, prefer_role="dimension", limit=4)
        return intent_obj, opts

    # Validate filters against profile columns + values
    for list_key in ("add_filters", "left_filters", "right_filters"):
        raw_filters = slots.get(list_key) or []
        clean_filters: list[dict[str, Any]] = []
        for f in raw_filters:
            col = f.get("col")
            if not col or col not in col_map:
                intent_obj["needs_clarification"] = True
                intent_obj["clarify_reason"] = f"Cột '{col}' không tồn tại trong dataset."
                return intent_obj, _extract_profile_options(profile, prefer_role="dimension", limit=4)
            col_info = col_map[col]
            val = f.get("value")
            if col_info["role"] == "dimension" and f.get("op", "=") in ("=", "!="):
                if not _category_exists(val, col_info, dataset_ref, effective_data_client, user_id=user_id):
                    top_vals = [str(tk["value"]) for tk in (col_info.get("top_k") or [])[:4]]
                    intent_obj["needs_clarification"] = True
                    intent_obj["clarify_reason"] = f"Giá trị '{val}' không tìm thấy trong cột '{col}'."
                    return intent_obj, top_vals or [col]
            clean_filters.append({"col": col, "op": f.get("op", "="), "value": val})
        if list_key in slots or clean_filters:
            slots[list_key] = clean_filters

    # Validate split_by / compare_dimension
    for dim_key in ("split_by", "compare_dimension"):
        dim = slots.get(dim_key)
        if dim:
            if dim not in col_map:
                intent_obj["needs_clarification"] = True
                intent_obj["clarify_reason"] = f"Cột '{dim}' không tồn tại trong profile."
                return intent_obj, _extract_profile_options(profile, prefer_role="dimension", limit=4)
            distinct = col_map[dim].get("distinct_count", {}).get("value") or 0
            if distinct > 50:
                intent_obj["needs_clarification"] = True
                intent_obj["clarify_reason"] = f"Cột '{dim}' có quá nhiều giá trị distinct ({int(distinct)} > 50)."
                return intent_obj, _extract_profile_options(profile, prefer_role="dimension", limit=4)

    # Validate drill has at least a filter or split_by
    if intent == "drill":
        if not (slots.get("add_filters") or []) and not slots.get("split_by"):
            intent_obj["needs_clarification"] = True
            intent_obj["clarify_reason"] = "Bạn muốn lọc theo giá trị nào hay tách theo cột nào?"
            return intent_obj, _extract_profile_options(profile, prefer_role="dimension", limit=4)

    # Validate new_analysis params strictly against profile
    if intent == "new_analysis":
        at = slots.get("analysis_type")
        params = dict(slots.get("analysis_params") or {})
        valid_types = {"distribution", "correlation", "segment_compare", "anomaly", "trend", "contribution"}
        if at not in valid_types:
            intent_obj["needs_clarification"] = True
            intent_obj["clarify_reason"] = "Chưa rõ loại phân tích bạn muốn chạy."
            return intent_obj, sorted(valid_types)[:4]

        if at == "distribution":
            col = params.get("column")
            if col not in col_map or col_map[col]["role"] != "measure":
                intent_obj["needs_clarification"] = True
                intent_obj["clarify_reason"] = f"Cột '{col}' không phải measure hợp lệ cho distribution."
                return intent_obj, _extract_profile_options(profile, prefer_role="measure", limit=4)

        elif at == "correlation":
            cols = params.get("columns") or []
            bad = [c for c in cols if c not in col_map or col_map[c]["role"] != "measure"]
            if len(cols) < 2 or bad:
                intent_obj["needs_clarification"] = True
                intent_obj["clarify_reason"] = "Correlation cần ít nhất 2 cột số (measure) hợp lệ."
                return intent_obj, _extract_profile_options(profile, prefer_role="measure", limit=4)

        elif at == "segment_compare":
            m, d = params.get("measure"), params.get("dimension")
            if m not in col_map or col_map[m]["role"] != "measure":
                intent_obj["needs_clarification"] = True
                intent_obj["clarify_reason"] = f"Measure '{m}' không hợp lệ."
                return intent_obj, _extract_profile_options(profile, prefer_role="measure", limit=4)
            if d not in col_map or col_map[d]["role"] not in ("dimension", "id"):
                intent_obj["needs_clarification"] = True
                intent_obj["clarify_reason"] = f"Dimension '{d}' không hợp lệ."
                return intent_obj, _extract_profile_options(profile, prefer_role="dimension", limit=4)
            params.setdefault("agg", "mean")

        elif at in ("anomaly", "trend"):
            tc, m = params.get("time_col"), params.get("measure")
            if tc not in col_map or col_map[tc]["role"] != "time":
                intent_obj["needs_clarification"] = True
                intent_obj["clarify_reason"] = "Dataset không có cột thời gian hợp lệ cho phân tích này."
                return intent_obj, _extract_profile_options(profile, prefer_role="time", limit=4)
            if m not in col_map or col_map[m]["role"] != "measure":
                intent_obj["needs_clarification"] = True
                intent_obj["clarify_reason"] = f"Measure '{m}' không hợp lệ."
                return intent_obj, _extract_profile_options(profile, prefer_role="measure", limit=4)
            params.setdefault("grain", "day")

        elif at == "contribution":
            tc, m, d = params.get("time_col"), params.get("measure"), params.get("dimension")
            if tc not in col_map or col_map[tc]["role"] != "time":
                intent_obj["needs_clarification"] = True
                intent_obj["clarify_reason"] = "Contribution cần một cột thời gian (time)."
                return intent_obj, _extract_profile_options(profile, prefer_role="time", limit=4)
            if m not in col_map or col_map[m]["role"] != "measure":
                intent_obj["needs_clarification"] = True
                intent_obj["clarify_reason"] = f"Measure '{m}' không hợp lệ."
                return intent_obj, _extract_profile_options(profile, prefer_role="measure", limit=4)
            if d not in col_map or col_map[d]["role"] not in ("dimension", "id"):
                intent_obj["needs_clarification"] = True
                intent_obj["clarify_reason"] = f"Dimension '{d}' không hợp lệ."
                return intent_obj, _extract_profile_options(profile, prefer_role="dimension", limit=4)
            if not params.get("split_at"):
                params["split_at"] = "2026-11-15"
            params.setdefault("agg", "mean")

        slots["analysis_params"] = params

    # Validate derive keys belong to target finding (or fallback to valid pair in target finding)
    if intent == "derive" and target and target in finding_map:
        f_nums = finding_map[target].get("numbers") or {}
        lk, rk = slots.get("left_key"), slots.get("right_key")
        if not lk or lk not in f_nums or not rk or rk not in f_nums:
            # Map common natural pairs if present on finding
            if "before_mean" in f_nums and "after_mean" in f_nums:
                slots["left_key"], slots["right_key"] = "before_mean", "after_mean"
            elif "top_mean" in f_nums and "rest_mean" in f_nums:
                slots["left_key"], slots["right_key"] = "rest_mean", "top_mean"
            elif "total_before" in f_nums and "total_after" in f_nums:
                slots["left_key"], slots["right_key"] = "total_before", "total_after"
            else:
                intent_obj["needs_clarification"] = True
                intent_obj["clarify_reason"] = "Chưa rõ 2 số nào cần tính dẫn xuất trong finding này."
                return intent_obj, list(f_nums.keys())[:4]

    return intent_obj, []
