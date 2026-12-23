"""Connection and message rate limiter with optional Redis backend for multi-process support."""

import logging
import os
import time
from collections import defaultdict, deque
from typing import Optional

try:
    import redis.asyncio as redis
    REDIS_AVAILABLE = True
except ImportError:
    REDIS_AVAILABLE = False
    redis = None

logger = logging.getLogger("uvicorn.error")


class InMemoryRateLimiter:
    """In-process rate limiter (single worker only)."""
    def __init__(self, messages_per_minute: int, max_connections: int):
        self.messages_per_minute = messages_per_minute
        self.max_connections = max_connections
        self._messages: dict[str, deque[float]] = defaultdict(deque)
        self._connections: dict[str, int] = defaultdict(int)

    def acquire(self, identity: str) -> bool:
        if self._connections[identity] >= self.max_connections:
            return False
        self._connections[identity] += 1
        return True

    def release(self, identity: str) -> None:
        self._connections[identity] = max(0, self._connections[identity] - 1)

    def allow_message(self, identity: str) -> bool:
        now = time.monotonic()
        window = self._messages[identity]
        while window and now - window[0] >= 60:
            window.popleft()
        if len(window) >= self.messages_per_minute:
            return False
        window.append(now)
        return True


class RedisRateLimiter:
    """Redis-backed rate limiter for multi-worker deployments."""
    def __init__(self, messages_per_minute: int, max_connections: int, redis_url: str):
        self.messages_per_minute = messages_per_minute
        self.max_connections = max_connections
        self.redis_url = redis_url
        self._client: Optional[redis.Redis] = None
        self._lua_acquire = None
        self._lua_release = None
        self._lua_allow = None
        self._healthy = True

    async def _ensure_client(self) -> redis.Redis:
        if self._client is None:
            self._client = redis.from_url(self.redis_url, decode_responses=True, socket_connect_timeout=2.0, socket_timeout=2.0)
            # Lua script for atomic connection acquire
            self._lua_acquire = self._client.register_script("""
                local key = KEYS[1]
                local limit = tonumber(ARGV[1])
                local current = tonumber(redis.call('GET', key) or '0')
                if current >= limit then
                    return 0
                end
                redis.call('INCR', key)
                redis.call('EXPIRE', key, 3600)
                return 1
            """)
            # Lua script for atomic connection release
            self._lua_release = self._client.register_script("""
                local key = KEYS[1]
                local current = tonumber(redis.call('GET', key) or '0')
                if current > 0 then
                    redis.call('DECR', key)
                end
                return 1
            """)
            # Lua script for sliding window message rate limit
            self._lua_allow = self._client.register_script("""
                local key = KEYS[1]
                local limit = tonumber(ARGV[1])
                local now = tonumber(ARGV[2])
                local window_start = now - 60
                redis.call('ZREMRANGEBYSCORE', key, '-inf', window_start)
                local count = redis.call('ZCARD', key)
                if count >= limit then
                    return 0
                end
                redis.call('ZADD', key, now, now .. '-' .. math.random())
                redis.call('EXPIRE', key, 65)
                return 1
            """)
            # Test connection
            await self._client.ping()
        return self._client

    async def acquire(self, identity: str) -> bool:
        if not self._healthy:
            raise redis.ConnectionError("Redis rate limiter marked unhealthy")
        try:
            client = await self._ensure_client()
            key = f"ratelimit:conn:{identity}"
            result = await self._lua_acquire(keys=[key], args=[self.max_connections])
            return result == 1
        except (redis.ConnectionError, redis.TimeoutError) as e:
            self._healthy = False
            raise

    async def release(self, identity: str) -> None:
        if not self._healthy:
            return
        try:
            client = await self._ensure_client()
            key = f"ratelimit:conn:{identity}"
            await self._lua_release(keys=[key], args=[])
        except (redis.ConnectionError, redis.TimeoutError) as e:
            self._healthy = False
            raise

    async def allow_message(self, identity: str) -> bool:
        if not self._healthy:
            raise redis.ConnectionError("Redis rate limiter marked unhealthy")
        try:
            client = await self._ensure_client()
            key = f"ratelimit:msg:{identity}"
            now = time.time()
            result = await self._lua_allow(keys=[key], args=[self.messages_per_minute, now])
            return result == 1
        except (redis.ConnectionError, redis.TimeoutError) as e:
            self._healthy = False
            raise

    async def close(self) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None


class ConnectionRateLimiter:
    """
    Unified rate limiter that uses Redis when available and connected,
    and falls back to in-memory (development or when Redis unavailable).
    """
    def __init__(self, messages_per_minute: int, max_connections: int, redis_url: Optional[str] = None):
        self.messages_per_minute = messages_per_minute
        self.max_connections = max_connections
        self._redis_url = redis_url or os.getenv("REDIS_URL")
        # Start with in-memory; will try Redis on first async call if configured
        self._use_redis = REDIS_AVAILABLE and bool(self._redis_url) and os.getenv("ENVIRONMENT") != "development"
        self._impl: InMemoryRateLimiter | RedisRateLimiter | None = None
        self._redis_failed = False

    def _get_impl(self) -> InMemoryRateLimiter | RedisRateLimiter:
        if self._impl is None:
            # Always start with in-memory for synchronous operations
            # Redis will be attempted on first async call if configured
            self._impl = InMemoryRateLimiter(self.messages_per_minute, self.max_connections)
        return self._impl
    
    async def _ensure_redis_impl(self) -> InMemoryRateLimiter | RedisRateLimiter:
        """Try to use Redis for async operations, fall back to in-memory on failure."""
        impl = self._get_impl()
        if isinstance(impl, RedisRateLimiter):
            if impl._healthy:
                return impl
            else:
                # Redis was marked unhealthy, fall back
                logger.warning("Redis rate limiter unhealthy, falling back to in-memory")
                self._redis_failed = True
                self._impl = InMemoryRateLimiter(self.messages_per_minute, self.max_connections)
                return self._impl
        # If we wanted Redis but got in-memory, try to initialize Redis once
        if self._use_redis and not self._redis_failed:
            try:
                self._impl = RedisRateLimiter(self.messages_per_minute, self.max_connections, self._redis_url)
                # Test connection
                await self._impl._ensure_client()
                return self._impl
            except (redis.ConnectionError, redis.TimeoutError, Exception) as e:
                logger.warning(f"Redis rate limiter unavailable, using in-memory: {e}")
                self._redis_failed = True
                self._impl = InMemoryRateLimiter(self.messages_per_minute, self.max_connections)
        return self._impl

    # Synchronous methods for in-memory (backward compatibility)
    def acquire(self, identity: str) -> bool:
        impl = self._get_impl()
        if isinstance(impl, InMemoryRateLimiter):
            return impl.acquire(identity)
        # For Redis, we need async - schedule and return True optimistically
        # The actual check will happen on first message
        return True

    def release(self, identity: str) -> None:
        impl = self._get_impl()
        if isinstance(impl, InMemoryRateLimiter):
            impl.release(identity)
        # For Redis, fire and forget
        elif isinstance(impl, RedisRateLimiter):
            import asyncio
            try:
                loop = asyncio.get_event_loop()
                if loop.is_running():
                    loop.create_task(impl.release(identity))
            except RuntimeError:
                pass

    def allow_message(self, identity: str) -> bool:
        impl = self._get_impl()
        if isinstance(impl, InMemoryRateLimiter):
            return impl.allow_message(identity)
        # For Redis, we can't do async here - allow optimistically
        return True

    # Async methods for Redis backend
    async def acquire_async(self, identity: str) -> bool:
        impl = await self._ensure_redis_impl()
        if isinstance(impl, RedisRateLimiter):
            try:
                return await impl.acquire(identity)
            except (redis.ConnectionError, redis.TimeoutError):
                logger.warning("Redis connection failed during acquire, falling back to in-memory")
                self._redis_failed = True
                self._impl = InMemoryRateLimiter(self.messages_per_minute, self.max_connections)
                return self._impl.acquire(identity)
        return impl.acquire(identity)

    async def release_async(self, identity: str) -> None:
        impl = await self._ensure_redis_impl()
        if isinstance(impl, RedisRateLimiter):
            try:
                await impl.release(identity)
            except (redis.ConnectionError, redis.TimeoutError):
                logger.warning("Redis connection failed during release, falling back to in-memory")
                self._redis_failed = True
                self._impl = InMemoryRateLimiter(self.messages_per_minute, self.max_connections)
        else:
            impl.release(identity)

    async def allow_message_async(self, identity: str) -> bool:
        impl = await self._ensure_redis_impl()
        if isinstance(impl, RedisRateLimiter):
            try:
                return await impl.allow_message(identity)
            except (redis.ConnectionError, redis.TimeoutError):
                logger.warning("Redis connection failed during allow_message, falling back to in-memory")
                self._redis_failed = True
                self._impl = InMemoryRateLimiter(self.messages_per_minute, self.max_connections)
                return self._impl.allow_message(identity)
        return impl.allow_message(identity)

    async def close(self) -> None:
        if isinstance(self._impl, RedisRateLimiter):
            await self._impl.close()
