"""Regression: KB tools named in prompt must actually be bound.

Live failure: 'How many files do I have in my knowledge base?' ->
Groq 'attempted to call tool knowledge_base_list which was not in
request.tools' because TOOL_GROUPS lacked the knowledge group.
"""
import re
from types import SimpleNamespace

from backend.agent.prompts import SYSTEM_PROMPT
from backend.services.llm_service import effective_tool_groups
from backend.tools.registry import ToolRegistry, select_tool_names


def _available():
    registry = ToolRegistry(
        groups=["safe", "knowledge", "web", "workspace", "google", "telephony"],
        core_only=True,
    )
    return {t.name for t in registry.tools}


def test_exact_user_phrase_binds_kb_tools():
    selected = select_tool_names(
        "How many files do I have in my knowledge base?", _available()
    )
    assert {"knowledge_base_list", "knowledge_base_delete"} <= selected


def test_kb_phrases_bind_kb_tools():
    available = _available()
    for phrase in (
        "list my knowledge base documents",
        "remove kb-test-document.md from my knowledge base",
        "delete the uploaded document",
        "how many documents have I uploaded?",
        "what files do I have?",
    ):
        selected = select_tool_names(phrase, available)
        assert {"knowledge_base_list", "knowledge_base_delete"} <= selected, phrase


def test_stale_tool_groups_still_register_kb():
    # User .env predating the knowledge group must not break KB tools.
    config = SimpleNamespace(
        TOOL_GROUPS=["safe", "web", "workspace", "google"],
        GOOGLE_OAUTH_CLIENT_ID="x", GOOGLE_OAUTH_CLIENT_SECRET="y",
        GOOGLE_ACCESS_TOKEN="", WORKSPACE_ROOTS=["."],
        TWILIO_ACCOUNT_SID="", TWILIO_AUTH_TOKEN="", TWILIO_FROM_NUMBER="",
    )
    groups = effective_tool_groups(config)
    assert "knowledge" in groups and "safe" in groups
    registry = ToolRegistry(groups=groups, core_only=True)
    names = {t.name for t in registry.tools}
    assert {"knowledge_base_list", "knowledge_base_delete"} <= names


def test_prompt_named_tools_are_registered_and_routable():
    available = _available()
    named = set(re.findall(r"\b(?:google|knowledge|workspace)_[a-z_]+\b", SYSTEM_PROMPT))
    named |= {"calculate", "time_difference"} & set(SYSTEM_PROMPT.split())
    assert named, "prompt should name tools"
    assert named <= available, f"prompt names unregistered tools: {named - available}"
    # Each prompt-named tool must be reachable from a natural phrase.
    phrases = {
        "knowledge_base_list": "how many files in my knowledge base",
        "knowledge_base_delete": "delete the uploaded document",
        "google_contacts_search": "how many contacts do I have",
        "google_gmail_send": "email myself saying hello",
        "google_account_profile": "what is my gmail address",
        "google_calendar_create": "create an event tomorrow at ten",
        "google_calendar_update": "reschedule the meeting",
        "google_calendar_cancel": "cancel tomorrow's event",
        "calculate": "calculate seventeen percent of 8450",
        "time_difference": "how much time is left for tomorrow's event",
    }
    for tool, phrase in phrases.items():
        assert tool in select_tool_names(phrase, available), (tool, phrase)


def test_unbound_tool_retry_binds_full_set_once():
    import asyncio
    from backend.services.llm_service import LLMService

    service = LLMService.__new__(LLMService)
    service.tools_enabled = True
    service._rate_limited_until = 0.0
    calls = {"n": 0}

    class FakeGraph:
        force_full_tools_once = False

    service.graph = FakeGraph()

    async def fake_raw_stream(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError(
                "Tool call validation failed: attempted to call tool "
                "'knowledge_base_list' which was not in request.tools"
            )
            yield  # pragma: no cover
        assert service.graph.force_full_tools_once is True
        yield "You have 1 file."

    service._raw_stream = fake_raw_stream

    async def run():
        return [t async for t in service.stream_response(
            [{"role": "user", "content": "how many files in my knowledge base"}],
            session_id="s", user_id="u", turn_id="t", generation_id="g",
        )]

    assert asyncio.run(run()) == ["You have 1 file."]
    assert calls["n"] == 2
