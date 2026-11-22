"""Per-user daily quota and rate enforcement for cost guardrails."""

from __future__ import annotations

import asyncio
import datetime
import logging
import threading
from typing import Any

from backend.core.config import settings
from backend.core.lifecycle import runtime_resources

logger = logging.getLogger("uvicorn.error")


class QuotaExceededError(ValueError):
    """Raised when a user exceeds their daily allocation."""


class QuotaManager:
    """Tracks and enforces turn, voice minute, and search quotas."""

    def __init__(self, redis_client: Any = None):
        self.redis = redis_client
        self._local_counts: dict[str, float] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _today_str() -> str:
        return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")

    def _get_redis(self):
        return self.redis or getattr(runtime_resources, "redis", None)

    async def check_turn(self, user_id: str) -> tuple[bool, str]:
        """Check if user has remaining turns today and increment if allowed."""
        if not settings.QUOTA_ENABLED or not user_id:
            return True, ""
        key = f"quota:{user_id}:{self._today_str()}:turns"
        limit = settings.QUOTA_MAX_TURNS_PER_DAY
        client = self._get_redis()
        if client is not None:
            try:
                current = await client.incr(key)
                if current == 1:
                    await client.expire(key, 86400 * 2)
                if current > limit:
                    return False, f"Daily turn limit of {limit} turns reached. Please try again tomorrow."
                return True, ""
            except Exception as exc:
                logger.warning("Redis quota increment failed; using local fallback: %s", exc)

        with self._lock:
            val = self._local_counts.get(key, 0) + 1
            self._local_counts[key] = val
            if val > limit:
                return False, f"Daily turn limit of {limit} turns reached. Please try again tomorrow."
            return True, ""

    async def check_search(self, user_id: str) -> tuple[bool, str]:
        """Check if user has remaining web searches today and increment if allowed."""
        if not settings.QUOTA_ENABLED or not user_id:
            return True, ""
        key = f"quota:{user_id}:{self._today_str()}:searches"
        limit = settings.QUOTA_MAX_SEARCHES_PER_DAY
        client = self._get_redis()
        if client is not None:
            try:
                current = await client.incr(key)
                if current == 1:
                    await client.expire(key, 86400 * 2)
                if current > limit:
                    return False, f"Daily web search limit of {limit} queries reached. Please try again tomorrow."
                return True, ""
            except Exception as exc:
                logger.warning("Redis quota increment failed; using local fallback: %s", exc)

        with self._lock:
            val = self._local_counts.get(key, 0) + 1
            self._local_counts[key] = val
            if val > limit:
                return False, f"Daily web search limit of {limit} queries reached. Please try again tomorrow."
            return True, ""

    async def check_voice_duration(self, user_id: str, duration_seconds: float) -> tuple[bool, str]:
        """Check if user has remaining voice minutes today."""
        if not settings.QUOTA_ENABLED or not user_id or duration_seconds <= 0:
            return True, ""
        key = f"quota:{user_id}:{self._today_str()}:voice_sec"
        limit_seconds = settings.QUOTA_MAX_VOICE_MINUTES_PER_DAY * 60.0
        client = self._get_redis()
        if client is not None:
            try:
                current = await client.incrbyfloat(key, duration_seconds)
                if current == duration_seconds:
                    await client.expire(key, 86400 * 2)
                if current > limit_seconds:
                    return False, f"Daily voice limit of {settings.QUOTA_MAX_VOICE_MINUTES_PER_DAY} minutes reached."
                return True, ""
            except Exception as exc:
                logger.warning("Redis quota voice increment failed; using local fallback: %s", exc)

        with self._lock:
            val = self._local_counts.get(key, 0.0) + duration_seconds
            self._local_counts[key] = val
            if val > limit_seconds:
                return False, f"Daily voice limit of {settings.QUOTA_MAX_VOICE_MINUTES_PER_DAY} minutes reached."
            return True, ""


quota_manager = QuotaManager()
