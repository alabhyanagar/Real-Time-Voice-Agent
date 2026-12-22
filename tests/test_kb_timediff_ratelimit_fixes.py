import asyncio
import time

import pytest

from backend.memory.rag import DocumentIngestor, RAGStore
from backend.services.llm_service import LLMService, ProviderTurnError, parse_retry_after_seconds
from backend.tools.registry import ToolRegistry, select_tool_names
from backend.tools.safe_tools import time_difference


def test_kb_list_and_delete_by_filename(tmp_path, monkeypatch):
    async def run():
        store = RAGStore(path=str(tmp_path / "chroma"))
        ingestor = DocumentIngestor(store=store)
        await ingestor.ingest(b"codename Zephyr-9 launch March", filename="kb-test-document.md",
                              user_id="anonymous:local", tenant_id="anonymous:local")
        docs = await store.list_sources(user_id="anonymous:local", tenant_id="anonymous:local")
        assert [d["filename"] for d in docs] == ["kb-test-document.md"]
        assert docs[0]["chunks"] >= 1
        # other user sees nothing
        assert await store.list_sources(user_id="someone", tenant_id="anonymous:local") == []

        from backend.memory.rag import retriever as retriever_mod
        from backend.tools import knowledge_tools
        from backend.tools.context import current_tool_context
        from backend.tools.schemas import ToolContext

        class FakeRetriever:
            pass
        fake = FakeRetriever(); fake.store = store
        monkeypatch.setattr(knowledge_tools, "get_default_retriever", lambda: fake)
        token = current_tool_context.set(ToolContext(
            session_id="s", user_id="anonymous:local", turn_id="t",
            generation_id="g", tenant_id="anonymous:local"))
        try:
            listed = await knowledge_tools.knowledge_base_list.ainvoke({})
            assert "kb-test-document.md" in listed
            deleted = await knowledge_tools.knowledge_base_delete.ainvoke(
                {"filename_or_source_id": "kb-test-document.md"})
            assert "Removed kb-test-document.md" in deleted
            missing = await knowledge_tools.knowledge_base_delete.ainvoke(
                {"filename_or_source_id": "kb-test-document.md"})
            assert missing.startswith("Error: no knowledge-base document")
        finally:
            current_tool_context.reset(token)
        assert await store.list_sources(user_id="anonymous:local", tenant_id="anonymous:local") == []
    asyncio.run(run())


def test_kb_delete_requires_confirmation_and_is_core():
    registry = ToolRegistry(groups=["safe", "knowledge"], core_only=True)
    names = {d.tool.name for d in registry.definitions}
    assert {"knowledge_base_list", "knowledge_base_delete", "time_difference"} <= names
    assert registry.get("knowledge_base_delete").requires_confirmation is True


def test_time_difference_tomorrow_event():
    # now 11:14 IST, event tomorrow 10:00 IST -> 22h46m (agent said 12h46m)
    out = time_difference.invoke({
        "start": "2026-12-22T11:14:00+05:30",
        "end": "2026-12-23T10:00:00+05:30",
    })
    assert "22 hours 46 minutes" in out
    assert "total_minutes=1366" in out
    past = time_difference.invoke({"start": "2026-12-23T10:00:00+05:30",
                                   "end": "2026-12-22T11:14:00+05:30"})
    assert "ago" in past
    naive = time_difference.invoke({"start": "2026-12-22T11:14:00", "end": "2026-12-23T10:00:00"})
    assert "22 hours 46 minutes" in naive  # naive = USER_TIMEZONE


def test_tool_subset_selection():
    registry = ToolRegistry(groups=["safe", "web", "workspace", "google", "telephony", "knowledge"], core_only=True)
    available = {t.name for t in registry.tools}
    calendar = select_tool_names("how much time is left for tomorrow's event", available)
    assert {"google_calendar_list", "time_difference"} <= calendar
    assert "workspace_apply_patch" not in calendar and "sms_send" not in calendar
    chat = select_tool_names("hello, how are you", available)
    assert "google_gmail_send" not in chat and "knowledge_base_delete" in chat
    followup = select_tool_names("list them google_contacts_search", available)
    assert "google_contacts_search" in followup


def test_retry_after_not_capped_at_35():
    assert parse_retry_after_seconds("try again in 52.5s") == pytest.approx(52.5)


def test_rate_limit_cooldown_gate_waits_instead_of_burning():
    async def run():
        service = LLMService.__new__(LLMService)
        service._rate_limited_until = time.monotonic() + 0.2
        calls = []

        async def fake_raw(*args, **kwargs):
            calls.append(time.monotonic())
            yield "ok"
        service._raw_stream = fake_raw
        started = time.monotonic()
        out = [chunk async for chunk in service.stream_response([{"role": "user", "content": "hi"}])]
        assert out == ["ok"]
        assert calls[0] - started >= 0.18  # waited out cooldown before sending
    asyncio.run(run())


def test_rate_limit_long_cooldown_fails_without_sending():
    async def run():
        service = LLMService.__new__(LLMService)
        service._rate_limited_until = time.monotonic() + 120
        sent = False

        async def fake_raw(*args, **kwargs):
            nonlocal sent
            sent = True
            yield "ok"
        service._raw_stream = fake_raw
        with pytest.raises(ProviderTurnError):
            async for _ in service.stream_response([{"role": "user", "content": "hi"}]):
                pass
        assert sent is False
    asyncio.run(run())
