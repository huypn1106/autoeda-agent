"""Adversarial & formatting tests for the Number Guard hard gate."""
from __future__ import annotations

from autoeda_harness.number_guard import verify_narrative_numbers


def test_valid_english_and_vietnamese_formats() -> None:
    numbers = {
        "row_count": {"value": 1234500.0},
        "mean": {"value": 182.43},
        "pct_change": {"value": -12.5},
        "null_ratio": {"value": 0.08},
        "cohen_d": {"value": 1.234},
    }
    cases = [
        "Trong 1,234,500 dòng, giá trị trung bình là 182.4 và thay đổi -12.5%.",
        "Tổng 1,2 triệu bản ghi, tỷ lệ null 8%, trung bình 182,43.",
        "Total 1.2M rows with mean 182.43 and drop of 12.5% (d=1.234).",
        "Dữ liệu có 1.234.500 dòng, giảm 12,5%.",
    ]
    for text in cases:
        res = verify_narrative_numbers(text, numbers)
        assert res.ok, f"False positive on valid text: {text!r} -> unmatched={res.unmatched}"


def test_whitelist_dates_versions_and_column_names() -> None:
    numbers = {"pct_change": {"value": -35.2}, "before_mean": {"value": 100.0}}
    text = "Từ ngày 2026-11-15, cột metric_001 của app_version 5.2.0 giảm 35.2% so với mức 100.0."
    res = verify_narrative_numbers(
        text,
        numbers,
        params={"column": "metric_001"},
        filters=[{"col": "app_version", "op": "=", "value": "5.2.0"}],
    )
    assert res.ok, f"Whitelist failed: {res.unmatched}"


def test_blocks_hallucinated_numbers() -> None:
    numbers = {"mean": {"value": 182.4}, "cohen_d": {"value": 0.85}}
    bad_cases = [
        "Giá trị trung bình đạt 250.0, cao hơn hẳn trước đó.",
        "Tăng trưởng đột biến 45% trong tuần qua.",
        "Có khoảng 2.3M khách hàng bị ảnh hưởng, trung bình 182.4.",
        "Chỉ số trung bình là 182.4 với Cohen's d = 1.92.",
    ]
    for text in bad_cases:
        res = verify_narrative_numbers(text, numbers)
        assert not res.ok, f"HALLUCINATION LEAKED: {text!r}"
        assert len(res.unmatched) >= 1
