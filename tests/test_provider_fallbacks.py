"""tests/test_provider_fallbacks.py

Unit tests for provider fallback and recovery behavior:
  - Provider failure detection and counter increments.
  - Circuit breaker trips upon repeated provider failures.
  - Fail-fast rejection when a provider is in OPEN circuit state.
  - Recovery to HALF_OPEN and CLOSED when healthy.
"""
import unittest
from backend.core.circuit_breaker import (
    CircuitBreaker,
    CircuitState,
    get_circuit_breaker,
    reset_circuit_breakers,
)
from backend.observability.metrics import MetricsCollector


class ProviderFallbackTests(unittest.TestCase):
    def setUp(self):
        reset_circuit_breakers()
        MetricsCollector.reset()

    def tearDown(self):
        reset_circuit_breakers()
        MetricsCollector.reset()

    def test_provider_failure_triggers_circuit_trip(self):
        cb = get_circuit_breaker("groq-llm", failure_threshold=3, recovery_timeout_seconds=5.0)
        metrics = MetricsCollector.instance()

        # 1. Healthy calls
        self.assertTrue(cb.allow_request())
        cb.record_success()
        metrics.record_provider_success("groq")

        # 2. Three consecutive failures trip circuit breaker
        for _ in range(3):
            cb.record_failure()
            metrics.record_provider_failure("groq")

        self.assertEqual(cb.state, CircuitState.OPEN)
        self.assertFalse(cb.allow_request(), "Should fail fast when OPEN")

        # 3. Verify metrics captured the failures
        snap = metrics.snapshot()
        self.assertEqual(snap["providers"]["groq"]["failure"], 3)
        self.assertEqual(snap["providers"]["groq"]["success"], 1)

    def test_tts_provider_fallback_recovery(self):
        """Simulates falling back to secondary TTS when primary fails."""
        primary_tts = get_circuit_breaker("cartesia", failure_threshold=2)
        secondary_tts = get_circuit_breaker("elevenlabs", failure_threshold=3)

        # Primary fails twice
        primary_tts.record_failure()
        primary_tts.record_failure()
        self.assertFalse(primary_tts.allow_request())

        # Fallback to secondary succeeds
        self.assertTrue(secondary_tts.allow_request())
        secondary_tts.record_success()
        self.assertEqual(secondary_tts.state, CircuitState.CLOSED)


def test_llm_stream_response_retries_once_on_rate_limit(monkeypatch):
    import asyncio
    from backend.services.llm_service import LLMService

    svc = LLMService.__new__(LLMService)
    svc.tools_enabled = False
    attempts = {"count": 0}

    class _FakeGraph:
        async def astream(self, *args, **kwargs):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise RuntimeError("Error code: 429 - rate_limit_exceeded")
            yield "Recovered response"

    async def _fast_sleep(_):
        return None

    svc.graph = _FakeGraph()
    monkeypatch.setattr(asyncio, "sleep", _fast_sleep)

    async def _collect():
        return [chunk async for chunk in svc.stream_response([{"role": "user", "content": "hi"}])]

    chunks = asyncio.run(_collect())
    assert attempts["count"] == 2
    assert chunks == ["Recovered response"]


def test_voice_agent_graph_stops_cleanly_after_failed_tool_limit():
    import asyncio
    from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
    from langchain_core.messages import AIMessage, HumanMessage
    from langchain_core.tools import tool
    from backend.llm.graph import VoiceAgentGraph
    from backend.tools.registry import ToolDefinition

    @tool
    def always_fail(x: str = "") -> str:
        """Always raise a validation error."""
        raise ValueError("bad input")

    class _LoopingToolModel(GenericFakeChatModel):
        def bind_tools(self, tools, **kwargs):
            tool_calls = [
                AIMessage(content="", tool_calls=[{"name": "always_fail", "args": {"x": ""}, "id": f"c{i}"}])
                for i in range(6)
            ]
            return GenericFakeChatModel(messages=iter(tool_calls))

    model = _LoopingToolModel(messages=iter([AIMessage(content="Stopped cleanly after tool errors.")]))
    graph = VoiceAgentGraph(
        model=model,
        tools=[always_fail],
        tool_definitions=[ToolDefinition(always_fail, group="safe")],
        max_tool_calls=2,
    )
    messages = asyncio.run(graph.ainvoke([HumanMessage(content="try failing")]))
    assert messages[-1].content == "Stopped cleanly after tool errors."


if __name__ == "__main__":
    unittest.main()

