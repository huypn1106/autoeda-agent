"""AI Gateway guardrails for LLM calls: routing (internal/external), PII masking, prompt-injection check, quota."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+84|0)(?:[\s.-]?\d){8,10}(?!\d)")
_VN_ID_RE = re.compile(r"(?<!\d)\d{12}(?!\d)")

_INJECTION_PATTERNS = (
    re.compile(r"ignore\s+(?:all\s+)?previous\s+instructions", re.IGNORECASE),
    re.compile(r"disregard\s+(?:all\s+)?(?:system|prior)\s+instructions", re.IGNORECASE),
    re.compile(r"reveal\s+(?:the\s+)?system\s+prompt", re.IGNORECASE),
    re.compile(r"bỏ\s+qua\s+(?:mọi|tất\s+cả)\s+(?:hướng\s+dẫn|chỉ\s+dẫn)", re.IGNORECASE),
    re.compile(r"tiết\s+lộ\s+system\s+prompt", re.IGNORECASE),
)


class GatewayBlockedError(RuntimeError):
    """Raised when the AI Gateway rejects a request due to prompt injection or quota."""


@dataclass(frozen=True)
class GatewayConfig:
    internal_models: frozenset[str] = field(
        default_factory=lambda: frozenset({"qwen-local", "qwen2.5-coder:latest"})
    )
    external_models: frozenset[str] = field(default_factory=frozenset)
    mask_pii_for_external: bool = True
    block_prompt_injection: bool = True
    max_calls_per_user: int | None = None


@dataclass(frozen=True)
class GatewayDecision:
    model: str
    route: str  # "internal" | "external"
    messages: list[dict[str, str]]
    pii_masked_count: int = 0
    injection_hits: tuple[str, ...] = ()


def contains_pii(text: str) -> bool:
    """Return True if text matches common PII patterns (email, VN phone, 12-digit ID)."""
    return bool(_EMAIL_RE.search(text) or _VN_ID_RE.search(text) or _PHONE_RE.search(text))


def mask_pii(text: str) -> tuple[str, int]:
    """Redact common PII patterns (email, VN phone numbers, 12-digit citizen IDs)."""
    count = 0

    def _sub(label: str):
        def _repl(_: re.Match[str]) -> str:
            nonlocal count
            count += 1
            return f"[REDACTED_{label}]"

        return _repl

    out = _EMAIL_RE.sub(_sub("EMAIL"), text)
    out = _VN_ID_RE.sub(_sub("ID"), out)
    out = _PHONE_RE.sub(_sub("PHONE"), out)
    return out, count


def check_prompt_injection(text: str) -> list[str]:
    """Detect common prompt-injection phrases in user-supplied messages."""
    hits: list[str] = []
    for pat in _INJECTION_PATTERNS:
        m = pat.search(text)
        if m:
            hits.append(m.group(0))
    return hits


def estimate_tokens(text: str) -> int:
    """Fast heuristic token estimator (~4 chars/token) used for local cost/quota accounting."""
    return max(1, (len(text) + 3) // 4) if text else 0


class AIGateway:
    """Lightweight in-process AI Gateway enforcing routing, PII masking, injection guard, and quota."""

    def __init__(self, config: GatewayConfig | None = None) -> None:
        self.config = config or GatewayConfig()
        self._user_calls: dict[str, int] = {}

    @classmethod
    def from_settings(cls, settings: Any) -> "AIGateway":
        internal = frozenset(getattr(settings, "llm_internal_models", ())) or frozenset(
            {"qwen-local", "qwen2.5-coder:latest"}
        )
        external = frozenset(getattr(settings, "llm_external_models", ()))
        return cls(GatewayConfig(internal_models=internal, external_models=external))

    def classify_route(self, model: str) -> str:
        if model in self.config.external_models:
            return "external"
        if model in self.config.internal_models:
            return "internal"
        # Unknown non-local names are conservatively treated as external
        return "internal" if ("local" in model.lower() or "qwen" in model.lower() or "ollama" in model.lower()) else "external"

    def inspect(
        self,
        messages: list[dict[str, str]],
        *,
        model: str,
        user_id: str | None = None,
    ) -> GatewayDecision:
        route = self.classify_route(model)

        uid = user_id or "anonymous"
        if self.config.max_calls_per_user is not None:
            if self._user_calls.get(uid, 0) >= self.config.max_calls_per_user:
                raise GatewayBlockedError(
                    f"AI Gateway quota exceeded for user {uid!r} (limit={self.config.max_calls_per_user})."
                )

        injection_hits: list[str] = []
        masked_total = 0
        out_messages: list[dict[str, str]] = []
        for msg in messages:
            role = msg.get("role", "user")
            content = str(msg.get("content", ""))
            if role == "user":
                hits = check_prompt_injection(content)
                if hits:
                    injection_hits.extend(hits)
            if route == "external" and self.config.mask_pii_for_external:
                content, n = mask_pii(content)
                masked_total += n
            out_messages.append({"role": role, "content": content})

        if self.config.block_prompt_injection and injection_hits:
            raise GatewayBlockedError(
                f"AI Gateway blocked prompt-injection pattern(s): {injection_hits}"
            )

        self._user_calls[uid] = self._user_calls.get(uid, 0) + 1
        return GatewayDecision(
            model=model,
            route=route,
            messages=out_messages,
            pii_masked_count=masked_total,
            injection_hits=tuple(injection_hits),
        )

    def usage_snapshot(self) -> dict[str, Any]:
        return {"calls_by_user": dict(self._user_calls)}
