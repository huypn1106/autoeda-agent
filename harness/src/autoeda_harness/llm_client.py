"""Thin OpenAI-compatible LLM client wrapper (Ollama direct or LiteLLM proxy)."""
from __future__ import annotations

import asyncio
from typing import Any

from openai import OpenAI

from .config import HarnessSettings, get_settings, resolve_user_api_key


class LLMClient:
    """Synchronous + async-semaphore-guarded LLM client."""

    def __init__(self, settings: HarnessSettings | None = None) -> None:
        self.settings = settings or get_settings()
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

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float = 0.0,
        response_format: dict[str, Any] | None = None,
        user_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        client, extra_headers = self._build_client(user_id=user_id)
        kwargs: dict[str, Any] = {
            "model": model or self.settings.llm_model,
            "messages": messages,
            "temperature": temperature,
        }
        if response_format is not None:
            kwargs["response_format"] = response_format
        if extra_headers:
            kwargs["extra_headers"] = extra_headers
        if metadata:
            # LiteLLM reads extra_body.metadata; harmlessly ignored by Ollama if unsupported.
            kwargs["extra_body"] = {"metadata": metadata}
        resp = client.chat.completions.create(**kwargs)
        return resp.choices[0].message.content or ""

    async def achat(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float = 0.0,
        response_format: dict[str, Any] | None = None,
        user_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        async with self._semaphore:
            return await asyncio.to_thread(
                self.chat,
                messages,
                model=model,
                temperature=temperature,
                response_format=response_format,
                user_id=user_id,
                metadata=metadata,
            )
