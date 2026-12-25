"""Planner: prompt + guided decoding (enum JSON Schema) + strict code-level validator."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from autoeda_harness.llm_client import LLMClient
from autoeda_harness.structured import call_structured
from autoeda_harness.tracing import traced

logger = logging.getLogger(__name__)
CONTRACTS_DIR = Path(__file__).resolve().parent.parent / "contracts"

# Strict flat schema compatible with Ollama / vLLM / llama.cpp guided decoding
GUIDED_PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["analyses"],
    "properties": {
        "analyses": {
            "type": "array",
            "minItems": 1,
            "maxItems": 10,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["type", "params", "reason"],
                "properties": {
                    "type": {
                        "type": "string",
                        "enum": [
                            "distribution",
                            "correlation",
                            "segment_compare",
                            "anomaly",
                            "trend",
                        ],
                    },
                    "params": {
                        "type": "object",
                        "properties": {
                            "column": {"type": "string"},
                            "columns": {"type": "array", "items": {"type": "string"}},
                            "measure": {"type": "string"},
                            "dimension": {"type": "string"},
                            "agg": {"type": "string", "enum": ["mean", "sum", "count"]},
                            "time_col": {"type": "string"},
                            "grain": {"type": "string", "enum": ["hour", "day", "week"]},
                            "split_by": {"type": ["string", "null"]},
                        },
                    },
                    "reason": {"type": "string"},
                },
            },
        }
    },
}


@dataclass
class PlanValidationReport:
    accepted: list[dict[str, Any]]
    rejected: list[dict[str, Any]] = field(default_factory=list)
    total_proposed: int = 0
    source: str = "heuristic"
    error: str | None = None
    debug: dict[str, Any] = field(default_factory=dict)

    @property
    def valid_rate(self) -> float:
        return (len(self.accepted) / self.total_proposed) if self.total_proposed > 0 else 0.0


def _summarize_profile_for_prompt(profile: dict[str, Any], max_cols: int = 35) -> str:
    cols = profile.get("columns", [])
    # Prioritize non-constant measures, time cols, and low-cardinality dimensions for wide tables
    ranked = sorted(
        cols,
        key=lambda c: (
            0 if c["role"] == "time" else (1 if c["role"] == "dimension" and not c.get("is_constant") else (2 if c["role"] == "measure" else 3)),
            c.get("null_rate", 0.0),
        ),
    )[:max_cols]
    lines = [
        f"Rows: {profile.get('row_count')} | Total cols: {len(cols)} | Partitions: {len(profile.get('partitions_scanned', []))}"
    ]
    for c in ranked:
        d = c.get("distinct_count", {}).get("value")
        lines.append(
            f"- {c['name']} (dtype={c['dtype']}, role={c['role']}, null={c['null_rate']:.2f}, distinct={d}, const={c.get('is_constant', False)})"
        )
    if len(cols) > max_cols:
        lines.append(f"... ({len(cols) - max_cols} more columns omitted)")
    return "\n".join(lines)


def validate_plan(
    raw_plan: dict[str, Any],
    profile: dict[str, Any],
    *,
    max_dim_cardinality: int = 50,
) -> PlanValidationReport:
    """Second-line deterministic validator. Drops invalid items and logs; NEVER auto-fixes."""
    col_map = {c["name"]: c for c in profile.get("columns", [])}
    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    proposed = raw_plan.get("analyses", [])
    for item in proposed:
        atype = item.get("type")
        params = item.get("params") or {}
        err: str | None = None
        clean_params: dict[str, Any] = {}

        if atype == "distribution":
            col = params.get("column")
            if not col or col not in col_map:
                err = f"Unknown column: {col!r}"
            elif col_map[col]["role"] != "measure":
                err = f"Column {col!r} must have role=measure, got {col_map[col]['role']}"
            else:
                clean_params = {"column": col}

        elif atype == "correlation":
            cols = params.get("columns") or []
            if not isinstance(cols, list) or len(cols) < 2:
                err = "correlation requires at least 2 columns"
            else:
                bad = [c for c in cols if c not in col_map or col_map[c]["role"] != "measure"]
                if bad:
                    err = f"Invalid measure columns for correlation: {bad}"
                else:
                    clean_params = {"columns": list(dict.fromkeys(cols))[:12]}

        elif atype == "segment_compare":
            m = params.get("measure")
            d = params.get("dimension")
            agg = params.get("agg", "mean")
            if not m or m not in col_map or col_map[m]["role"] != "measure":
                err = f"Invalid measure: {m!r}"
            elif not d or d not in col_map or col_map[d]["role"] not in ("dimension", "id"):
                err = f"Invalid dimension: {d!r}"
            elif (col_map[d].get("distinct_count", {}).get("value") or 0) > max_dim_cardinality:
                err = f"Dimension {d!r} cardinality exceeds {max_dim_cardinality}"
            elif agg not in ("mean", "sum", "count"):
                err = f"Invalid agg: {agg!r}"
            else:
                clean_params = {"measure": m, "dimension": d, "agg": agg}

        elif atype in ("anomaly", "trend"):
            tc = params.get("time_col")
            m = params.get("measure")
            grain = params.get("grain", "day")
            if not tc or tc not in col_map or col_map[tc]["role"] != "time":
                err = f"Invalid time_col: {tc!r}"
            elif not m or m not in col_map or col_map[m]["role"] != "measure":
                err = f"Invalid measure: {m!r}"
            elif grain not in ("hour", "day", "week"):
                err = f"Invalid grain: {grain!r}"
            else:
                clean_params = {"time_col": tc, "measure": m, "grain": grain}
                if atype == "anomaly" and params.get("split_by"):
                    sb = params["split_by"]
                    if sb not in col_map or (col_map[sb].get("distinct_count", {}).get("value") or 0) > max_dim_cardinality:
                        err = f"Invalid split_by: {sb!r}"
                    else:
                        clean_params["split_by"] = sb
        else:
            err = f"Unsupported analysis type: {atype!r}"

        if err:
            logger.warning("Planner rejected item %s: %s", item, err)
            rejected.append({"item": item, "error": err})
            continue

        dedup_key = f"{atype}:{json.dumps(clean_params, sort_keys=True)}"
        if dedup_key in seen_keys:
            rejected.append({"item": item, "error": "duplicate"})
            continue
        seen_keys.add(dedup_key)
        accepted.append({"type": atype, "params": clean_params, "reason": item.get("reason", "")})

    return PlanValidationReport(accepted=accepted, rejected=rejected, total_proposed=len(proposed))


def heuristic_fallback_plan(profile: dict[str, Any]) -> dict[str, Any]:
    """Deterministic fallback plan if LLM endpoint is unreachable."""
    cols = profile.get("columns", [])
    times = [c["name"] for c in cols if c["role"] == "time"]
    measures = [c["name"] for c in cols if c["role"] == "measure" and not c.get("is_constant")]
    dims = [
        c["name"]
        for c in cols
        if c["role"] == "dimension"
        and not c.get("is_constant")
        and (c.get("distinct_count", {}).get("value") or 0) <= 30
    ]
    analyses: list[dict[str, Any]] = []
    if measures:
        analyses.append({"type": "distribution", "params": {"column": measures[0]}, "reason": "Check primary measure distribution"})
    if len(measures) >= 2:
        analyses.append({"type": "correlation", "params": {"columns": measures[:8]}, "reason": "Scan numeric pair correlations"})
    for m in measures[:1]:
        for d in dims[:3]:
            analyses.append({"type": "segment_compare", "params": {"measure": m, "dimension": d, "agg": "mean"}, "reason": f"Compare {m} across {d}"})
    if times and measures:
        tc = times[0]
        grain = "hour" if "ts" in tc.lower() else "day"
        target_measures = measures[:2] if len(measures) <= 3 else measures[:1]
        for tm in target_measures:
            analyses.append({"type": "anomaly", "params": {"time_col": tc, "measure": tm, "grain": grain}, "reason": f"Detect spikes/drops in {tm}"})
            analyses.append({"type": "trend", "params": {"time_col": tc, "measure": tm, "grain": grain}, "reason": f"Detect trend shift in {tm}"})
    return {"analyses": analyses}


@traced("planner.plan")
def build_plan(
    profile: dict[str, Any],
    goal: str = "Find the most meaningful anomalies, trends, correlations, and segment differences.",
    *,
    llm_client: LLMClient | None = None,
    use_llm: bool = True,
    user_id: str | None = None,
    session_id: str | None = None,
    context_hints: str | None = None,
) -> PlanValidationReport:
    if not use_llm or llm_client is None:
        rep = validate_plan(heuristic_fallback_plan(profile), profile)
        rep.source = "heuristic"
        rep.debug = {"profile_summary": _summarize_profile_for_prompt(profile), "attempts": 0}
        return rep

    summary = _summarize_profile_for_prompt(profile)
    system_prompt = (
        "You are an AutoEDA Planner. Choose 4 to 7 high-value analyses STRICTLY from the allowed enum: "
        "distribution, correlation, segment_compare, anomaly, trend.\n"
        "Exact params shape for EACH type (follow strictly):\n"
        "- distribution: {\"column\": \"<measure_col>\"}\n"
        "- correlation: {\"columns\": [\"<measure_1>\", \"<measure_2>\", ...]}  (list of >=2 numeric measure cols; NEVER measure/dimension)\n"
        "- segment_compare: {\"measure\": \"<measure_col>\", \"dimension\": \"<dim_col>\", \"agg\": \"mean\"}\n"
        "- anomaly: {\"time_col\": \"<time_col>\", \"measure\": \"<measure_col>\", \"grain\": \"day\"|\"hour\"}\n"
        "- trend: {\"time_col\": \"<time_col>\", \"measure\": \"<measure_col>\", \"grain\": \"day\"|\"hour\"}\n"
        "Rules:\n"
        "- Use ONLY exact column names from the profile below.\n"
        "- Do NOT emit anomaly or trend if NO column in the profile has role=time.\n"
        "- Pick the primary numeric measure (e.g. amount, events, duration_sec, metric_001).\n"
        "- Return JSON matching the schema only."
    )
    hints_block = f"\n\nSemantic context & memory:\n{context_hints}" if context_hints else ""
    user_prompt = f"Goal: {goal}\n\nProfile:\n{summary}{hints_block}"
    try:
        raw_plan, attempts = call_structured(
            llm_client,
            messages=[{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
            json_schema=GUIDED_PLAN_SCHEMA,
            schema_name="autoeda_plan",
            role="planner",
            user_id=user_id,
            session_id=session_id,
        )
        rep = validate_plan(raw_plan, profile)
        rep.source = "llm"
        rep.debug = {
            "system_prompt": system_prompt,
            "user_prompt": user_prompt,
            "raw_output": raw_plan,
            "attempts": attempts,
        }
        return rep
    except Exception as exc:
        logger.warning("Planner LLM call failed (%s); falling back to heuristic plan", exc)
        rep = validate_plan(heuristic_fallback_plan(profile), profile)
        rep.source = "llm_fallback"
        rep.error = str(exc)
        rep.debug = {
            "system_prompt": system_prompt,
            "user_prompt": user_prompt,
            "raw_output": None,
            "attempts": 0,
        }
        return rep
