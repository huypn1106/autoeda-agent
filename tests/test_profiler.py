"""Tests for Profile JSON v1 generation, role heuristics, freshness, and caching."""
from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest
from referencing import Registry, Resource

from engine.router import EngineRouter
from profiler.profiler import DatasetProfiler
from profiler.store import ContextSink, ProfileStore

DATA_DIR = Path("data")
CONTRACTS = Path("contracts")
pytestmark = pytest.mark.skipif(not (DATA_DIR / "users_wide.parquet").exists(), reason="Run datagen.generate first")


def _validate_profile(doc: dict) -> None:
    resources = []
    schemas = {}
    for p in sorted(CONTRACTS.glob("*.schema.json")):
        s = json.loads(p.read_text(encoding="utf-8"))
        schemas[p.name] = s
        resources.append((s["$id"], Resource.from_contents(s)))
    reg = Registry().with_resources(resources)
    jsonschema.Draft202012Validator(schemas["profile.v1.schema.json"], registry=reg).validate(doc)


def test_profile_users_wide_roles_and_schema(tmp_path: Path) -> None:
    profiler = DatasetProfiler(
        router=EngineRouter(data_dir=DATA_DIR, prefer_duckdb=True),
        store=ProfileStore(pg_dsn="postgresql://invalid:invalid@127.0.0.1:1/none", local_dir=tmp_path / "profiles"),
        context_sink=ContextSink(pg_dsn="postgresql://invalid:invalid@127.0.0.1:1/none", local_log=tmp_path / "sink.jsonl"),
    )
    doc = profiler.profile({"kind": "doris", "db": "demo", "table": "users_wide"})
    _validate_profile(doc)

    by_name = {c["name"]: c for c in doc["columns"]}
    assert by_name["user_id"]["role"] == "id"
    assert by_name["device_fingerprint"]["role"] == "id"
    assert by_name["const_flag"]["is_constant"] is True
    assert by_name["const_flag"]["role"] == "dimension"
    assert 0.35 <= by_name["nullable_40pct"]["null_rate"] <= 0.45
    assert by_name["metric_001"]["role"] == "measure"
    assert by_name["plan_tier"]["role"] == "dimension"

    # Second call should hit store and preserve computed_at
    doc2 = profiler.profile({"kind": "doris", "db": "demo", "table": "users_wide"})
    assert doc2["computed_at"] == doc["computed_at"]
    assert (tmp_path / "sink.jsonl").is_file()


def test_profile_sessions_pq_detects_missing_partition(tmp_path: Path) -> None:
    profiler = DatasetProfiler(
        router=EngineRouter(data_dir=DATA_DIR, prefer_duckdb=True),
        store=ProfileStore(pg_dsn="postgresql://invalid:invalid@127.0.0.1:1/none", local_dir=tmp_path / "profiles"),
        context_sink=ContextSink(pg_dsn="postgresql://invalid:invalid@127.0.0.1:1/none", local_log=tmp_path / "sink.jsonl"),
    )
    doc = profiler.profile({"kind": "parquet", "path": str((DATA_DIR / "sessions_pq").resolve())})
    _validate_profile(doc)
    assert "2026-11-18" in doc["missing_partitions"]
