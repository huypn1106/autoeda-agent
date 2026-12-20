"""Synthesizer: deduplicate findings, rank by signal_score, and summarize."""
from __future__ import annotations

import json
from typing import Any


def _dedup_key(finding: dict[str, Any]) -> str:
    analysis = finding.get("analysis", {})
    return json.dumps(
        {
            "type": analysis.get("type"),
            "params": analysis.get("params"),
            "filters": finding.get("filters", []),
        },
        sort_keys=True,
    )


def synthesize_findings(findings: list[dict[str, Any]], *, top_k: int = 10) -> dict[str, Any]:
    deduped: dict[str, dict[str, Any]] = {}
    for f in findings:
        key = _dedup_key(f)
        if key not in deduped or f["signal_score"] > deduped[key]["signal_score"]:
            deduped[key] = f

    ranked = sorted(deduped.values(), key=lambda x: x["signal_score"], reverse=True)[:top_k]
    verified_count = sum(1 for f in ranked if f["narrative_status"] == "verified")
    fallback_count = sum(1 for f in ranked if f["narrative_status"] == "fallback_template")

    summary_lines = [
        f"Tìm thấy {len(ranked)} phát hiện (verified: {verified_count}, fallback_template: {fallback_count})."
    ]
    if ranked:
        top = ranked[0]
        summary_lines.append(f"Tín hiệu mạnh nhất ({top['analysis']['type']}): {top['narrative']}")

    return {
        "findings": ranked,
        "summary": " ".join(summary_lines),
        "stats": {
            "total": len(ranked),
            "verified": verified_count,
            "fallback_template": fallback_count,
        },
    }
