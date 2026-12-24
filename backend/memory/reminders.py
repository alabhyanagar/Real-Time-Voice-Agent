"""Durable reminders: SQLite in the local state DB, per user+tenant.

A reminder fires only while the app is open (the orchestrator polls and
speaks it); if the app was closed at the due time it is claimed and shown
as overdue on next connect. No OS notification is claimed.
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from backend.core.config import settings

_WORD_NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4,
                 "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
                 "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30,
                 "forty": 40, "forty-five": 45, "sixty": 60, "half": 0.5}
_WEEKDAYS = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
             "friday": 4, "saturday": 5, "sunday": 6}


def user_zone() -> tuple[ZoneInfo, str]:
    name = getattr(settings, "USER_TIMEZONE", "Asia/Kolkata") or "Asia/Kolkata"
    try:
        return ZoneInfo(name), name
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("Asia/Kolkata"), "Asia/Kolkata"


def _clock(text: str) -> tuple[int, int] | None:
    m = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", text)
    if m:
        hour = int(m.group(1)) % 12 + (12 if m.group(3) == "pm" else 0)
        return hour, int(m.group(2) or 0)
    m = re.search(r"\b(\d{1,2}):(\d{2})\b", text)
    if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
        return int(m.group(1)), int(m.group(2))
    if re.search(r"\bnoon\b", text):
        return 12, 0
    if re.search(r"\bmidnight\b", text):
        return 0, 0
    return None


def parse_reminder_time(when: str, now: datetime | None = None) -> datetime:
    """Parse 'in 30 minutes', 'tomorrow 10am', 'at 6pm', ISO, etc.

    Naive times are the user's timezone (Asia/Kolkata by default). A bare
    clock time already past today means tomorrow; explicit 'today' in the
    past is an error rather than a silent reschedule.
    """
    zone, _name = user_zone()
    now = now.astimezone(zone) if now else datetime.now(zone)
    text = re.sub(r"\s+", " ", str(when or "")).strip().lower()
    if not text:
        raise ValueError("When should I remind you? Say e.g. 'in 30 minutes', 'at 6 pm', or 'tomorrow at 10 am'.")
    # ISO-8601 first.
    iso = re.search(r"\d{4}-\d{2}-\d{2}(?:[t ]\d{2}:\d{2}(?::\d{2})?(?:z|[+-]\d{2}:?\d{2})?)?", text)
    if iso:
        raw = iso.group(0).replace("z", "+00:00")
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            parsed = None
        if parsed is not None:
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=zone)
            if parsed <= now:
                raise ValueError("That time is already past; give a future time.")
            return parsed.astimezone(zone)
    # Relative: in 30 minutes / in two hours / in 1 day
    m = re.search(r"\bin\s+(\d+(?:\.\d+)?|[a-z-]+)\s*(seconds?|secs?|minutes?|mins?|hours?|hrs?|days?)\b", text)
    if m:
        amount = float(m.group(1)) if m.group(1)[0].isdigit() else _WORD_NUMBERS.get(m.group(1))
        if amount:
            unit = m.group(2)
            delta = (timedelta(seconds=amount) if unit.startswith(("sec",))
                     else timedelta(minutes=amount) if unit.startswith(("min",))
                     else timedelta(hours=amount) if unit.startswith(("hour", "hr"))
                     else timedelta(days=amount))
            return now + delta
    if "half an hour" in text:
        return now + timedelta(minutes=30)
    clock = _clock(text)
    day = None
    explicit_today = False
    if "day after tomorrow" in text:
        day = now.date() + timedelta(days=2)
    elif "tomorrow" in text:
        day = now.date() + timedelta(days=1)
    elif "today" in text or "tonight" in text:
        day, explicit_today = now.date(), True
    else:
        for name, weekday in _WEEKDAYS.items():
            if re.search(rf"\b(?:next\s+)?{name}\b", text):
                ahead = (weekday - now.weekday()) % 7
                if ahead == 0 or "next" in text:
                    ahead = ahead or 7
                    if "next" in text and ahead < 7 and (weekday - now.weekday()) % 7 != 0:
                        pass
                day = now.date() + timedelta(days=ahead)
                break
    if clock is None and day is None:
        raise ValueError("I could not understand that time. Say e.g. 'in 30 minutes', 'at 6 pm', or 'tomorrow at 10 am'.")
    hour, minute = clock or (9, 0)  # date-only reminder: 9 am that day
    due = datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone) if day else \
        datetime(now.year, now.month, now.day, hour, minute, tzinfo=zone)
    if due <= now:
        if explicit_today or day is not None:
            raise ValueError("That time is already past; give a future time.")
        due += timedelta(days=1)  # bare 'at 6 pm' after 6 pm = tomorrow
    return due


def format_due(due_at: float) -> str:
    zone, name = user_zone()
    due = datetime.fromtimestamp(due_at, zone)
    today = datetime.now(zone).date()
    label = "today" if due.date() == today else "tomorrow" if due.date() == today + timedelta(days=1) \
        else due.strftime("%A %d %B")
    return f"{label} at {due:%I:%M %p} {name}".replace(" 0", " ")


class ReminderStore:
    def __init__(self, path: str | None = None):
        self.path = Path(path or settings.LOCAL_STATE_DB_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS reminders ("
            "id TEXT PRIMARY KEY, owner TEXT NOT NULL, text TEXT NOT NULL,"
            "due_at REAL NOT NULL, status TEXT NOT NULL DEFAULT 'pending',"
            "created_at REAL NOT NULL, fired_at REAL)")
        self._conn.commit()

    @staticmethod
    def _owner(user_id: str, tenant_id: str = "") -> str:
        return hashlib.sha256(f"{tenant_id or user_id}\x00{user_id}".encode()).hexdigest()

    @staticmethod
    def _row(row) -> dict:
        return {"id": row[0], "text": row[1], "due_at": row[2],
                "due": format_due(row[2]), "status": row[3]}

    def create(self, user_id: str, tenant_id: str, text: str, when: str,
               now: datetime | None = None) -> dict:
        text = re.sub(r"\s+", " ", str(text or "")).strip(" .!?")
        if not text:
            return {"created": False, "error": "What should I remind you about?"}
        try:
            due = parse_reminder_time(when, now=now)
        except ValueError as exc:
            return {"created": False, "error": str(exc)}
        rid = uuid.uuid4().hex[:8]
        with self._lock:
            self._conn.execute(
                "INSERT INTO reminders VALUES (?,?,?,?, 'pending', ?, NULL)",
                (rid, self._owner(user_id, tenant_id), text[:300], due.timestamp(), time.time()))
            self._conn.commit()
        return {"created": True, "id": rid, "text": text[:300],
                "due_at": due.timestamp(), "due": format_due(due.timestamp()),
                "message": f"Reminder set for {format_due(due.timestamp())}: {text[:300]}. "
                           "It will be spoken here if the app is open; if the app is closed, "
                           "it will be shown as overdue when you next open it."}

    def list_reminders(self, user_id: str, tenant_id: str = "",
                       include_fired: bool = False) -> list[dict]:
        statuses = "('pending','fired')" if include_fired else "('pending')"
        with self._lock:
            rows = self._conn.execute(
                f"SELECT id, text, due_at, status FROM reminders WHERE owner=? "
                f"AND status IN {statuses} ORDER BY due_at",
                (self._owner(user_id, tenant_id),)).fetchall()
        return [self._row(r) for r in rows]

    def cancel(self, user_id: str, tenant_id: str, query: str) -> dict:
        query = re.sub(r"\s+", " ", str(query or "")).strip().lower()
        pending = self.list_reminders(user_id, tenant_id)
        matches = [r for r in pending if r["id"] == query or query in r["text"].lower()] \
            if query else []
        if not matches and query in {"that", "it", "the reminder", "last", "latest"} and pending:
            matches = pending[-1:]
        if not matches:
            return {"cancelled": [], "message": f"No pending reminder matches '{query}'."}
        if len(matches) > 1 and not any(r["id"] == query for r in matches):
            return {"cancelled": [], "ambiguous": [r["text"] for r in matches],
                    "message": "Several reminders match; ask which one: " +
                               "; ".join(f"{r['text']} ({r['due']})" for r in matches)}
        target = matches[0]
        with self._lock:
            self._conn.execute(
                "UPDATE reminders SET status='cancelled' WHERE id=? AND owner=? AND status='pending'",
                (target["id"], self._owner(user_id, tenant_id)))
            self._conn.commit()
        return {"cancelled": [target],
                "message": f"Cancelled reminder: {target['text']} ({target['due']})."}

    def claim_due(self, user_id: str, tenant_id: str = "",
                  now: float | None = None) -> list[dict]:
        """Atomically mark due reminders fired and return them (once only)."""
        now = time.time() if now is None else now
        owner = self._owner(user_id, tenant_id)
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, text, due_at, status FROM reminders WHERE owner=? "
                "AND status='pending' AND due_at<=? ORDER BY due_at",
                (owner, now)).fetchall()
            for row in rows:
                self._conn.execute(
                    "UPDATE reminders SET status='fired', fired_at=? WHERE id=? AND status='pending'",
                    (now, row[0]))
            self._conn.commit()
        return [{**self._row(r), "status": "fired",
                 "overdue_seconds": max(0, int(now - r[2]))} for r in rows]


_default: ReminderStore | None = None


def get_reminder_store() -> ReminderStore:
    global _default
    if _default is None:
        _default = ReminderStore()
    return _default
