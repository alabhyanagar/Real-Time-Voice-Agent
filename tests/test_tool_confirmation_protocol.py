import asyncio
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import tool

from backend.llm.graph import VoiceAgentGraph
from backend.protocol import parse_event
from backend.services.tts_service import TTSService
from backend.tools.registry import ToolDefinition


def test_client_confirmation_response_is_a_versioned_protocol_event():
    event = parse_event(
        '{"type":"tool_confirmation_response","protocol_version":"1.0","session_id":"session-1","turn_id":"turn-1","confirmation_id":"confirmation-1","approved":true}',
        direction="client",
    )
    assert event.confirmation_id == "confirmation-1"
    assert event.approved is True


def test_user_text_event_is_a_versioned_client_protocol_event():
    event = parse_event(
        '{"type":"user_text","protocol_version":"1.0","session_id":"session-1","turn_id":"turn-1","text":"What is 2 plus 2?"}',
        direction="client",
    )
    assert event.type == "user_text"
    assert event.text == "What is 2 plus 2?"


def test_resume_confirmation_captures_resumed_llm_summary():
    @tool
    def demo_action(item: str) -> str:
        """Perform demo action."""
        return f"done:{item}"

    class ConfirmModel:
        def __init__(self):
            self.calls = 0

        def bind_tools(self, _tools):
            return self

        async def ainvoke(self, _messages):
            self.calls += 1
            if self.calls == 1:
                return AIMessage(content="", tool_calls=[{"name": "demo_action", "args": {"item": "demo"}, "id": "c1", "type": "tool_call"}])
            return AIMessage(content="I completed the demo action for you.")

    async def run():
        events = []

        async def on_event(payload):
            events.append(payload)

        graph = VoiceAgentGraph(
            ConfirmModel(),
            tools=[demo_action],
            tool_definitions=[ToolDefinition(demo_action, risk_level="medium", requires_confirmation=True)],
            on_tool_event=on_event,
        )
        chunks = [c async for c in graph.astream([HumanMessage(content="Run demo")], session_id="s1", user_id="u1", turn_id="t1", generation_id="g1")]
        assert chunks == []
        confirmation = next(e for e in events if e["status"] == "confirmation_required")
        result = await graph.resume_confirmation(confirmation["confirmation_id"], True, session_id="s1", turn_id="t1", generation_id="g1")
        assert result.status == "success"
        assert graph.last_resume_text == "I completed the demo action for you."

    asyncio.run(run())


def test_tts_service_aligns_odd_byte_chunks_to_even_pcm_frames():
    async def raw_odd_chunks():
        yield b"\x01\x02\x03"
        yield b"\x04\x05"
        yield b"\x06"

    async def run():
        out = [chunk async for chunk in TTSService.align_pcm_chunks(raw_odd_chunks())]
        assert out == [b"\x01\x02", b"\x03\x04", b"\x05\x06"]
        assert all(len(c) % 2 == 0 for c in out)

    asyncio.run(run())


def test_astream_skips_list_content_with_no_text_when_tool_calls_pending():
    from backend.llm.graph import VoiceAgentGraph

    @tool
    def noop_tool(x: str) -> str:
        """No-op tool."""
        return x

    class ListToolModel:
        def bind_tools(self, _tools):
            return self

        async def ainvoke(self, _messages):
            return AIMessage(
                content=[{"type": "tool_use", "id": "c1", "name": "noop_tool"}],
                tool_calls=[{"name": "noop_tool", "args": {"x": "1"}, "id": "c1", "type": "tool_call"}],
            )

    async def run():
        graph = VoiceAgentGraph(
            ListToolModel(),
            tools=[noop_tool],
            tool_definitions=[ToolDefinition(noop_tool, risk_level="medium", requires_confirmation=True)],
        )
        chunks = [c async for c in graph.astream([HumanMessage(content="run")], session_id="s", user_id="u", turn_id="t", generation_id="g")]
        assert chunks == []

    asyncio.run(run())
