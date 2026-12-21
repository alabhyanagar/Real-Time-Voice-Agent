"""File-backed local state store (SQLite) for memory and quota.

When Redis is not configured the app previously kept conversation memory
and daily quota counters in process memory, so a restart silently forgot
the conversation and reset quota while RAG documents (on disk) survived.
This store implements the small async Redis subset the memory window and
quota manager use, persisted in one SQLite file. It is a single-process
local store, not a Redis replacement for multi-worker deployments.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from backend.core.config import settings


class SqliteStateStore:
    """Async Redis-subset backed by a local SQLite database file."""

    def __init__(self, path: str | None = None):
        self.path = Path(path or settings.LOCAL_STATE_DB_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS state ("
            "key TEXT PRIMARY KEY, kind TEXT NOT NULL, value TEXT NOT NULL, expires_at REAL)"
        )
        self._conn.commit()

    # -- internals ------------------------------------------------------
    def _load(self, key: str) -> tuple[str, Any] | None:
        row = self._conn.execute(
            "SELECT kind, value, expires_at FROM state WHERE key = ?", (key,)
        ).fetchone()
        if row is None:
            return None
        kind, raw, expires_at = row
        if expires_at is not None and expires_at <= time.time():
            self._conn.execute("DELETE FROM state WHERE key = ?", (key,))
            self._conn.commit()
            return None
        return kind, json.loads(raw)

    def _save(self, key: str, kind: str, value: Any, *, keep_expiry: bool = True) -> None:
        expires_at = None
        if keep_expiry:
            row = self._conn.execute(
                "SELECT expires_at FROM state WHERE key = ?", (key,)
            ).fetchone()
            if row is not None:
                expires_at = row[0]
        self._conn.execute(
            "INSERT INTO state (key, kind, value, expires_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET kind=excluded.kind, value=excluded.value, "
            "expires_at=excluded.expires_at",
            (key, kind, json.dumps(value), expires_at),
        )
        self._conn.commit()

    # -- string / counter ----------------------------------------------
    async def set(self, key: str, value: str, ex: int | None = None):
        with self._lock:
            self._save(key, "string", value, keep_expiry=False)
            if ex:
                await self.expire(key, ex)

    async def get(self, key: str):
        with self._lock:
            loaded = self._load(key)
            return loaded[1] if loaded else None

    async def incrbyfloat(self, key: str, amount: float) -> float:
        with self._lock:
            loaded = self._load(key)
            current = float(loaded[1]) if loaded else 0.0
            current += float(amount)
            if current < 0:
                current = 0.0
            self._save(key, "string", current)
            return current

    async def incr(self, key: str) -> int:
        return int(await self.incrbyfloat(key, 1))

    async def decr(self, key: str) -> int:
        return int(await self.incrbyfloat(key, -1))

    # -- list ------------------------------------------------------------
    async def rpush(self, key: str, value: str):
        with self._lock:
            loaded = self._load(key)
            values = list(loaded[1]) if loaded else []
            values.append(value)
            self._save(key, "list", values)

    async def lrange(self, key: str, start: int, end: int):
        with self._lock:
            loaded = self._load(key)
            values = list(loaded[1]) if loaded else []
            return values[start:] if end == -1 else values[start : end + 1]

    # -- hash ------------------------------------------------------------
    async def hset(self, key: str, mapping: dict[str, str]):
        with self._lock:
            loaded = self._load(key)
            values = dict(loaded[1]) if loaded else {}
            values.update(mapping)
            self._save(key, "hash", values)

    async def hgetall(self, key: str):
        with self._lock:
            loaded = self._load(key)
            return dict(loaded[1]) if loaded else {}

    # -- set -------------------------------------------------------------
    async def sadd(self, key: str, value: str):
        with self._lock:
            loaded = self._load(key)
            values = set(loaded[1]) if loaded else set()
            values.add(value)
            self._save(key, "set", sorted(values))

    async def smembers(self, key: str):
        with self._lock:
            loaded = self._load(key)
            return set(loaded[1]) if loaded else set()

    async def srem(self, key: str, value: str):
        with self._lock:
            loaded = self._load(key)
            values = set(loaded[1]) if loaded else set()
            values.discard(value)
            self._save(key, "set", sorted(values))

    # -- generic ---------------------------------------------------------
    async def expire(self, key: str, seconds: int):
        with self._lock:
            self._conn.execute(
                "UPDATE state SET expires_at = ? WHERE key = ?",
                (time.time() + seconds, key),
            )
            self._conn.commit()

    async def delete(self, *keys: str):
        with self._lock:
            self._conn.executemany(
                "DELETE FROM state WHERE key = ?", [(key,) for key in keys]
            )
            self._conn.commit()

    async def exists(self, key: str) -> bool:
        with self._lock:
            return self._load(key) is not None

    def close(self) -> None:
        with self._lock:
            self._conn.close()


_default_store: SqliteStateStore | None = None


def get_local_state_store() -> SqliteStateStore:
    """Process-wide local state store (memory + quota share one file)."""
    global _default_store
    if _default_store is None:
        _default_store = SqliteStateStore()
    return _default_store
