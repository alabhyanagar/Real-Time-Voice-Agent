"""Reminders + daily briefing: parsing, durability, firing, honest sections."""
import asyncio
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from backend.memory.reminders import ReminderStore, parse_reminder_time
from backend.tools import reminder_tools
from backend.tools.registry import ToolRegistry, select_tool_names
from backend.tools.confirmation_summary import summarize_confirmation

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 24, 9, 0, tzinfo=IST)  # Thursday


def test_parse_times_ist():
    assert parse_reminder_time("in 30 minutes", now=NOW) == NOW + timedelta(minutes=30)
    assert parse_reminder_time("in two hours", now=NOW) == NOW + timedelta(hours=2)
    assert parse_reminder_time("tomorrow at 10 am", now=NOW) == datetime(2026, 12, 25, 10, 0, tzinfo=IST)
    assert parse_reminder_time("at 6 pm", now=NOW) == datetime(2026, 12, 24, 18, 0, tzinfo=IST)
    # Bare clock already past -> tomorrow; explicit today past -> error.
    assert parse_reminder_time("at 6 am", now=NOW) == datetime(2026, 12, 25, 6, 0, tzinfo=IST)
    with pytest.raises(ValueError):
        parse_reminder_time("today at 6 am", now=NOW)
    with pytest.raises(ValueError):
        parse_reminder_time("whenever", now=NOW)


def test_store_create_list_cancel_claim_once(tmp_path):
    store = ReminderStore(str(tmp_path / "state.sqlite3"))
    created = store.create("u1", "u1", "call Atharva", "in 30 minutes", now=NOW)
    assert created["created"] and "Asia/Kolkata" in created["due"]
    assert store.list_reminders("other", "other") == []  # owner isolation
    assert [r["text"] for r in store.list_reminders("u1", "u1")] == ["call Atharva"]
    # Not due yet, then due exactly once.
    assert store.claim_due("u1", "u1", now=created["due_at"] - 60) == []
    due = store.claim_due("u1", "u1", now=created["due_at"] + 3600)
    assert len(due) == 1 and due[0]["overdue_seconds"] == 3600
    assert store.claim_due("u1", "u1", now=created["due_at"] + 7200) == []
    # Cancel by text; ambiguous asks.
    store.create("u1", "u1", "pay rent", "tomorrow at 10 am", now=NOW)
    store.create("u1", "u1", "pay bill", "tomorrow at 11 am", now=NOW)
    assert store.cancel("u1", "u1", "pay")["ambiguous"]
    assert store.cancel("u1", "u1", "pay rent")["cancelled"]
    assert [r["text"] for r in store.list_reminders("u1", "u1")] == ["pay bill"]


class _FakeGoogle:
    def calendar_list(self, **kw):
        return json.dumps({"items": [{"summary": "Standup",
                                      "start": {"dateTime": "2026-12-24T10:00:00+05:30"}}]})

    def gmail_inbox_summary(self, **kw):
        return json.dumps({"count": 1, "items": [{"from": "Boss", "subject": "Report",
                                                   "gist": "due today", "urgent": True}]})


class _DisconnectedGoogle:
    def calendar_list(self, **kw):
        raise ValueError("Google account not connected. Please reconnect Google in the UI.")

    def gmail_inbox_summary(self, **kw):
        raise ValueError("Google account not connected. Please reconnect Google in the UI.")


def test_briefing_sections_and_honesty(tmp_path, monkeypatch):
    store = ReminderStore(str(tmp_path / "state.sqlite3"))
    store.create("u1", "u1", "stretch", "today at 10 am", now=NOW)
    monkeypatch.setattr(reminder_tools, "get_reminder_store", lambda: store)
    monkeypatch.setattr(reminder_tools.settings, "USER_CITY", "", raising=False)
    result = reminder_tools.build_daily_briefing(
        "u1", "u1", google_service=_FakeGoogle(), now=NOW)
    assert result["sections"]["calendar"]["events"][0]["title"] == "Standup"
    assert result["sections"]["email"]["items"][0]["urgent"] is True
    assert result["sections"]["weather"]["status"] == "not_configured"
    assert "stretch" in result["sections"]["reminders"]["message"]
    assert len(result["briefing"]) <= 3500
    # Disconnected Google: honest unavailable, reminders still present.
    result = reminder_tools.build_daily_briefing(
        "u1", "u1", google_service=_DisconnectedGoogle(), now=NOW)
    assert result["sections"]["calendar"]["status"] == "unavailable"
    assert "not connected" in result["sections"]["email"]["message"]
    assert "stretch" in result["briefing"]


def test_registry_intent_and_confirmation():
    registry = ToolRegistry(groups=["safe", "knowledge", "memory", "reminders"], core_only=True)
    names = {d.tool.name for d in registry.definitions}
    assert {"reminder_create", "reminder_list", "reminder_cancel", "daily_briefing"} <= names
    assert registry.get("reminder_cancel").requires_confirmation
    selected = select_tool_names("remind me at 6 pm to call", names)
    assert "reminder_create" in selected
    selected = select_tool_names("give me my daily briefing", names)
    assert "daily_briefing" in selected
    summary = summarize_confirmation("reminder_cancel", {"query": "call Atharva"})
    assert "Cancel a reminder" in summary["action"]
    assert "call Atharva" in summary["spoken_prompt"]


def test_orchestrator_fires_overdue_once(tmp_path, monkeypatch):
    from backend.services.pipeline_orchestrator import PipelineOrchestrator
    import backend.memory.reminders as reminders_mod

    store = ReminderStore(str(tmp_path / "state.sqlite3"))
    past = datetime.now(IST) - timedelta(hours=1)
    store.create("anonymous", "anonymous", "drink water", "in 1 minutes",
                 now=past - timedelta(minutes=2))
    monkeypatch.setattr(reminders_mod, "_default", store)

    orch = object.__new__(PipelineOrchestrator)
    orch.state = "LISTENING"
    orch.accumulated_transcript = ""
    orch._closed = False
    orch._reminder_speech_task = None

    class _Session:
        user_id = "anonymous"
        tenant_id = "anonymous"
    orch.session = _Session()
    spoken = []

    async def fake_speak(message, *, turn_id=None, emit_text=True):
        spoken.append(message)
    orch._speak_text = fake_speak
    asyncio.run(orch._fire_due_reminders())
    asyncio.run(orch._fire_due_reminders())  # claimed once only
    assert len(spoken) == 1 and spoken[0].startswith("Overdue reminder: drink water")
