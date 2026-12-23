import json
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langchain_core.tools import tool

from backend.main import app
from backend.tools.registry import ToolDefinition, ToolRegistry


def test_demo_http_capabilities_and_rag_roundtrip():
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/livez").status_code == 200
        assert client.get("/readyz").status_code == 200

        cap = client.get("/api/v1/capabilities")
        assert cap.status_code == 200
        cap_json = cap.json()
        assert "tools_enabled" in cap_json
        assert "active_tools" in cap_json

        upload = client.post(
            "/api/v1/rag/documents",
            json={
                "filename": "demo_smoke.md",
                "text": "Project Phoenix launches on December 10 with Groq and Silero VAD.",
            },
        )
        assert upload.status_code == 200
        source_id = upload.json()["source_id"]

        query = client.post("/api/v1/rag/query", json={"query": "When does Project Phoenix launch?"})
        assert query.status_code == 200
        assert len(query.json()["results"]) >= 1

        deleted = client.delete(f"/api/v1/rag/documents/{source_id}")
        assert deleted.status_code == 200


def test_demo_websocket_user_text_and_confirmation_spoken_resume():
    @tool
    def demo_create_item(title: str) -> str:
        """Create a demo item."""
        return json.dumps({"created": title})

    class DemoToolModel:
        def __init__(self):
            self.step = 0

        def bind_tools(self, _tools):
            return self

        async def ainvoke(self, _messages):
            self.step += 1
            if self.step == 1:
                return AIMessage(
                    content="",
                    tool_calls=[
                        {"name": "demo_create_item", "args": {"title": "Agenda"}, "id": "call-demo-1", "type": "tool_call"}
                    ],
                )
            return AIMessage(content="I have created the Agenda item for you.")

    async def fake_tts_stream(text_iter):
        async for _ in text_iter:
            pass
        yield b"\x01\x02\x03\x04"

    mock_stt = MagicMock()
    mock_stt.is_connected = False
    mock_stt.connect = AsyncMock()
    mock_stt.close = AsyncMock()
    mock_stt.reset_turn = MagicMock()

    mock_tts = MagicMock()
    mock_tts.cancel = MagicMock()
    mock_tts.stream_audio_from_text = fake_tts_stream

    custom_registry = ToolRegistry((ToolDefinition(demo_create_item, risk_level="medium", requires_confirmation=True),))

    with (
        patch("backend.services.pipeline_orchestrator.STTService", return_value=mock_stt),
        patch("backend.services.pipeline_orchestrator.TTSService", return_value=mock_tts),
        patch("backend.services.llm_service.ToolRegistry", return_value=custom_registry),
        patch("backend.services.llm_service.build_provider", return_value=DemoToolModel()),
        patch("backend.core.config.settings.TOOLS_ENABLED", True),
    ):
        with TestClient(app) as client:
            with client.websocket_connect("/api/v1/ws/audio") as ws:
                ready = ws.receive_json()
                assert ready["type"] == "ready"
                session_id = ready["session_id"]
                generation_id = ready["generation_id"]
                assert ws.receive_json()["type"] == "state"  # listening

                ws.send_json({
                    "type": "user_text",
                    "protocol_version": "1.0",
                    "session_id": session_id,
                    "turn_id": "t1",
                    "generation_id": generation_id,
                    "text": "Create an Agenda item",
                })

                confirmation_evt = None
                for _ in range(15):
                    msg = ws.receive_json()
                    if msg.get("type") == "tool_confirmation":
                        confirmation_evt = msg
                        break
                assert confirmation_evt is not None
                assert confirmation_evt["tool_name"] == "demo_create_item"
                assert confirmation_evt["details"] == [{"label": "Title", "value": "Agenda"}]
                assert "Agenda" in confirmation_evt["spoken_prompt"]

                ws.send_json({
                    "type": "tool_confirmation_response",
                    "protocol_version": "1.0",
                    "session_id": session_id,
                    "turn_id": "t1",
                    "generation_id": generation_id,
                    "confirmation_id": confirmation_evt["confirmation_id"],
                    "approved": True,
                })

                got_audio = False
                got_summary = None
                # Spoken confirmation prompt adds state/audio events first.
                for _ in range(40):
                    raw = ws.receive()
                    if "bytes" in raw and raw["bytes"]:
                        assert len(raw["bytes"]) % 2 == 0
                        got_audio = True
                    elif "text" in raw and raw["text"]:
                        payload = json.loads(raw["text"])
                        if payload.get("type") == "response_text_delta" and payload.get("is_final"):
                            got_summary = payload.get("text")
                            break

                assert got_audio is True
                assert got_summary == "I have created the Agenda item for you."


def test_quota_exceeded_emits_valid_error_event_and_keeps_listening():
    import asyncio
    from types import SimpleNamespace
    from backend.services.pipeline_orchestrator import PipelineOrchestrator

    events = []

    async def run():
        orch = PipelineOrchestrator.__new__(PipelineOrchestrator)
        orch.websocket = SimpleNamespace(scope={"voice_session_id": "s-q", "voice_sequence": 0})
        orch.session = SimpleNamespace(session_id="s-q", user_id="u-q", generation_id="g-q", begin_turn=lambda: "t-q")
        orch.turn_id = "t-0"
        orch._sequence = 0
        orch.state = "LISTENING"
        orch.accumulated_transcript = ""
        orch._pending_confirmations = {}

        async def fake_send(payload):
            events.append(payload)

        async def fake_set_state(state):
            orch.state = state

        orch._safe_send_json = fake_send
        orch._set_state = fake_set_state

        with patch("backend.services.pipeline_orchestrator.quota_manager.check_turn", new=AsyncMock(return_value=(False, "Daily turn limit reached."))):
            await orch.handle_transcript("Hello", is_final=True)

    asyncio.run(run())
    err = next(e for e in events if e.get("type") == "error")
    assert err["code"] == "QUOTA_EXCEEDED"
    assert err["turn_id"] == "t-q"
    assert any(e.get("type") == "state" and e.get("state") == "listening" for e in events)


def test_confirmation_uses_recorded_turn_and_recovers_if_tts_fails():
    import asyncio
    from types import SimpleNamespace
    from backend.services.pipeline_orchestrator import PipelineOrchestrator
    from backend.tools.schemas import ToolResult

    events = []

    async def run():
        orch = PipelineOrchestrator.__new__(PipelineOrchestrator)
        orch.websocket = SimpleNamespace(scope={"voice_session_id": "s-c", "voice_sequence": 0})
        orch.session = SimpleNamespace(session_id="s-c", user_id="u-c", generation_id="g-new")
        orch.turn_id = "t-new"
        orch._sequence = 0
        orch._filler_task = None
        orch.state = "LISTENING"
        orch.conversation_history = []
        orch.memory = SimpleNamespace(append_turn=AsyncMock(), set_session_state=AsyncMock())
        orch._pending_confirmations = {}

        recorded_calls = []

        async def fake_resolve(conf_id, approved, *, session_id, user_id, turn_id, generation_id):
            recorded_calls.append((conf_id, turn_id, generation_id))
            return ToolResult(tool_name="demo_tool", call_id="c1", status="success", output="ok"), "Action done."

        async def failing_tts(_text_iter):
            raise RuntimeError("TTS down")
            yield b""

        orch.llm = SimpleNamespace(resolve_tool_confirmation_with_summary=fake_resolve)
        orch.tts = SimpleNamespace(stream_audio_from_text=failing_tts)

        async def fake_send(payload):
            events.append(payload)

        async def fake_set_state(state):
            orch.state = state

        orch._safe_send_json = fake_send
        orch._safe_send_bytes = AsyncMock()
        orch._set_state = fake_set_state

        orch.turn_id = "t-orig"
        orch.session.generation_id = "g-orig"
        await orch.handle_tool_event({
            "tool_name": "demo_tool",
            "status": "confirmation_required",
            "confirmation_id": "conf-123",
            "prompt": "Confirm?",
        })
        # Simulate another turn overwriting turn_id / generation_id before modal click
        orch.turn_id = "t-new"
        orch.session.generation_id = "g-new"

        await orch.handle_tool_confirmation("conf-123", True)
        assert recorded_calls == [("conf-123", "t-orig", "g-orig")]
        assert orch.state == "LISTENING"
        assert any(e.get("type") == "response_text_delta" and e.get("is_final") for e in events)

    asyncio.run(run())
