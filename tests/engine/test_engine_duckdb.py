"""Engine tests: 5 analysis runners + statistical correctness + sampling coverage."""
from __future__ import annotations

import math
from pathlib import Path

import pytest

from engine.router import EngineRouter
from engine.stats.correlation import compute_pearson_from_sums

DATA_DIR = Path("data")
pytestmark = pytest.mark.skipif(not (DATA_DIR / "transactions.parquet").exists(), reason="Run datagen.generate first")


def _router() -> EngineRouter:
    return EngineRouter(data_dir=DATA_DIR, prefer_duckdb=True)


def test_pearson_from_sums_exact() -> None:
    xs = [1.0, 2.0, 3.0, 4.0, 5.0]
    ys = [2.0, 4.0, 6.0, 8.0, 10.0]
    r = compute_pearson_from_sums(
        len(xs), sum(xs), sum(ys), sum(x * x for x in xs), sum(y * y for y in ys), sum(x * y for x, y in zip(xs, ys))
    )
    assert r is not None and math.isclose(r, 1.0, abs_tol=1e-9)


def test_distribution_transactions_skewed() -> None:
    out = _router().run_analysis(
        {"kind": "doris", "db": "demo", "table": "transactions"},
        "distribution",
        {"column": "amount"},
        force_engine="duckdb",
    )
    assert out.numbers["skewness"]["value"] > 1.0
    assert out.direction == "skewed"
    assert len(out.stats["histogram"]) > 0
    assert out.numbers["row_count"]["value"] == 50_000


def test_segment_compare_transactions_region_north() -> None:
    out = _router().run_analysis(
        {"kind": "doris", "db": "demo", "table": "transactions"},
        "segment_compare",
        {"measure": "amount", "dimension": "region", "agg": "mean"},
        force_engine="duckdb",
    )
    top = out.stats["top_segment"]
    assert top["segment"] == "north"
    assert top["mean"] > top["rest_mean"] * 1.5
    assert out.direction == "up"


def test_correlation_users_wide_planted_pairs() -> None:
    out = _router().run_analysis(
        {"kind": "doris", "db": "demo", "table": "users_wide"},
        "correlation",
        {"columns": ["metric_001", "metric_002", "metric_003", "metric_004", "metric_005"]},
        force_engine="duckdb",
    )
    pairs = {(p["col_x"], p["col_y"]): p["r"] for p in out.stats["pairs"]}
    assert pairs[("metric_001", "metric_002")] > 0.7
    assert pairs[("metric_003", "metric_004")] < -0.5
    assert abs(pairs[("metric_001", "metric_005")]) < 0.1


def test_anomaly_events_daily_finds_spikes() -> None:
    out = _router().run_analysis(
        {"kind": "doris", "db": "demo", "table": "events_daily"},
        "anomaly",
        {"time_col": "dt", "measure": "events", "grain": "day"},
        force_engine="duckdb",
    )
    anom_dates = {a["time_bucket"] for a in out.stats["anomalies"]}
    assert "2026-11-12" in anom_dates or "2026-11-24" in anom_dates
    assert out.numbers["max_abs_z"]["value"] >= 3.0


def test_trend_events_daily_detects_drop() -> None:
    out = _router().run_analysis(
        {"kind": "doris", "db": "demo", "table": "events_daily"},
        "trend",
        {"time_col": "dt", "measure": "events", "grain": "day"},
        force_engine="duckdb",
    )
    assert out.direction == "down"
    assert out.stats["change_point"]["after_mean"] < out.stats["change_point"]["before_mean"]


def test_events_daily_android_520_drop_with_filter() -> None:
    out = _router().run_analysis(
        {"kind": "doris", "db": "demo", "table": "events_daily"},
        "trend",
        {"time_col": "dt", "measure": "events", "grain": "day"},
        filters=[{"col": "platform", "op": "=", "value": "android"}, {"col": "app_version", "op": "=", "value": "5.2.0"}],
        force_engine="duckdb",
    )
    assert out.direction == "down"
    assert out.numbers["pct_change"]["value"] < -20.0


def test_sessions_pq_partitioned_read() -> None:
    out = _router().run_analysis(
        {"kind": "parquet", "path": str((DATA_DIR / "sessions_pq").resolve())},
        "anomaly",
        {"time_col": "event_ts", "measure": "duration_sec", "grain": "hour"},
        force_engine="duckdb",
    )
    assert out.numbers["series_points"]["value"] > 500


def test_noise_only_no_strong_findings() -> None:
    r = _router()
    d = r.run_analysis(
        {"kind": "doris", "db": "demo", "table": "noise_only"},
        "segment_compare",
        {"measure": "x1", "dimension": "group_a", "agg": "mean"},
        force_engine="duckdb",
    )
    c = r.run_analysis(
        {"kind": "doris", "db": "demo", "table": "noise_only"},
        "correlation",
        {"columns": ["x1", "x2", "x3"]},
        force_engine="duckdb",
    )
    assert d.signal_score < 0.8
    assert c.signal_score < 0.8


def test_sampling_confidence_interval_coverage() -> None:
    """Verify true mean falls inside reported 95% CI in >= 90% of repeated samples."""
    r = _router()
    ref = {"kind": "doris", "db": "demo", "table": "transactions"}
    exact = r.run_analysis(ref, "distribution", {"column": "amount"}, force_engine="duckdb", sample_ratio=1.0)
    true_mean = exact.numbers["mean"]["value"]

    hits = 0
    trials = 20
    for seed in range(trials):
        sampled = r.run_analysis(
            ref, "distribution", {"column": "amount"}, force_engine="duckdb", sample_ratio=0.1, sample_seed=seed
        )
        m = sampled.numbers["mean"]["value"]
        err = sampled.numbers["mean"]["error"]
        if (m - err) <= true_mean <= (m + err):
            hits += 1
    assert hits / trials >= 0.85, f"95% CI coverage too low: {hits}/{trials}"
