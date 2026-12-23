"""Per-user daily quota and rate enforcement for cost guardrails."""

from __future__ import annotations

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
    """Tracks and enforces turn, voice minute, and search quotas.

    Counters live in Redis when configured, otherwise in the durable
    local SQLite store (when ``durable=True``) so a restart does not
    reset the day's usage. Plain construction stays in-process, which
    keeps unit tests isolated.
    """

    def __init__(self, redis_client: Any = None, *, durable: bool = False, store: Any = None):
        self.redis = redis_client
        self._durable = durable
        self._store = store
        self._local_counts: dict[str, float] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _today_str() -> str:
        return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")

    def _get_client(self):
        """Return a Redis-like client (Redis or local SQLite), or None."""
        client = self.redis or getattr(runtime_resources, "redis", None)
        if client is not None:
            return client
        if self._store is not None:
            return self._store
        if self._durable and getattr(settings, "LOCAL_STATE_PERSISTENCE", True):
            try:
                from backend.core.local_state import get_local_state_store

                self._store = get_local_state_store()
                return self._store
            except Exception as exc:  # pragma: no cover - disk failure path
                logger.warning("Local quota store unavailable; using in-process counts: %s", exc)
        return None

    async def _increment(self, key: str, amount: float) -> float:
        client = self._get_client()
        if client is not None:
            try:
                if amount == 1:
                    current = await client.incr(key)
                else:
                    current = await client.incrbyfloat(key, amount)
                if float(current) == float(amount):
                    await client.expire(key, 86400 * 2)
                return float(current)
            except Exception as exc:
                logger.warning("Quota increment failed; using local fallback: %s", exc)
        with self._lock:
            value = max(0.0, self._local_counts.get(key, 0.0) + amount)
            self._local_counts[key] = value
            return value

    async def _peek(self, key: str) -> float:
        client = self._get_client()
        if client is not None:
            try:
                value = await client.get(key)
                return float(value) if value is not None else 0.0
            except Exception as exc:
                logger.warning("Quota read failed; using local fallback: %s", exc)
        with self._lock:
            return self._local_counts.get(key, 0.0)

    async def _check(self, key: str, amount: float, limit: float, message: str) -> tuple[bool, str]:
        current = await self._increment(key, amount)
        if current > limit:
            return False, message
        return True, ""

    @staticmethod
    def _turn_limit() -> int:
        daily = getattr(settings, "QUOTA_DAILY_TURNS", None)
        if isinstance(daily, int) and not isinstance(daily, bool):
            return daily
        legacy = getattr(settings, "QUOTA_MAX_TURNS_PER_DAY", 0)
        return int(legacy) if isinstance(legacy, (int, float)) else 0

    async def check_turn(self, user_id: str) -> tuple[bool, str]:
        """Check if user has remaining turns today and increment if allowed.

        A limit of 0 means unlimited (the local/dev default).
        """
        if not settings.QUOTA_ENABLED or not user_id:
            return True, ""
        limit = self._turn_limit()
        if limit <= 0:
            return True, ""
        key = f"quota:{user_id}:{self._today_str()}:turns"
        return await self._check(
            key, 1, limit,
            f"Daily turn limit of {limit} turns reached. Please try again tomorrow.",
        )

    async def peek_turn(self, user_id: str) -> tuple[bool, str]:
        """Report whether a turn would be allowed, without counting it."""
        if not settings.QUOTA_ENABLED or not user_id:
            return True, ""
        limit = self._turn_limit()
        if limit <= 0:
            return True, ""
        key = f"quota:{user_id}:{self._today_str()}:turns"
        if await self._peek(key) >= limit:
            return False, f"Daily turn limit of {limit} turns reached. Please try again tomorrow."
        return True, ""

    async def refund_turn(self, user_id: str) -> None:
        """Give back one counted turn (failed/unconfigured turns are free)."""
        if not settings.QUOTA_ENABLED or not user_id:
            return
        key = f"quota:{user_id}:{self._today_str()}:turns"
        await self._increment(key, -1)

    async def check_search(self, user_id: str) -> tuple[bool, str]:
        """Check if user has remaining web searches today and increment if allowed."""
        if not settings.QUOTA_ENABLED or not user_id:
            return True, ""
        limit = settings.QUOTA_MAX_SEARCHES_PER_DAY
        if limit <= 0:
            return True, ""
        key = f"quota:{user_id}:{self._today_str()}:searches"
        return await self._check(
            key, 1, limit,
            f"Daily web search limit of {limit} queries reached. Please try again tomorrow.",
        )

    async def check_voice_duration(self, user_id: str, duration_seconds: float) -> tuple[bool, str]:
        """Check if user has remaining voice minutes today."""
        if not settings.QUOTA_ENABLED or not user_id or duration_seconds <= 0:
            return True, ""
        if settings.QUOTA_MAX_VOICE_MINUTES_PER_DAY <= 0:
            return True, ""
        key = f"quota:{user_id}:{self._today_str()}:voice_sec"
        limit_seconds = settings.QUOTA_MAX_VOICE_MINUTES_PER_DAY * 60.0
        return await self._check(
            key, duration_seconds, limit_seconds,
            f"Daily voice limit of {settings.QUOTA_MAX_VOICE_MINUTES_PER_DAY} minutes reached.",
        )


quota_manager = QuotaManager(durable=True)
