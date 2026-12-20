"""Validate all 5 contract JSON Schemas with valid and invalid fixtures."""
from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest
from referencing import Registry, Resource

ROOT = Path(__file__).resolve().parent.parent
CONTRACTS = ROOT / "contracts"


def _build_registry() -> tuple[dict[str, dict], Registry]:
    schemas: dict[str, dict] = {}
    resources = []
    for path in sorted(CONTRACTS.glob("*.schema.json")):
        schema = json.loads(path.read_text(encoding="utf-8"))
        schemas[path.name] = schema
        resources.append((schema["$id"], Resource.from_contents(schema)))
    return schemas, Registry().with_resources(resources)


SCHEMAS, REGISTRY = _build_registry()


def _validate(schema_name: str, payload: dict) -> None:
    validator = jsonschema.Draft202012Validator(SCHEMAS[schema_name], registry=REGISTRY)
    validator.validate(payload)


def test_dataset_ref_valid_and_invalid() -> None:
    _validate(
        "dataset_ref.schema.json",
        {"kind": "doris", "db": "demo", "table": "events_daily", "partitions": {"dt": ["2026-11-01", "2026-11-30"]}},
    )
    _validate(
        "dataset_ref.schema.json",
        {"kind": "parquet", "path": "file:///data/sessions_pq"},
    )
    with pytest.raises(jsonschema.ValidationError):
        _validate("dataset_ref.schema.json", {"kind": "doris", "path": "/wrong"})


def test_profile_v1_requires_error_when_approx() -> None:
    valid = {
        "schema_version": "1",
        "dataset_ref": {"kind": "doris", "db": "demo", "table": "transactions"},
        "row_count": 1000,
        "row_count_exact": True,
        "sample_ratio": 1.0,
        "partitions_scanned": ["all"],
        "computed_at": "2026-12-20T12:00:00Z",
        "columns": [
            {
                "name": "amount",
                "dtype": "double",
                "role": "measure",
                "null_rate": 0.02,
                "distinct_count": {"value": 900, "approx": True, "error": 0.02, "error_unit": "rel"},
            }
        ],
    }
    _validate("profile.v1.schema.json", valid)

    invalid = json.loads(json.dumps(valid))
    invalid["columns"][0]["distinct_count"]["error"] = None
    with pytest.raises(jsonschema.ValidationError):
        _validate("profile.v1.schema.json", invalid)


def test_plan_enum_enforced() -> None:
    _validate(
        "plan.schema.json",
        {
            "analyses": [
                {
                    "type": "segment_compare",
                    "params": {"measure": "amount", "dimension": "region", "agg": "mean"},
                    "reason": "Compare amount across regions",
                }
            ]
        },
    )
    with pytest.raises(jsonschema.ValidationError):
        _validate(
            "plan.schema.json",
            {
                "analyses": [
                    {"type": "magic_ai_guess", "params": {"column": "x"}, "reason": "invalid"}
                ]
            },
        )


def test_finding_and_chartspec() -> None:
    finding = {
        "finding_id": "f_01",
        "session_id": "s_01",
        "analysis": {"type": "segment_compare", "params": {"measure": "amount", "dimension": "region"}},
        "filters": [{"col": "platform", "op": "=", "value": "android"}],
        "numbers": {"mean_segment": {"value": 182.4, "approx": True, "error": 3.1, "sample_ratio": 0.1}},
        "signal_score": 0.82,
        "chart": {
            "type": "column",
            "title": "Mean amount by region",
            "x": "region",
            "y": "mean",
            "series": [{"name": "Mean", "field": "mean"}],
            "data": [{"region": "north", "mean": 182.4}],
        },
        "narrative": "Region north has mean 182.4.",
        "narrative_status": "verified",
        "provenance": {"engine": "duckdb", "sql_hash": "abc123", "rows_scanned": 1000, "cache_hit": False},
    }
    _validate("finding.schema.json", finding)

    bad = json.loads(json.dumps(finding))
    bad["narrative_status"] = "unverified"
    with pytest.raises(jsonschema.ValidationError):
        _validate("finding.schema.json", bad)
