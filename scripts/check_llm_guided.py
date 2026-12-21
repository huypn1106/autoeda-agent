"""Smoke test: verify local LLM endpoint obeys JSON Schema guided decoding with enums."""
from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

import jsonschema
from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

ROOT = Path(__file__).resolve().parent.parent
PLAN_SCHEMA = json.loads((ROOT / "contracts" / "plan.schema.json").read_text(encoding="utf-8"))

# Simplified enum-constrained schema for first-day guided-decoding smoke test
SMOKE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["analyses"],
    "properties": {
        "analyses": {
            "type": "array",
            "minItems": 1,
            "maxItems": 4,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["type", "reason"],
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
                    "reason": {"type": "string"},
                },
            },
        }
    },
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default=os.getenv("LLM_BASE_URL", "http://localhost:11434/v1"))
    parser.add_argument("--model", default=os.getenv("LLM_MODEL", "qwen2.5-coder:latest"))
    parser.add_argument("--api-key", default=os.getenv("LLM_API_KEY", "ollama"))
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args()

    client = OpenAI(base_url=args.base_url, api_key=args.api_key, timeout=60)
    passed = 0
    latencies: list[float] = []

    for i in range(1, args.runs + 1):
        t0 = time.perf_counter()
        resp = client.chat.completions.create(
            model=args.model,
            temperature=0.0,
            messages=[
                {
                    "role": "system",
                    "content": "Pick 2 suitable analyses from the allowed enum for a transactions table with amount, region, dt.",
                },
                {"role": "user", "content": "Return the analysis plan as JSON."},
            ],
            response_format={
                "type": "json_schema",
                "json_schema": {"name": "analysis_plan_smoke", "strict": True, "schema": SMOKE_SCHEMA},
            },
        )
        dt_ms = (time.perf_counter() - t0) * 1000
        latencies.append(dt_ms)
        raw = resp.choices[0].message.content or ""
        try:
            data = json.loads(raw)
            jsonschema.validate(instance=data, schema=SMOKE_SCHEMA)
            passed += 1
            print(f"[run {i}/{args.runs}] OK ({dt_ms:.0f} ms): {data}")
        except Exception as exc:
            print(f"[run {i}/{args.runs}] FAIL ({dt_ms:.0f} ms): {exc} | raw={raw!r}")

    avg_ms = sum(latencies) / len(latencies) if latencies else 0.0
    print(f"\nSummary: {passed}/{args.runs} valid | avg latency: {avg_ms:.0f} ms | plan_schema loaded: {PLAN_SCHEMA['title']}")
    if passed != args.runs:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
