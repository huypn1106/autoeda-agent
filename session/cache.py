"""Result cache with Redis primary and in-memory TTL fallback."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import time
from typing import Any


def make_result_cache_key(
    dataset_ref: dict[str, Any],
    analysis_type: str,
    params: dict[str, Any],
    filters: list[dict[str, Any]] | None = None,
    partitions: list[str] | None = None,
) -> str:
    payload = {
        "dataset_ref": dataset_ref,
        "analysis": analysis_type,
        "params": params,
        "filters": sorted(filters or [], key=lambda f: json.dumps(f, sort_keys=True)),
        "partitions": partitions or [],
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return "autoeda:finding:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


class ResultCache:
    """Caches Finding objects in Redis (or local dict if Redis is not running)."""

    def __init__(self, redis_url: str | None = None, ttl_seconds: int = 3600) -> None:
        self.redis_url = redis_url or os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0")
        self.ttl_seconds = ttl_seconds
        self._redis: Any = None
        self._redis_checked = False
        self._memory: dict[str, tuple[float, dict[str, Any]]] = {}

    def _get_redis(self) -> Any:
        if self._redis_checked:
            return self._redis
        self._redis_checked = True
        try:
            import redis

            client = redis.Redis.from_url(self.redis_url, socket_connect_timeout=1, socket_timeout=1)
            client.ping()
            self._redis = client
        except Exception:
            self._redis = None
        return self._redis

    def get(self, key: str) -> dict[str, Any] | None:
        r = self._get_redis()
        if r is not None:
            raw = r.get(key)
            if raw:
                return json.loads(raw)
            return None
        item = self._memory.get(key)
        if not item:
            return None
        exp, val = item
        if time.time() > exp:
            self._memory.pop(key, None)
            return None
        return copy.deepcopy(val)

    def set(self, key: str, finding: dict[str, Any]) -> None:
        r = self._get_redis()
        if r is not None:
            r.setex(key, self.ttl_seconds, json.dumps(finding))
            return
        self._memory[key] = (time.time() + self.ttl_seconds, copy.deepcopy(finding))
