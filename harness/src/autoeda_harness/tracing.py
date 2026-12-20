"""Tracing decorator with optional Langfuse integration (no-op when disabled)."""
from __future__ import annotations

import functools
import inspect
import logging
import time
from typing import Any, Callable, TypeVar

from .config import get_settings

logger = logging.getLogger(__name__)
F = TypeVar("F", bound=Callable[..., Any])

_langfuse_client: Any = None
_langfuse_initialized = False


def _get_langfuse() -> Any:
    global _langfuse_client, _langfuse_initialized
    if _langfuse_initialized:
        return _langfuse_client
    _langfuse_initialized = True
    settings = get_settings()
    if not settings.langfuse_enabled or not settings.langfuse_public_key:
        return None
    try:
        from langfuse import Langfuse  # type: ignore

        _langfuse_client = Langfuse(
            host=settings.langfuse_host,
            public_key=settings.langfuse_public_key,
            secret_key=settings.langfuse_secret_key,
        )
    except Exception as exc:
        logger.warning("Langfuse unavailable, falling back to log-only tracing: %s", exc)
        _langfuse_client = None
    return _langfuse_client


def traced(span_name: str) -> Callable[[F], F]:
    """Decorator recording latency and optional Langfuse trace tagged with user_id/session_id."""

    def decorator(fn: F) -> F:
        if inspect.iscoroutinefunction(fn):
            @functools.wraps(fn)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                t0 = time.perf_counter()
                lf = _get_langfuse()
                user_id = kwargs.get("user_id")
                session_id = kwargs.get("session_id")
                trace = None
                if lf is not None:
                    trace = lf.trace(name=span_name, user_id=user_id, session_id=session_id)
                try:
                    result = await fn(*args, **kwargs)
                    return result
                finally:
                    elapsed_ms = (time.perf_counter() - t0) * 1000
                    logger.debug("trace %s completed in %.1f ms (user=%s, session=%s)", span_name, elapsed_ms, user_id, session_id)
                    if trace is not None:
                        trace.update(metadata={"elapsed_ms": round(elapsed_ms, 2)})

            return async_wrapper  # type: ignore[return-value]

        @functools.wraps(fn)
        def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
            t0 = time.perf_counter()
            lf = _get_langfuse()
            user_id = kwargs.get("user_id")
            session_id = kwargs.get("session_id")
            trace = None
            if lf is not None:
                trace = lf.trace(name=span_name, user_id=user_id, session_id=session_id)
            try:
                return fn(*args, **kwargs)
            finally:
                elapsed_ms = (time.perf_counter() - t0) * 1000
                logger.debug("trace %s completed in %.1f ms (user=%s, session=%s)", span_name, elapsed_ms, user_id, session_id)
                if trace is not None:
                    trace.update(metadata={"elapsed_ms": round(elapsed_ms, 2)})

        return sync_wrapper  # type: ignore[return-value]

    return decorator
