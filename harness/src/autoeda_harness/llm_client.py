"""Thin OpenAI-compatible LLM client wrapper (Ollama direct or LiteLLM proxy)."""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any

from openai import OpenAI

from .config import HarnessSettings, get_settings, resolve_user_api_key
from .gateway import AIGateway, estimate_tokens
from .tracing import AuditCollector

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LLMResponse:
    content: str
    model: str
    route: str
    tokens_in: int
    tokens_out: int
    used_fallback: bool = False


def _is_retryable_external_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(tok in msg for tok in ("429", "rate limit", "ratelimit", "quota", "timeout", "503", "502", "connection"))


class LLMClient:
    """Synchronous + async-semaphore-guarded LLM client with role routing & fallback."""

    def __init__(
        self,
        settings: HarnessSettings | None = None,
        *,
        gateway: AIGateway | None = None,
        audit: AuditCollector | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.gateway = gateway
        self.audit = audit
        self._semaphore = asyncio.Semaphore(self.settings.llm_max_concurrency)

    def _build_client(self, user_id: str | None = None) -> tuple[OpenAI, dict[str, str]]:
        api_key = resolve_user_api_key(
            user_id,
            self.settings.llm_api_key,
            use_user_keys=self.settings.use_litellm_user_keys,
        )
        extra_headers: dict[str, str] = {}
        if user_id:
            extra_headers["X-User-Id"] = user_id
        client = OpenAI(
            base_url=self.settings.llm_base_url,
            api_key=api_key,
            timeout=self.settings.llm_timeout_seconds,
        )
        return client, extra_headers

    def _resolve_model(self, model: str | None, role: str | None) -> str:
        if model:
            return model
        return self.settings.model_for_role(role)

    def _invoke_once(
        self,
        messages: list[dict[str, str]],
        *,
        target_model: str,
        temperature: float,
        response_format: dict[str, Any] | None,
        user_id: str | None,
        metadata: dict[str, Any] | None,
    ) -> tuple[str, str, str, int, int, int, float]:
        route = "internal"
        effective_messages = messages
        pii_masked = 0
        if self.gateway is not None:
            decision = self.gateway.inspect(messages, model=target_model, user_id=user_id)
            target_model = decision.model
            route = decision.route
            effective_messages = decision.messages
            pii_masked = decision.pii_masked_count

        client, extra_headers = self._build_client(user_id=user_id)
        kwargs: dict[str, Any] = {
            "model": target_model,
            "messages": effective_messages,
            "temperature": temperature,
        }
        if response_format is not None:
            kwargs["response_format"] = response_format
        if extra_headers:
            kwargs["extra_headers"] = extra_headers
        if metadata:
            # LiteLLM reads extra_body.metadata; harmlessly ignored by Ollama if unsupported.
            kwargs["extra_body"] = {"metadata": metadata}

        t0 = time.perf_counter()
        resp = client.chat.completions.create(**kwargs)
        elapsed_ms = (time.perf_counter() - t0) * 1000
        content = resp.choices[0].message.content or ""
        tok_in = sum(estimate_tokens(m.get("content", "")) for m in effective_messages)
        tok_out = estimate_tokens(content)
        return content, target_model, route, tok_in, tok_out, pii_masked, elapsed_ms

    def chat_with_meta(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        role: str | None = None,
        temperature: float = 0.0,
        response_format: dict[str, Any] | None = None,
        user_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> LLMResponse:
        target_model = self._resolve_model(model, role)
        used_fallback = False
        # Support test doubles that override chat() directly instead of _build_client()
        if type(self).chat is not LLMClient.chat and type(self).chat_with_meta is LLMClient.chat_with_meta:
            content = self.chat(
                messages,
                model=target_model,
                role=role,
                temperature=temperature,
                response_format=response_format,
                user_id=user_id,
                metadata=metadata,
            )
            tok_in = sum(estimate_tokens(m.get("content", "")) for m in messages)
            tok_out = estimate_tokens(content)
            return LLMResponse(
                content=content,
                model=target_model,
                route=self.gateway.classify_route(target_model) if self.gateway else "internal",
                tokens_in=tok_in,
                tokens_out=tok_out,
                used_fallback=False,
            )
        try:
            content, used_model, route, tok_in, tok_out, pii_masked, elapsed_ms = self._invoke_once(
                messages,
                target_model=target_model,
                temperature=temperature,
                response_format=response_format,
                user_id=user_id,
                metadata=metadata,
            )
        except Exception as exc:
            fallback_model = self.settings.llm_fallback_model
            is_external = (
                self.gateway.classify_route(target_model) == "external"
                if self.gateway is not None
                else target_model in self.settings.llm_external_models
            )
            if fallback_model and fallback_model != target_model and is_external and _is_retryable_external_error(exc):
                logger.warning(
                    "External model %s failed (%s); falling back to in-house model %s",
                    target_model,
                    exc,
                    fallback_model,
                )
                used_fallback = True
                content, used_model, route, tok_in, tok_out, pii_masked, elapsed_ms = self._invoke_once(
                    messages,
                    target_model=fallback_model,
                    temperature=temperature,
                    response_format=response_format,
                    user_id=user_id,
                    metadata={**(metadata or {}), "fallback_from": target_model},
                )
            else:
                raise

        if self.audit is not None:
            self.audit.record(
                kind="llm_call",
                name=used_model,
                user_id=user_id,
                session_id=(metadata or {}).get("session_id"),
                agent_name=(metadata or {}).get("stage") or role,
                route=route,
                elapsed_ms=elapsed_ms,
                tokens_in=tok_in,
                tokens_out=tok_out,
                metadata={"pii_masked_count": pii_masked, "used_fallback": used_fallback, **(metadata or {})},
            )
        return LLMResponse(
            content=content,
            model=used_model,
            route=route,
            tokens_in=tok_in,
            tokens_out=tok_out,
            used_fallback=used_fallback,
        )

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        role: str | None = None,
        temperature: float = 0.0,
        response_format: dict[str, Any] | None = None,
        user_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        return self.chat_with_meta(
            messages,
            model=model,
            role=role,
            temperature=temperature,
            response_format=response_format,
            user_id=user_id,
            metadata=metadata,
        ).content

    async def achat_with_meta(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        role: str | None = None,
        temperature: float = 0.0,
        response_format: dict[str, Any] | None = None,
        user_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> LLMResponse:
        async with self._semaphore:
            return await asyncio.to_thread(
                self.chat_with_meta,
                messages,
                model=model,
                role=role,
                temperature=temperature,
                response_format=response_format,
                user_id=user_id,
                metadata=metadata,
            )

    async def achat(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        role: str | None = None,
        temperature: float = 0.0,
        response_format: dict[str, Any] | None = None,
        user_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        res = await self.achat_with_meta(
            messages,
            model=model,
            role=role,
            temperature=temperature,
            response_format=response_format,
            user_id=user_id,
            metadata=metadata,
        )
        return res.content
