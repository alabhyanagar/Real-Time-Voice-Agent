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
                for _ in range(15):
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
