"""Run-level sandbox and cost limits for the EDA Agent Mesh."""
from __future__ import annotations

import threading
import time
from dataclasses import asdict, dataclass
from typing import Any


class BudgetExceededError(RuntimeError):
    """Raised when an EDA agent run exceeds its configured sandbox/cost limit."""


@dataclass(frozen=True)
class RunBudget:
    """Hard limits for a single EDA run (Sandbox · cost limits)."""

    max_tool_calls: int = 20
    max_llm_calls: int = 16
    max_tokens: int = 200_000
    max_rows_scanned: int = 50_000_000
    max_elapsed_seconds: float = 120.0
    max_concurrency: int = 2


class BudgetTracker:
    """Thread-safe usage tracker enforcing RunBudget limits before/after each call."""

    def __init__(self, budget: RunBudget | None = None) -> None:
        self.budget = budget or RunBudget()
        self._lock = threading.Lock()
        self._started_at = time.perf_counter()
        self.tool_calls = 0
        self.llm_calls = 0
        self.tokens_used = 0
        self.rows_scanned = 0

    @property
    def elapsed_ms(self) -> float:
        return (time.perf_counter() - self._started_at) * 1000

    def check_time(self) -> None:
        if self.elapsed_ms > self.budget.max_elapsed_seconds * 1000:
            raise BudgetExceededError(
                f"Run exceeded max_elapsed_seconds={self.budget.max_elapsed_seconds:.1f}s "
                f"(elapsed={self.elapsed_ms / 1000:.1f}s)."
            )

    def consume_tool_call(self, tool_name: str = "tool", *, rows_scanned: int = 0) -> None:
        self.check_time()
        with self._lock:
            next_calls = self.tool_calls + 1
            next_rows = self.rows_scanned + max(0, int(rows_scanned))
            if next_calls > self.budget.max_tool_calls:
                raise BudgetExceededError(
                    f"Run exceeded max_tool_calls={self.budget.max_tool_calls} on {tool_name!r}."
                )
            if next_rows > self.budget.max_rows_scanned:
                raise BudgetExceededError(
                    f"Run exceeded max_rows_scanned={self.budget.max_rows_scanned:,} "
                    f"(attempted={next_rows:,} on {tool_name!r})."
                )
            self.tool_calls = next_calls
            self.rows_scanned = next_rows

    def record_rows_scanned(self, rows_scanned: int, *, tool_name: str = "tool") -> None:
        self.check_time()
        with self._lock:
            next_rows = self.rows_scanned + max(0, int(rows_scanned))
            if next_rows > self.budget.max_rows_scanned:
                raise BudgetExceededError(
                    f"Run exceeded max_rows_scanned={self.budget.max_rows_scanned:,} "
                    f"(total={next_rows:,} after {tool_name!r})."
                )
            self.rows_scanned = next_rows

    def consume_llm_call(self, stage: str = "llm") -> None:
        self.check_time()
        with self._lock:
            next_calls = self.llm_calls + 1
            if next_calls > self.budget.max_llm_calls:
                raise BudgetExceededError(
                    f"Run exceeded max_llm_calls={self.budget.max_llm_calls} at stage {stage!r}."
                )
            self.llm_calls = next_calls

    def consume_tokens(self, tokens: int, stage: str = "llm") -> None:
        self.check_time()
        with self._lock:
            next_tokens = self.tokens_used + max(0, int(tokens))
            if next_tokens > self.budget.max_tokens:
                raise BudgetExceededError(
                    f"Run exceeded max_tokens={self.budget.max_tokens:,} "
                    f"(used={next_tokens:,} at stage {stage!r})."
                )
            self.tokens_used = next_tokens

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "limits": asdict(self.budget),
                "usage": {
                    "tool_calls": self.tool_calls,
                    "llm_calls": self.llm_calls,
                    "tokens_used": self.tokens_used,
                    "rows_scanned": self.rows_scanned,
                    "elapsed_ms": round(self.elapsed_ms, 1),
                },
            }
