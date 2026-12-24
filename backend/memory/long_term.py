"""Durable long-term memory: explicit facts/preferences per user+tenant.

Separate from short-term conversation history (TTL window), knowledge-base
documents, workspace files, and Drive. Stored in the same local SQLite file
as other local state, so it survives restart without Redis. Only clear
first-person facts/preferences are auto-captured; secrets are rejected.
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from backend.core.config import settings

_SENSITIVE = re.compile(
    r"\b(password|passwd|api[ _-]?key|secret|otp|one[- ]time code|pin code|"
    r"credit card|debit card|cvv|bank account|ssn|social security|aadhaar|"
    r"private key|access token|auth token)\b", re.I)
_STOP = {"the", "a", "an", "is", "are", "my", "i", "me", "to", "of", "in",
         "that", "it", "and", "for", "you", "please", "remember", "forget"}

# (pattern, key-template, category) for conflict detection + auto-capture.
_PATTERNS: list[tuple[re.Pattern, str, str]] = [
    (re.compile(r"\bmy name is\s+(.+)", re.I), "name", "identity"),
    (re.compile(r"\bcall me\s+(.+)", re.I), "preferred_name", "identity"),
    (re.compile(r"\bi (?:live|stay) in\s+(.+)", re.I), "home_city", "identity"),
    (re.compile(r"\bi (?:work as|am) an?\s+(.+)", re.I), "occupation", "identity"),
    (re.compile(r"\bmy favou?rite\s+([\w ]+?)\s+is\s+(.+)", re.I), "favourite:{1}", "preference"),
    (re.compile(r"\bi (?:prefer|like|love|enjoy)\s+(.+)", re.I), "likes:{1}", "preference"),
    (re.compile(r"\bi (?:hate|dislike|don'?t like)\s+(.+)", re.I), "dislikes:{1}", "preference"),
    (re.compile(r"\bi(?:'m| am) allergic to\s+(.+)", re.I), "allergy:{1}", "health"),
    (re.compile(r"\bmy (dog|cat|pet)(?:'s name)? is\s+(.+)", re.I), "pet:{1}", "personal"),
    (re.compile(r"\bmy (wife|husband|partner|mother|father|mom|dad|sister|brother)(?:'s name)? is\s+(.+)", re.I), "family:{1}", "personal"),
    (re.compile(r"\bmy birthday is\s+(.+)", re.I), "birthday", "personal"),
    (re.compile(r"\bi speak\s+(.+)", re.I), "languages", "identity"),
]
_REMEMBER = re.compile(r"^\s*(?:please\s+)?remember(?:\s+that)?\s*[:,-]?\s*(.+)", re.I)


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip(" .!?\t\r\n")


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in _STOP and len(t) > 2}


def derive_key(text: str) -> str:
    for pattern, template, _cat in _PATTERNS:
        m = pattern.search(text)
        if m:
            key = template
            for i, group in enumerate(m.groups(), 1):
                key = key.replace("{%d}" % i, _clean(group).lower()[:40])
            # likes:<whole phrase> would never conflict; cap to first words
            if key.startswith(("likes:", "dislikes:", "allergy:")):
                key = ":".join(key.split(":")[:1]) + ":" + " ".join(key.split(":", 1)[1].split()[:3])
            return key
    return "fact:" + hashlib.sha256(_clean(text).lower().encode()).hexdigest()[:16]


def extract_auto_memories(utterance: str) -> list[str]:
    """Clear first-person facts/preferences stated by the user. Never invent."""
    text = _clean(utterance)
    if not text or _SENSITIVE.search(text):
        return []
    m = _REMEMBER.match(text)
    if m:
        fact = _clean(m.group(1))
        return [fact] if fact and not _SENSITIVE.search(fact) else []
    # Questions / requests are not statements about the user.
    if text.endswith("?") or re.match(r"(what|when|where|who|why|how|can|could|do|does|is|are|please|send|create|delete|find|search|read|list|show)\b", text, re.I):
        return []
    for pattern, _key, _cat in _PATTERNS:
        if pattern.search(text):
            # Store the user's own sentence, trimmed to the matched clause.
            return [text[:300]]
    return []


class LongTermMemoryStore:
    def __init__(self, path: str | None = None):
        self.path = Path(path or settings.LOCAL_STATE_DB_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS long_term_memories ("
            "id TEXT PRIMARY KEY, owner TEXT NOT NULL, mem_key TEXT NOT NULL,"
            "text TEXT NOT NULL, category TEXT NOT NULL, source TEXT NOT NULL,"
            "created_at REAL NOT NULL, updated_at REAL NOT NULL,"
            "UNIQUE(owner, mem_key))")
        self._conn.commit()

    @staticmethod
    def _owner(user_id: str, tenant_id: str = "") -> str:
        return hashlib.sha256(f"{tenant_id or user_id}\x00{user_id}".encode()).hexdigest()

    def remember(self, user_id: str, tenant_id: str, text: str,
                 category: str = "fact", source: str = "explicit") -> dict:
        text = _clean(text)[:500]
        if not text:
            return {"stored": False, "error": "Nothing to remember."}
        if _SENSITIVE.search(text):
            return {"stored": False, "error": "I won't store passwords, keys, codes, or other secrets in long-term memory."}
        owner, key, now = self._owner(user_id, tenant_id), derive_key(text), time.time()
        with self._lock:
            row = self._conn.execute(
                "SELECT id, text FROM long_term_memories WHERE owner=? AND mem_key=?",
                (owner, key)).fetchone()
            if row and _clean(row[1]).lower() == text.lower():
                return {"stored": True, "duplicate": True, "text": row[1],
                        "message": f"Already remembered: {row[1]}"}
            max_items = int(getattr(settings, "LONG_TERM_MEMORY_MAX_ITEMS", 200) or 200)
            count = self._conn.execute(
                "SELECT COUNT(*) FROM long_term_memories WHERE owner=?", (owner,)).fetchone()[0]
            if not row and count >= max_items:
                return {"stored": False, "error": f"Long-term memory is full ({max_items} items); forget something first."}
            replaced = row[1] if row else None
            self._conn.execute(
                "INSERT INTO long_term_memories VALUES (?,?,?,?,?,?,?,?) "
                "ON CONFLICT(owner, mem_key) DO UPDATE SET text=excluded.text,"
                "category=excluded.category, source=excluded.source, updated_at=excluded.updated_at",
                (row[0] if row else uuid.uuid4().hex, owner, key, text, category, source, now, now))
            self._conn.commit()
        result = {"stored": True, "text": text, "message": f"Remembered: {text}"}
        if replaced:
            result["replaced"] = replaced
            result["message"] = f"Updated memory: {text} (replaced: {replaced})"
        return result

    def list_memories(self, user_id: str, tenant_id: str = "") -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT text, category, source, updated_at FROM long_term_memories "
                "WHERE owner=? ORDER BY updated_at DESC",
                (self._owner(user_id, tenant_id),)).fetchall()
        return [{"text": r[0], "category": r[1], "source": r[2], "updated_at": r[3]} for r in rows]

    def forget(self, user_id: str, tenant_id: str, query: str) -> dict:
        query = _clean(query)
        memories = self.list_memories(user_id, tenant_id)
        if query.lower() in {"that", "it", "this"} and memories:
            targets = memories[:1]  # most recent
        else:
            q = _tokens(query)
            scored = []
            for mem in memories:
                overlap = len(q & _tokens(mem["text"]))
                if query.lower() in mem["text"].lower() or (q and overlap >= max(1, len(q) // 2)):
                    scored.append((overlap, mem))
            targets = [m for _s, m in sorted(scored, key=lambda x: -x[0])]
            # Only delete clear matches: exact substring, or single best.
            exact = [m for m in targets if query.lower() in m["text"].lower()]
            if exact:
                targets = exact
            elif len(targets) > 1 and scored[0][0] == scored[1][0]:
                return {"forgotten": [], "ambiguous": [m["text"] for m in targets],
                        "message": "Several memories match; ask which one: " + "; ".join(m["text"] for m in targets)}
            else:
                targets = targets[:1]
        if not targets:
            return {"forgotten": [], "message": f"No long-term memory matches '{query}'."}
        with self._lock:
            for mem in targets:
                self._conn.execute(
                    "DELETE FROM long_term_memories WHERE owner=? AND text=?",
                    (self._owner(user_id, tenant_id), mem["text"]))
            self._conn.commit()
        texts = [m["text"] for m in targets]
        return {"forgotten": texts, "message": "Forgot: " + "; ".join(texts)}

    def clear(self, user_id: str, tenant_id: str = "") -> int:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM long_term_memories WHERE owner=?", (self._owner(user_id, tenant_id),))
            self._conn.commit()
            return cur.rowcount

    def relevant(self, user_id: str, tenant_id: str, query: str,
                 max_chars: int | None = None) -> list[str]:
        """Relevance-selected memories for prompt injection, char-capped."""
        cap = max_chars or int(getattr(settings, "LONG_TERM_MEMORY_MAX_CHARS", 1200) or 1200)
        memories = self.list_memories(user_id, tenant_id)
        if not memories:
            return []
        q = _tokens(query)
        def score(mem: dict) -> float:
            overlap = len(q & _tokens(mem["text"]))
            base = 2.0 if mem["category"] in {"identity", "preference"} else 0.5
            return overlap * 3 + base
        ranked = sorted(memories, key=lambda m: (-score(m), -m["updated_at"]))
        chosen, used = [], 0
        for mem in ranked:
            if score(mem) <= 0.5 and chosen:
                continue
            if used + len(mem["text"]) + 2 > cap:
                continue
            chosen.append(mem["text"])
            used += len(mem["text"]) + 2
        return chosen


_default: LongTermMemoryStore | None = None


def get_long_term_memory() -> LongTermMemoryStore:
    global _default
    if _default is None:
        _default = LongTermMemoryStore()
    return _default
