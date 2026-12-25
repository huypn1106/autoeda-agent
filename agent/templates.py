"""Deterministic Vietnamese fallback narrative templates (100% grounded in finding.numbers)."""
from __future__ import annotations

from typing import Any


def _fmt(numbers: dict[str, Any], key: str, digits: int = 2) -> str:
    entry = numbers.get(key)
    if not isinstance(entry, dict) or entry.get("value") is None:
        return "0"
    val = float(entry["value"])
    if abs(val) >= 1000 and float(val).is_integer():
        return f"{int(val):,}"
    return f"{val:.{digits}f}"


def render_fallback_narrative(
    analysis_type: str,
    params: dict[str, Any],
    stats: dict[str, Any],
    numbers: dict[str, Any],
) -> str:
    if analysis_type == "distribution":
        col = params.get("column", "")
        if stats.get("is_empty"):
            return f"Không có dữ liệu khớp bộ lọc (0 dòng) cho cột {col}."
        if stats.get("all_null"):
            return f"Cột {col} toàn bộ là giá trị null trên {_fmt(numbers, 'row_count', 0)} dòng."
        return (
            f"Cột {col} có {_fmt(numbers, 'row_count', 0)} dòng "
            f"(trung bình {_fmt(numbers, 'mean')}, trung vị {_fmt(numbers, 'median')}, "
            f"p95 {_fmt(numbers, 'p95')}, skewness {_fmt(numbers, 'skewness')}, "
            f"tỷ lệ null {_fmt(numbers, 'null_rate_pct')}%)."
        )

    if analysis_type == "correlation":
        top = stats.get("top_pair")
        if not top:
            return "Không phát hiện cặp cột nào có tương quan hợp lệ."
        return (
            f"Cặp cột có tương quan mạnh nhất là {top['col_x']} và {top['col_y']} "
            f"với hệ số Pearson r = {_fmt(numbers, 'top_r', 3)} "
            f"trên {_fmt(numbers, 'pair_n', 0)} dòng."
        )

    if analysis_type == "segment_compare":
        top = stats.get("top_segment")
        measure = params.get("measure", "")
        dim = params.get("dimension", "")
        if not top:
            return f"Không đủ dữ liệu để so sánh {measure} theo {dim}."
        return (
            f"Nhóm {dim}={top['segment']} có {measure} trung bình {_fmt(numbers, 'top_mean')} "
            f"so với {_fmt(numbers, 'rest_mean')} của phần còn lại "
            f"(Cohen's d = {_fmt(numbers, 'cohen_d', 2)}, chiếm {_fmt(numbers, 'segment_share_pct')}% dữ liệu)."
        )

    if analysis_type == "anomaly":
        peak = stats.get("peak")
        measure = params.get("measure", "")
        if not peak:
            return f"Không phát hiện điểm bất thường cho {measure}."
        split_note = f" (nhóm {stats['best_split']})" if stats.get("best_split") else ""
        return (
            f"Phát hiện {_fmt(numbers, 'anomaly_count', 0)} điểm bất thường trên chuỗi {measure}{split_note}; "
            f"đỉnh mạnh nhất tại {peak['time_bucket']} với giá trị {_fmt(numbers, 'peak_value')} "
            f"và |z| = {_fmt(numbers, 'max_abs_z', 2)}."
        )

    if analysis_type == "trend":
        cp = stats.get("change_point")
        measure = params.get("measure", "")
        if not cp:
            return f"Không đủ điểm thời gian để phân tích xu hướng {measure}."
        return (
            f"Chuỗi {measure} có điểm đổi chiều quanh {cp['time_bucket']}: "
            f"trung bình đổi từ {_fmt(numbers, 'before_mean')} sang {_fmt(numbers, 'after_mean')} "
            f"({_fmt(numbers, 'pct_change')}%, CUSUM = {_fmt(numbers, 'cusum_score', 2)})."
        )

    if analysis_type == "contribution":
        top = stats.get("top_segment")
        measure = params.get("measure", "")
        dim = params.get("dimension", "")
        split_at = params.get("split_at", "")
        if not top:
            return f"Không đủ dữ liệu phân rã {measure} theo {dim}."
        return (
            f"Phân rã {measure} theo {dim} trước/sau {split_at} "
            f"(tổng đổi {_fmt(numbers, 'total_pct_change')}%, từ {_fmt(numbers, 'total_before')} sang {_fmt(numbers, 'total_after')}): "
            f"nhóm {dim}={top['segment']} đóng góp lớn nhất ({_fmt(numbers, 'top_contribution_pct')}%, "
            f"đổi từ {_fmt(numbers, 'top_before')} sang {_fmt(numbers, 'top_after')}). "
            f"[Lưu ý: đây là phân rã đóng góp, không phải kết luận nhân quả.]"
        )

    return "Đã hoàn thành phân tích."
