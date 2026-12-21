"""Template-only provenance, explain, report_edit, and out_of_scope handlers."""
from __future__ import annotations

from typing import Any


def handle_provenance(finding: dict[str, Any], profile: dict[str, Any] | None = None) -> dict[str, Any]:
    prov = finding.get("provenance") or {}
    filters = finding.get("filters") or []
    filter_txt = ", ".join(f"{f['col']} {f['op']} {f['value']}" for f in filters) if filters else "không có bộ lọc"

    nums = finding.get("numbers") or {}
    sample_ratios = [float(n.get("sample_ratio", 1.0)) for n in nums.values() if isinstance(n, dict)]
    min_sample = min(sample_ratios) if sample_ratios else 1.0
    approx_items = [k for k, n in nums.items() if isinstance(n, dict) and n.get("approx")]
    parts = (profile or {}).get("partitions_scanned") or []

    text = (
        f"Finding {finding['finding_id']} ({finding['analysis']['type']}) được tính bằng engine "
        f"{prov.get('engine', 'unknown')}, quét {int(prov.get('rows_scanned', 0)):,} dòng, "
        f"tỷ lệ sample {(min_sample * 100):.0f}%, "
        f"bộ lọc: {filter_txt}, "
        f"partitions: {len(parts)} ({', '.join(parts[:3])}{'...' if len(parts) > 3 else ''}), "
        f"số xấp xỉ: {', '.join(approx_items) if approx_items else 'không có'}, "
        f"sql_hash={prov.get('sql_hash', '')}, cache_hit={prov.get('cache_hit', False)}."
    )
    return {
        "kind": "answer",
        "finding_ids": [finding["finding_id"]],
        "answer": text,
        "narrative_status": "verified",
        "labels": ["provenance"],
    }


def handle_refuse(reason: str | None = None) -> dict[str, Any]:
    why = reason or "Hệ thống không hỗ trợ dự báo tương lai, kết luận nhân quả hoặc tự tạo metric mới."
    return {
        "kind": "refused",
        "finding_ids": [],
        "answer": (
            f"Yêu cầu nằm ngoài phạm vi: {why} "
            "Bạn có thể hỏi thay thế: giải thích finding đang chọn, tính % thay đổi (`derive`), "
            "lọc/tách theo cột (`drill`), so sánh segment (`compare`), hoặc phân rã đóng góp (`contribution`)."
        ),
        "narrative_status": "verified",
        "labels": ["out_of_scope"],
    }


def handle_report_edit_message(edit_op: str, finding_id: str, note_text: str | None = None) -> str:
    if edit_op == "pin":
        return f"Đã ghim finding {finding_id} (tạo version report mới)."
    if edit_op == "unpin":
        return f"Đã bỏ ghim finding {finding_id} (tạo version report mới)."
    if edit_op == "hide":
        return f"Đã ẩn finding {finding_id} (tạo version report mới)."
    if edit_op == "unhide":
        return f"Đã hiện lại finding {finding_id} (tạo version report mới)."
    if edit_op == "note":
        return f"Đã thêm ghi chú cho {finding_id}: “{note_text or ''}” (tạo version report mới)."
    return f"Đã cập nhật report cho {finding_id}."
