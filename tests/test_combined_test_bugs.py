"""Combined-test bugs 2026-12-24: decline re-prompt, reminder speech,
Drive trap matching, briefing weather honesty, reminder seconds."""
import asyncio
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest
from langchain_core.tools import tool

from backend.agent.prompts import SYSTEM_PROMPT
from backend.memory.reminders import parse_reminder_time
from backend.services.tts_service import TTSService
from backend.tools import reminder_tools
from backend.tools.executor import ToolExecutor
from backend.tools.google_tools import (
    DRIVE_METADATA_SCOPE, DRIVE_READ_SCOPE, DRIVE_SCOPE,
    GoogleToolError, GoogleWorkspaceService)
from backend.tools.registry import ToolDefinition, ToolRegistry
from backend.tools.schemas import ToolCallRequest, ToolContext

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 24, 9, 0, tzinfo=IST)
ALL = {DRIVE_METADATA_SCOPE, DRIVE_READ_SCOPE, DRIVE_SCOPE}


@tool
def demo_create(name: str, content: str) -> str:
    """Demo gated create."""
    return "created"


def test_declined_action_not_reprompted_same_turn():
    events = []

    async def on_status(payload):
        events.append(payload)

    registry = ToolRegistry((ToolDefinition(
        demo_create, risk_level="high", requires_confirmation=True),))
    executor = ToolExecutor(registry, on_status=on_status)
    ctx = ToolContext(session_id="s", user_id="u", turn_id="t1", generation_id="g")
    args = {"name": "drive test two", "content": "hello"}
    first = asyncio.run(executor.execute(
        ToolCallRequest(tool_name="demo_create", call_id="c1", arguments=args), ctx))
    assert first.status == "confirmation_required"
    rejected = asyncio.run(executor.reject_confirmation(first.confirmation_id, ctx))
    assert rejected.status == "cancelled"
    assert "Do not retry" in rejected.error_message
    # Model retries the exact same call: no second popup.
    retry = asyncio.run(executor.execute(
        ToolCallRequest(tool_name="demo_create", call_id="c2", arguments=args), ctx))
    assert retry.status == "cancelled"
    assert retry.error_code == "CONFIRMATION_DECLINED"
    assert [e["status"] for e in events].count("confirmation_required") == 1
    # A later turn may ask again (user re-requested it).
    ctx2 = ToolContext(session_id="s", user_id="u", turn_id="t2", generation_id="g")
    again = asyncio.run(executor.execute(
        ToolCallRequest(tool_name="demo_create", call_id="c3", arguments=args), ctx2))
    assert again.status == "confirmation_required"


def test_tts_falls_back_to_deepgram_on_elevenlabs_401(monkeypatch):
    svc = TTSService()
    svc.elevenlabs_api_key = "el-key"
    svc.deepgram_api_key = "dg-key"
    monkeypatch.setattr(
        "backend.services.tts_service.settings.TTS_PROVIDER", "elevenlabs", raising=False)

    def handler(request):
        if "elevenlabs" in str(request.url):
            return httpx.Response(401, json={"detail": "unauthorized"})
        return httpx.Response(200, content=b"\x01\x00\x02\x00")

    svc._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    async def collect():
        async def text():
            yield "Reminder: drink water."
        return [c async for c in svc.stream_audio_from_text(text())]

    chunks = asyncio.run(collect())
    assert b"".join(chunks) == b"\x01\x00\x02\x00"
    assert svc._elevenlabs_disabled is True


def test_drive_trap_generic_candidates_not_found():
    files = [
        {"id": "a" * 24, "name": "workspace.xml", "mimeType": "text/xml"},
        {"id": "b" * 24, "name": "test", "mimeType": "text/plain"},
        {"id": "c" * 24, "name": "Test", "mimeType": "text/plain"},
    ]

    def handler(request):
        return httpx.Response(200, json={"files": files})

    svc = GoogleWorkspaceService(
        httpx.Client(transport=httpx.MockTransport(handler)),
        access_token="tok", granted_scopes=ALL)
    with pytest.raises(GoogleToolError, match="No file matching"):
        svc.drive_delete(name_or_id="workspace test notes dot t x t from drive")
    with pytest.raises(GoogleToolError, match="No file matching"):
        svc.drive_read(name_or_id="workspace-test-notes.txt")
    # Exact .txt file still resolves.
    files.append({"id": "d" * 24, "name": "workspace-test-notes.txt",
                  "mimeType": "text/plain"})
    meta = svc._drive_resolve("workspace test notes dot t x t")
    assert meta["name"] == "workspace-test-notes.txt"


def test_briefing_weather_honesty(tmp_path, monkeypatch):
    from backend.memory.reminders import ReminderStore
    store = ReminderStore(str(tmp_path / "state.sqlite3"))
    monkeypatch.setattr(reminder_tools, "get_reminder_store", lambda: store)
    monkeypatch.setattr(reminder_tools.settings, "USER_CITY", "", raising=False)

    class FakeGoogle:
        def calendar_list(self, **kw):
            return '{"items": []}'

        def gmail_inbox_summary(self, **kw):
            return '{"items": []}'

    result = reminder_tools.build_daily_briefing(
        "u1", "u1", google_service=FakeGoogle(), now=NOW)
    assert result["sections"]["weather"]["status"] == "not_configured"
    assert "USER_CITY" in result["sections"]["weather"]["message"]
    assert "never claim no weather integration" in result["guidance"]
    assert "Weather IS integrated" in SYSTEM_PROMPT
    # With a city, weather is actually called.
    monkeypatch.setattr(reminder_tools.settings, "USER_CITY", "Vadodara", raising=False)
    monkeypatch.setattr(
        "backend.tools.web_tools.WebService.weather",
        lambda self, city: f"Sunny in {city}")
    result = reminder_tools.build_daily_briefing(
        "u1", "u1", google_service=FakeGoogle(), now=NOW)
    assert result["sections"]["weather"]["status"] == "ok"
    assert "Vadodara" in result["briefing"]


def test_reminder_seconds_and_prompt():
    assert parse_reminder_time("in ten seconds", now=NOW) == NOW + timedelta(seconds=10)
    assert parse_reminder_time("in 10 seconds", now=NOW) == NOW + timedelta(seconds=10)
    assert parse_reminder_time("in 30 secs", now=NOW) == NOW + timedelta(seconds=30)
    assert "DO voice-alert" in SYSTEM_PROMPT
    assert "never retry" in SYSTEM_PROMPT.lower()
