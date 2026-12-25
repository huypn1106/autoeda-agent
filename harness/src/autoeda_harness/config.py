"""Environment-backed configuration shared by harness and services."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def _parse_csv_set(raw: str | None) -> frozenset[str]:
    if not raw:
        return frozenset()
    return frozenset(item.strip() for item in raw.split(",") if item.strip())


@dataclass(frozen=True)
class HarnessSettings:
    llm_base_url: str = os.getenv("LLM_BASE_URL", "http://localhost:11434/v1")
    llm_model: str = os.getenv("LLM_MODEL", "qwen2.5-coder:latest")
    llm_api_key: str = os.getenv("LLM_API_KEY", "ollama")
    llm_timeout_seconds: float = float(os.getenv("LLM_TIMEOUT_SECONDS", "60"))
    llm_max_concurrency: int = int(os.getenv("LLM_MAX_CONCURRENCY", "2"))
    # Role-based model routing (falls back to llm_model when unset)
    llm_model_planner: str = os.getenv("LLM_MODEL_PLANNER", "")
    llm_model_writer: str = os.getenv("LLM_MODEL_WRITER", "")
    llm_model_router: str = os.getenv("LLM_MODEL_ROUTER", "")
    llm_model_verifier: str = os.getenv("LLM_MODEL_VERIFIER", "")
    llm_model_summarizer: str = os.getenv("LLM_MODEL_SUMMARIZER", "")
    # Hybrid gateway routing & fallback
    llm_fallback_model: str = os.getenv("LLM_FALLBACK_MODEL", "")
    llm_internal_models: frozenset[str] = _parse_csv_set(
        os.getenv("LLM_INTERNAL_MODELS", "qwen-local,qwen2.5-coder:latest")
    )
    llm_external_models: frozenset[str] = _parse_csv_set(os.getenv("LLM_EXTERNAL_MODELS", ""))
    llm_max_tokens_per_session: int = int(os.getenv("LLM_MAX_TOKENS_PER_SESSION", "200000"))
    use_litellm_user_keys: bool = os.getenv("USE_LITELLM_USER_KEYS", "false").lower() in ("1", "true", "yes")
    langfuse_enabled: bool = os.getenv("LANGFUSE_ENABLED", "false").lower() in ("1", "true", "yes")
    langfuse_host: str = os.getenv("LANGFUSE_HOST", "http://localhost:3000")
    langfuse_public_key: str = os.getenv("LANGFUSE_PUBLIC_KEY", "")
    langfuse_secret_key: str = os.getenv("LANGFUSE_SECRET_KEY", "")
    contracts_dir: Path = Path(__file__).resolve().parents[3] / "contracts"

    def model_for_role(self, role: str | None) -> str:
        if not role:
            return self.llm_model
        role_map = {
            "planner": self.llm_model_planner,
            "writer": self.llm_model_writer,
            "router": self.llm_model_router,
            "verifier": self.llm_model_verifier,
            "summarizer": self.llm_model_summarizer,
        }
        return role_map.get(role.lower()) or self.llm_model


USER_KEY_MAP = {
    "user_alice": os.getenv("LITELLM_KEY_ALICE", "sk-autoeda-alice"),
    "user_bob": os.getenv("LITELLM_KEY_BOB", "sk-autoeda-bob"),
}


def get_settings() -> HarnessSettings:
    return HarnessSettings()


def resolve_user_api_key(user_id: str | None, fallback: str, *, use_user_keys: bool = False) -> str:
    if use_user_keys and user_id and user_id in USER_KEY_MAP:
        return USER_KEY_MAP[user_id]
    return fallback
