"""Five worker ChartSpec builders and registry."""
from __future__ import annotations

from typing import Any

from engine.router import AnalysisOutput

from .base import ChartBuilder


def distribution_chart(out: AnalysisOutput) -> dict[str, Any]:
    col = out.params["column"]
    hist = out.stats.get("histogram", [])
    return {
        "type": "column",
        "title": f"Phân phối {col}",
        "x": "bucket",
        "y": "count",
        "series": [{"name": "Số lượng", "field": "count"}],
        "data": hist,
        "annotations": [],
    }


def correlation_chart(out: AnalysisOutput) -> dict[str, Any]:
    pairs = out.stats.get("pairs", [])[:12]
    data = [{"pair": f"{p['col_x']} vs {p['col_y']}", "r": p["r"]} for p in pairs]
    return {
        "type": "bar",
        "title": "Top cặp cột tương quan (Pearson r)",
        "x": "pair",
        "y": "r",
        "series": [{"name": "Pearson r", "field": "r"}],
        "data": data,
        "annotations": [],
    }


def segment_compare_chart(out: AnalysisOutput) -> dict[str, Any]:
    dim = out.params["dimension"]
    measure = out.params["measure"]
    segs = out.stats.get("segments", [])[:15]
    data = [
        {"segment": s["segment"], "metric": s["metric_value"], "cohen_d": s["cohen_d"], "n": s["n"]}
        for s in segs
    ]
    return {
        "type": "column",
        "title": f"{measure} theo {dim} ({out.params.get('agg', 'mean')})",
        "x": "segment",
        "y": "metric",
        "series": [{"name": f"{measure} ({out.params.get('agg', 'mean')})", "field": "metric"}],
        "data": data,
        "annotations": [],
    }


def anomaly_chart(out: AnalysisOutput) -> dict[str, Any]:
    measure = out.params["measure"]
    points = out.stats.get("points", [])
    anomalies = out.stats.get("anomalies", [])[:5]
    annotations = [
        {"kind": "spike", "x": a["time_bucket"], "y": a["value"], "label": f"z={a['robust_z']:.1f}"}
        for a in anomalies
    ]
    split_note = f" ({out.stats['best_split']})" if out.stats.get("best_split") else ""
    return {
        "type": "line",
        "title": f"Bất thường chuỗi {measure}{split_note}",
        "x": "time_bucket",
        "y": "value",
        "series": [{"name": measure, "field": "value"}],
        "data": points[-120:],
        "annotations": annotations,
    }


def trend_chart(out: AnalysisOutput) -> dict[str, Any]:
    measure = out.params["measure"]
    points = out.stats.get("points", [])
    cp = out.stats.get("change_point")
    annotations = []
    if cp:
        annotations.append(
            {
                "kind": "change_point",
                "x": cp["time_bucket"],
                "y": None,
                "label": f"Đổi chiều ({cp['pct_change']:+.1f}%)",
            }
        )
    return {
        "type": "area",
        "title": f"Xu hướng {measure}",
        "x": "time_bucket",
        "y": "value",
        "series": [{"name": measure, "field": "value"}],
        "data": points[-120:],
        "annotations": annotations,
    }


def contribution_chart(out: AnalysisOutput) -> dict[str, Any]:
    dim = out.params["dimension"]
    measure = out.params["measure"]
    split_at = out.params.get("split_at", "")
    segs = out.stats.get("segments", [])[:12]
    data = [
        {
            "segment": s["segment"],
            "impact": s["impact"],
            "delta": s["delta"],
            "contribution_pct": s["contribution_pct"],
        }
        for s in segs
    ]
    return {
        "type": "bar",
        "title": f"Phân rã thay đổi {measure} theo {dim} (mốc {split_at}) — không phải nguyên nhân",
        "x": "segment",
        "y": "impact",
        "series": [{"name": "Đóng góp (impact)", "field": "impact"}],
        "data": data,
        "annotations": [],
    }


CHART_BUILDERS: dict[str, ChartBuilder] = {
    "distribution": distribution_chart,
    "correlation": correlation_chart,
    "segment_compare": segment_compare_chart,
    "anomaly": anomaly_chart,
    "trend": trend_chart,
    "contribution": contribution_chart,
}
