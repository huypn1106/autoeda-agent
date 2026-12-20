"""CLI demo runner: python -m agent.demo --scale small [--no-llm]."""
from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from agent.pipeline import analyze
from engine.router import EngineRouter
from profiler.profiler import DatasetProfiler


def default_datasets(data_dir: str = "data") -> list[tuple[str, dict]]:
    pq_path = str((Path(data_dir) / "sessions_pq").resolve())
    return [
        ("events_daily", {"kind": "doris", "db": "demo", "table": "events_daily"}),
        ("users_wide", {"kind": "doris", "db": "demo", "table": "users_wide"}),
        ("transactions", {"kind": "doris", "db": "demo", "table": "transactions"}),
        ("sessions_pq", {"kind": "parquet", "path": pq_path}),
        ("noise_only", {"kind": "doris", "db": "demo", "table": "noise_only"}),
    ]


async def _run_all(use_llm: bool) -> None:
    router = EngineRouter(data_dir="data")
    profiler = DatasetProfiler(router=router)
    for name, ref in default_datasets():
        res = await analyze(ref, use_llm=use_llm, router=router, profiler=profiler)
        print(f"\n=== {name} (session={res['session_id']}, plan_valid={res['plan']['valid_rate']:.0%}) ===")
        print(f"Summary: {res['summary']}")
        for idx, f in enumerate(res["findings"][:3], start=1):
            print(
                f"  [{idx}] {f['analysis']['type']} score={f['signal_score']:.2f} "
                f"status={f['narrative_status']} engine={f['provenance']['engine']}"
            )
            print(f"      {f['narrative']}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scale", default="small")
    parser.add_argument("--no-llm", action="store_true")
    args = parser.parse_args()
    asyncio.run(_run_all(use_llm=not args.no_llm))


if __name__ == "__main__":
    main()
