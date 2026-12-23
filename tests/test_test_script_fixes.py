"""Regressions from the 2026-12-21 live voice test-script run."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest

from backend.core.quota_manager import QuotaManager
from backend.services.llm_service import LLMService, parse_retry_after_seconds
from backend.tools.google_tools import (
    CALENDAR_EVENTS_SCOPE,
    CALENDAR_READ_SCOPE,
    GMAIL_READ_SCOPE,
    GMAIL_SEND_SCOPE,
    GoogleWorkspaceService,
)
from backend.tools.registry import ToolRegistry
from backend.tools.safe_tools import calculate


def _svc(handler, scopes):
    return GoogleWorkspaceService(
        httpx.Client(transport=httpx.MockTransport(handler)),
        access_token="token",
        granted_scopes=scopes,
    )


# 1. Quota configurable, 0 = unlimited
def test_quota_zero_is_unlimited_and_daily_env_takes_precedence():
    manager = QuotaManager()
    unlimited = SimpleNamespace(
        QUOTA_ENABLED=True, QUOTA_DAILY_TURNS=0, QUOTA_MAX_TURNS_PER_DAY=50,
        QUOTA_MAX_SEARCHES_PER_DAY=0, QUOTA_MAX_VOICE_MINUTES_PER_DAY=0.0,
    )
    with patch("backend.core.quota_manager.settings", unlimited):
        for _ in range(60):
            allowed, _ = asyncio.run(manager.check_turn("u"))
            assert allowed
    capped = SimpleNamespace(
        QUOTA_ENABLED=True, QUOTA_DAILY_TURNS=2, QUOTA_MAX_TURNS_PER_DAY=0,
        QUOTA_MAX_SEARCHES_PER_DAY=0, QUOTA_MAX_VOICE_MINUTES_PER_DAY=0.0,
    )
    with patch("backend.core.quota_manager.settings", capped):
        assert asyncio.run(manager.check_turn("v"))[0]
        assert asyncio.run(manager.check_turn("v"))[0]
        assert not asyncio.run(manager.check_turn("v"))[0]


# 2. Calculator percent + digit guidance
def test_calculate_percent_of():
    assert calculate.invoke({"operation": "percent_of", "left": 17, "right": 8450}) == "1436.5"
    assert "8450" in calculate.description


# 3a. Email to myself resolves via Gmail profile
def test_gmail_send_to_myself_resolves_profile():
    seen = {}

    def handler(request):
        if request.url.path.endswith("/profile"):
            return httpx.Response(200, json={"emailAddress": "me@example.com"})
        seen["body"] = json.loads(request.content.decode())
        return httpx.Response(200, json={"id": "sent-1"})

    svc = _svc(handler, {GMAIL_SEND_SCOPE, GMAIL_READ_SCOPE})
    result = json.loads(svc.gmail_send(to="myself", subject="Hi", body="Body"))
    assert result["to"] == "me@example.com"
    assert result["message"]["id"] == "sent-1"


# 3b. 401 refreshes once and retries
def test_google_401_refresh_retry():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(401, json={"error": "expired"})
        assert request.headers["Authorization"] == "Bearer fresh"
        return httpx.Response(200, json={"id": "ok"})

    svc = _svc(handler, {GMAIL_SEND_SCOPE})

    def fake_refresh():
        svc.access_token = "fresh"
        return True

    svc._refresh_access_token = fake_refresh
    result = json.loads(svc.gmail_send(to="a@example.com", subject="Hi", body="Body"))
    assert result["message"]["id"] == "ok"
    assert calls["n"] == 2


# 3c/5. Attendees: names skipped, Name <email> extracted, myself resolved
def test_attendees_tolerant():
    svc = _svc(lambda r: httpx.Response(200, json={}), {CALENDAR_EVENTS_SCOPE})
    svc._self_email = "me@example.com"
    cleaned = svc._clean_attendees(["Alabhya", "Person <p@example.com>", "myself", "", "p@example.com"])
    assert cleaned == ["p@example.com", "me@example.com"]


# 4a. Gmail search broadens glued voice query
def test_gmail_search_broadens_glued_query():
    queries = []

    def handler(request):
        q = request.url.params.get("q", "")
        queries.append(q)
        if q == "VoiceTest successful":
            return httpx.Response(200, json={"messages": []})
        return httpx.Response(200, json={"messages": [{"id": "m1", "threadId": "t1"}]})

    svc = _svc(handler, {GMAIL_READ_SCOPE})
    result = json.loads(svc.gmail_search(query="VoiceTest successful"))
    assert result["items"][0]["id"] == "m1"
    assert result["matched_query"] == "Voice Test successful"


# 4b/6. Malformed tool JSON + 429 retry-after parsing
def test_parse_retry_after():
    assert parse_retry_after_seconds("Please try again in 23.505s") == pytest.approx(23.505)
    assert parse_retry_after_seconds("no hint") == 2.0


def test_llm_retries_malformed_tool_json_once():
    svc = LLMService.__new__(LLMService)
    attempts = {"n": 0}

    async def fake_raw(*args, **kwargs):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("Failed to parse tool call arguments as JSON")
        yield "recovered"

    svc._raw_stream = fake_raw

    async def collect():
        return [t async for t in svc.stream_response([{"role": "user", "content": "hi"}])]

    assert asyncio.run(collect()) == ["recovered"]
    assert attempts["n"] == 2


def test_llm_rate_limit_honours_retry_after(monkeypatch):
    svc = LLMService.__new__(LLMService)
    attempts = {"n": 0}
    sleeps = []

    async def fake_raw(*args, **kwargs):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("429 rate_limit_exceeded Please try again in 3s")
        yield "ok"

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    svc._raw_stream = fake_raw
    monkeypatch.setattr("backend.services.llm_service.asyncio.sleep", fake_sleep)

    async def collect():
        return [t async for t in svc.stream_response([{"role": "user", "content": "hi"}])]

    assert asyncio.run(collect()) == ["ok"]
    assert sleeps == [3.0]


# 5. Calendar timezone, dedupe, update preserves duration, cancel in core tools
def test_calendar_create_naive_time_is_local_and_dedupes():
    bodies = []

    def handler(request):
        if request.method == "POST":
            bodies.append(json.loads(request.content.decode()))
            if len(bodies) > 1:
                return httpx.Response(409, json={"error": "exists"})
            return httpx.Response(200, json={"id": bodies[0]["id"]})
        return httpx.Response(200, json={"id": bodies[0]["id"]})

    svc = _svc(handler, {CALENDAR_EVENTS_SCOPE})
    first = json.loads(svc.calendar_create(summary="Test", start="2026-12-22T10:00:00", end="2026-12-22T10:30:00", attendees=["Some Name"]))
    assert bodies[0]["start"]["dateTime"] == "2026-12-22T10:00:00+05:30"
    assert bodies[0]["start"]["timeZone"] == "Asia/Kolkata"
    assert "attendees" not in bodies[0]
    second = json.loads(svc.calendar_create(summary="Test", start="2026-12-22T10:00:00", end="2026-12-22T10:30:00"))
    assert second["duplicate_prevented"] is True
    assert first["event"]["id"] == second["event"]["id"]


def test_calendar_update_preserves_duration():
    bodies = []

    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json={
                "id": "e1",
                "start": {"dateTime": "2026-12-22T15:30:00+05:30"},
                "end": {"dateTime": "2026-12-22T16:00:00+05:30"},
            })
        bodies.append(json.loads(request.content.decode()))
        return httpx.Response(200, json={"id": "e1"})

    svc = _svc(handler, {CALENDAR_EVENTS_SCOPE})
    json.loads(svc.calendar_update(event_id="e1", start="2026-12-22T10:00:00"))
    assert bodies[0]["start"]["dateTime"] == "2026-12-22T10:00:00+05:30"
    assert bodies[0]["end"]["dateTime"] == "2026-12-22T10:30:00+05:30"


def test_calendar_update_cancel_are_core_tools():
    names = {t.name for t in ToolRegistry(groups=["google"], core_only=True).tools}
    assert "google_calendar_update" in names
    assert "google_calendar_cancel" in names


# 7. RAG dedupe/cap/deterministic order
def test_rag_dedupes_and_caps():
    from backend.memory.rag.retriever import RAGRetriever

    class Store:
        async def query(self, **kwargs):
            return [
                {"text": "Codename is Cascade.", "metadata": {"filename": "a.txt"}, "score": 0.5},
                {"text": "Codename is Cascade.", "metadata": {"filename": "a.txt"}, "score": 0.5},
                {"text": "Launch is March.", "metadata": {"filename": "a.txt"}, "score": 0.4},
                {"text": "Extra chunk.", "metadata": {"filename": "a.txt"}, "score": 0.3},
                {"text": "More extra.", "metadata": {"filename": "a.txt"}, "score": 0.25},
            ]

    retriever = RAGRetriever(store=Store())
    result = asyncio.run(retriever.retrieve("codename?", user_id="u", tenant_id="t"))
    assert len(result["results"]) == 3
    assert result["results"][0]["text"] == "Codename is Cascade."


# Progress is spoken once, panel keeps updating
def test_progress_spoken_once():
    from backend.services.pipeline_orchestrator import PipelineOrchestrator

    orch = PipelineOrchestrator.__new__(PipelineOrchestrator)
    orch.state = "PROCESSING"
    orch.turn_id = "turn-1"
    orch._progress_spoken_turn = None
    orch._progress_speaking = asyncio.Event()
    orch._response_audio_turn = None
    events, audio = [], []
    orch._send_event = lambda e: events.append(e) or asyncio.sleep(0)
    orch._safe_send_bytes = lambda b: audio.append(b) or asyncio.sleep(0)
    orch._session_id = lambda: "sess-1"

    class FakeTTS:
        async def stream_audio_from_text(self, text_iter):
            async for _ in text_iter:
                pass
            yield b"\x00\x01" * 50

    orch.tts = FakeTTS()

    async def run():
        task = asyncio.create_task(orch._progress_updates("turn-1", first_delay=0.01, interval=0.01))
        await asyncio.sleep(0.08)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(run())
    assert audio, "progress audio bytes should be sent"
    starts = [e for e in events if type(e).__name__ == "AudioStartEvent"]
    assert len(starts) == 1, "progress spoken exactly once"
    panels = [e for e in events if type(e).__name__ == "ToolStatusEvent"]
    assert len(panels) >= 2, "panel updates continue"
