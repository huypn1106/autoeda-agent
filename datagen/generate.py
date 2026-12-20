"""Deterministic synthetic dataset generator (5 datasets, 3 scales).

Usage:
    python -m datagen.generate --scale small|medium|large
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

SCALE_CONFIG = {
    "small": {
        "events_rows": 60_000,
        "users_rows": 20_000,
        "transactions_rows": 50_000,
        "sessions_rows": 120_000,
        "noise_rows": 25_000,
    },
    "medium": {
        "events_rows": 500_000,
        "users_rows": 150_000,
        "transactions_rows": 500_000,
        "sessions_rows": 2_000_000,
        "noise_rows": 150_000,
    },
    "large": {
        "events_rows": 2_000_000,
        "users_rows": 500_000,
        "transactions_rows": 2_000_000,
        "sessions_rows": 10_000_000,
        "noise_rows": 500_000,
    },
}

START_DATE = date(2026, 11, 1)
NUM_DAYS = 30
SEED = 20261220


def _write_partitioned(table: pa.Table, out_dir: Path, part_col: str = "dt") -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    # Clean existing partition files for deterministic re-runs
    for p in out_dir.rglob("*.parquet"):
        p.unlink()
    col_vals = table.column(part_col).to_pylist()
    unique_parts = sorted(set(col_vals))
    for part_val in unique_parts:
        part_dir = out_dir / f"{part_col}={part_val}"
        part_dir.mkdir(parents=True, exist_ok=True)
        mask = pa.array([v == part_val for v in col_vals], type=pa.bool_())
        sub = table.filter(mask).drop([part_col])
        pq.write_table(sub, part_dir / "part-000.parquet", compression="snappy")


def generate_events_daily(n: int, out_dir: Path, rng: np.random.Generator) -> None:
    """Time-series table partitioned by dt with weekly cycle, trend shift, 2 spikes, android 5.2.0 drop."""
    day_idx = rng.integers(0, NUM_DAYS, size=n)
    dates = [(START_DATE + timedelta(days=int(d))).isoformat() for d in day_idx]
    platforms = rng.choice(["ios", "android", "web"], size=n, p=[0.35, 0.45, 0.20])
    app_versions = np.where(
        platforms == "android",
        rng.choice(["5.1.0", "5.2.0", "5.3.0"], size=n, p=[0.3, 0.5, 0.2]),
        rng.choice(["5.1.0", "5.3.0"], size=n, p=[0.5, 0.5]),
    )
    countries = rng.choice(["VN", "TH", "SG", "ID", "MY"], size=n, p=[0.45, 0.2, 0.1, 0.15, 0.1])

    # Baseline + weekly seasonality (weekend higher)
    dow = day_idx % 7
    weekly = np.where((dow == 5) | (dow == 6), 18.0, 0.0)
    # Trend shifts downward after 2026-11-15 (day_idx >= 14)
    trend = np.where(day_idx < 14, 0.5 * day_idx, -2.8 * (day_idx - 14))
    # Two sharp positive spikes on 2026-11-12 (idx 11) and 2026-11-24 (idx 23)
    spike = np.where((day_idx == 11) | (day_idx == 23), 95.0, 0.0)
    # Segment drop: platform=android AND app_version=5.2.0 after 2026-11-15
    seg_drop = np.where((platforms == "android") & (app_versions == "5.2.0") & (day_idx >= 14), -48.0, 0.0)

    events = np.maximum(1.0, 100.0 + weekly + trend + spike + seg_drop + rng.normal(0, 12.0, size=n))
    latency_ms = np.maximum(5.0, rng.lognormal(mean=4.2, sigma=0.5, size=n))
    # Intentional nulls & dirty values
    null_mask = rng.random(size=n) < 0.02
    events_list = [None if m else round(float(v), 2) for v, m in zip(events, null_mask)]
    revenue = np.round(events * rng.uniform(0.05, 0.15, size=n), 2)
    user_id = rng.integers(1, 50_000, size=n)

    table = pa.table(
        {
            "dt": dates,
            "user_id": user_id,
            "platform": platforms,
            "app_version": app_versions,
            "country": countries,
            "events": events_list,
            "revenue": revenue,
            "latency_ms": np.round(latency_ms, 2),
            "is_active": rng.choice([0, 1], size=n, p=[0.18, 0.82]),
        }
    )
    _write_partitioned(table, out_dir / "events_daily", "dt")
    print(f"[datagen] events_daily: {n:,} rows -> {out_dir / 'events_daily'}")


def generate_users_wide(n: int, out_dir: Path, rng: np.random.Generator) -> None:
    """Wide table (~200 cols) with correlated pairs, 40% null col, constant col, id col, high-cardinality col."""
    data: dict[str, pa.Array | np.ndarray] = {}
    data["user_id"] = np.arange(1, n + 1, dtype=np.int64)
    data["device_fingerprint"] = [f"fp_{i:09d}" for i in range(n)]  # very high cardinality
    data["const_flag"] = np.ones(n, dtype=np.int32)
    data["plan_tier"] = rng.choice(["free", "plus", "pro", "enterprise"], size=n, p=[0.55, 0.25, 0.15, 0.05])
    data["country"] = rng.choice(["VN", "TH", "SG", "ID", "MY", "PH"], size=n)

    # Strong positive correlation pair (r ~ 0.8)
    m1 = rng.normal(50.0, 15.0, size=n)
    m2 = 0.8 * m1 + np.sqrt(1 - 0.8**2) * rng.normal(50.0, 15.0, size=n)
    # Moderate-strong negative correlation pair (r ~ -0.6)
    m3 = rng.normal(100.0, 20.0, size=n)
    m4 = -0.6 * m3 + np.sqrt(1 - 0.6**2) * rng.normal(100.0, 20.0, size=n)

    data["metric_001"] = np.round(m1, 3)
    data["metric_002"] = np.round(m2, 3)
    data["metric_003"] = np.round(m3, 3)
    data["metric_004"] = np.round(m4, 3)

    # Column with ~40% nulls
    m5 = rng.normal(10.0, 3.0, size=n)
    null_40 = rng.random(size=n) < 0.40
    data["nullable_40pct"] = [None if flag else round(float(v), 3) for v, flag in zip(m5, null_40)]

    # Remaining numeric columns up to 200 total
    for idx in range(5, 195):
        data[f"metric_{idx:03d}"] = np.round(rng.normal(0.0, 1.0, size=n), 3)

    table = pa.table(data)
    out_file = out_dir / "users_wide.parquet"
    pq.write_table(table, out_file, compression="snappy")
    print(f"[datagen] users_wide: {n:,} rows x {len(data)} cols -> {out_file}")


def generate_transactions(n: int, out_dir: Path, rng: np.random.Generator) -> None:
    """Categorical-heavy table: lognormal amount, one region with 2x mean, outliers, rare category <0.1%."""
    regions = rng.choice(
        ["north", "south", "central", "east", "west", "rare_island"],
        size=n,
        p=[0.22, 0.25, 0.20, 0.17, 0.1592, 0.0008],
    )
    channels = rng.choice(["app", "web", "pos", "partner"], size=n, p=[0.5, 0.25, 0.2, 0.05])
    payment_method = rng.choice(["card", "ewallet", "bank", "cod"], size=n, p=[0.35, 0.35, 0.2, 0.1])
    day_idx = rng.integers(0, NUM_DAYS, size=n)
    dates = [(START_DATE + timedelta(days=int(d))).isoformat() for d in day_idx]

    amount = rng.lognormal(mean=4.0, sigma=0.85, size=n)
    # Plant region=north with ~2x mean
    amount = np.where(regions == "north", amount * 2.1, amount)
    # Plant ~0.5% extreme outliers
    outlier_mask = rng.random(size=n) < 0.005
    amount = np.where(outlier_mask, amount * rng.uniform(12.0, 25.0, size=n), amount)
    # Intentional nulls (3%)
    null_mask = rng.random(size=n) < 0.03
    amount_list = [None if m else round(float(v), 2) for v, m in zip(amount, null_mask)]

    table = pa.table(
        {
            "tx_id": np.arange(1, n + 1, dtype=np.int64),
            "dt": dates,
            "region": regions,
            "channel": channels,
            "payment_method": payment_method,
            "customer_tier": rng.choice(["bronze", "silver", "gold", "vip"], size=n, p=[0.5, 0.3, 0.15, 0.05]),
            "amount": amount_list,
            "items": rng.integers(1, 12, size=n),
            "is_refund": rng.choice([0, 1], size=n, p=[0.96, 0.04]),
        }
    )
    out_file = out_dir / "transactions.parquet"
    pq.write_table(table, out_file, compression="snappy")
    print(f"[datagen] transactions: {n:,} rows -> {out_file}")


def generate_sessions_pq(n: int, out_dir: Path, rng: np.random.Generator) -> None:
    """Largest partitioned Parquet table with hourly cycle & missing partition dt=2026-11-18."""
    missing_day_idx = 17  # 2026-11-18
    valid_days = [d for d in range(NUM_DAYS) if d != missing_day_idx]
    day_idx = rng.choice(valid_days, size=n)
    hour = rng.integers(0, 24, size=n)
    dates = [(START_DATE + timedelta(days=int(d))).isoformat() for d in day_idx]
    event_ts = [
        (datetime(2026, 11, 1, 0, 0, 0) + timedelta(days=int(d), hours=int(h), minutes=int(m))).isoformat(sep=" ")
        for d, h, m in zip(day_idx, hour, rng.integers(0, 60, size=n))
    ]
    # Strong hourly cycle (peak around 20:00, low around 04:00)
    hourly_wave = 180.0 + 110.0 * np.sin((hour - 8) * 2 * np.pi / 24.0)
    duration_sec = np.maximum(5.0, hourly_wave + rng.normal(0, 35.0, size=n))
    device = rng.choice(["mobile", "desktop", "tablet"], size=n, p=[0.65, 0.28, 0.07])

    table = pa.table(
        {
            "dt": dates,
            "event_ts": event_ts,
            "session_id": np.arange(1, n + 1, dtype=np.int64),
            "device": device,
            "pages_viewed": np.maximum(1, rng.poisson(4.5, size=n)),
            "duration_sec": np.round(duration_sec, 2),
        }
    )
    _write_partitioned(table, out_dir / "sessions_pq", "dt")
    print(f"[datagen] sessions_pq: {n:,} rows (missing dt=2026-11-18) -> {out_dir / 'sessions_pq'}")


def generate_noise_only(n: int, out_dir: Path, rng: np.random.Generator) -> None:
    """Pure random baseline — no planted patterns; used to measure false-positive rate."""
    day_idx = rng.integers(0, NUM_DAYS, size=n)
    dates = [(START_DATE + timedelta(days=int(d))).isoformat() for d in day_idx]
    table = pa.table(
        {
            "dt": dates,
            "group_a": rng.choice(["A", "B", "C", "D"], size=n),
            "group_b": rng.choice(["X", "Y", "Z"], size=n),
            "x1": np.round(rng.normal(0.0, 10.0, size=n), 3),
            "x2": np.round(rng.normal(0.0, 10.0, size=n), 3),
            "x3": np.round(rng.normal(0.0, 10.0, size=n), 3),
        }
    )
    out_file = out_dir / "noise_only.parquet"
    pq.write_table(table, out_file, compression="snappy")
    print(f"[datagen] noise_only: {n:,} rows -> {out_file}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scale", choices=list(SCALE_CONFIG.keys()), default="small")
    parser.add_argument("--out-dir", default="data")
    args = parser.parse_args()

    cfg = SCALE_CONFIG[args.scale]
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(SEED)

    generate_events_daily(cfg["events_rows"], out_dir, rng)
    generate_users_wide(cfg["users_rows"], out_dir, rng)
    generate_transactions(cfg["transactions_rows"], out_dir, rng)
    generate_sessions_pq(cfg["sessions_rows"], out_dir, rng)
    generate_noise_only(cfg["noise_rows"], out_dir, rng)
    print(f"[datagen] all 5 datasets generated at scale={args.scale}")


if __name__ == "__main__":
    main()
