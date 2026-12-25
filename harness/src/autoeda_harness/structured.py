"""Guided decoding + JSON Schema / Pydantic validation with bounded retry."""
from __future__ import annotations

import json
import logging
from typing import Any, TypeVar

import jsonschema
from pydantic import BaseModel, ValidationError

from .llm_client import LLMClient

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


def _strip_code_fence(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return stripped


def call_structured(
    client: LLMClient,
    *,
    messages: list[dict[str, str]],
    json_schema: dict[str, Any],
    schema_name: str,
    model_cls: type[T] | None = None,
    max_retries: int = 2,
    role: str | None = None,
    user_id: str | None = None,
    session_id: str | None = None,
) -> tuple[dict[str, Any] | T, int]:
    """Call LLM with JSON Schema guided decoding and validate output.

    Returns (validated_payload, attempts_used).
    """
    response_format = {
        "type": "json_schema",
        "json_schema": {
            "name": schema_name,
            "strict": True,
            "schema": json_schema,
        },
    }
    convo = list(messages)
    last_error: str = "unknown error"

    for attempt in range(1, max_retries + 2):
        raw = client.chat(
            convo,
            role=role,
            temperature=0.0,
            response_format=response_format,
            user_id=user_id,
            metadata={"session_id": session_id, "schema_name": schema_name, "attempt": attempt},
        )
        cleaned = _strip_code_fence(raw)
        try:
            data = json.loads(cleaned)
            jsonschema.validate(instance=data, schema=json_schema)
            if model_cls is not None:
                return model_cls.model_validate(data), attempt
            return data, attempt
        except (json.JSONDecodeError, jsonschema.ValidationError, ValidationError) as exc:
            last_error = str(exc)
            logger.warning("structured output validation failed (attempt %d): %s", attempt, last_error)
            convo = convo + [
                {"role": "assistant", "content": raw},
                {
                    "role": "user",
                    "content": f"Output did not match schema. Error: {last_error[:400]}. Return ONLY valid JSON matching the schema.",
                },
            ]

    raise ValueError(f"Failed to obtain valid structured output for {schema_name} after {max_retries + 1} attempts: {last_error}")
