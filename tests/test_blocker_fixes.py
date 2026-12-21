"""Regression tests for the 2026-12-21 user-facing blocker fixes (B1-B6)."""

import asyncio
import unittest
from pathlib import Path
from types import SimpleNamespace

from backend.core.rate_limit import ConnectionRateLimiter
from backend.routers import websocket_router
from backend.services.pipeline_orchestrator import PipelineOrchestrator
from backend.services.vad_service import VADService

ROOT = Path(__file__).resolve().parents[1]


class FakeOrchestrator:
    def __init__(self, websocket):
        self.websocket = websocket

    async def start(self):
        await self.websocket.send_json({"type": "state", "state": "listening"})

    async def handle_audio_chunk(self, audio_chunk):
        pass

    async def handle_text_input(self, text):
        pass

    async def handle_tool_confirmation(self, confirmation_id, approved):
        pass

    async def interrupt(self, **_kwargs):
        pass

    async def close(self):
        return None


class FakeWebSocket:
    def __init__(self, messages=(), headers=None):
        self.client = SimpleNamespace(host="blocker-test")
        self.headers = headers or {}
        self.query_params = {"session_id": "s-1"}
        self.scope = {}
        self.messages = list(messages) + [{"type": "websocket.disconnect"}]
        self.sent_json = []
        self.accepted = False
        self.close_code = None

    async def accept(self):
        self.accepted = True

    async def receive(self):
        return self.messages.pop(0)

    async def send_json(self, payload):
        self.sent_json.append(payload)

    async def close(self, code=None):
        self.close_code = code


class WebSocketBlockerTests(unittest.TestCase):
    def setUp(self):
        self.original_orchestrator = websocket_router.PipelineOrchestrator
        self.original_limiter = websocket_router.rate_limiter
        websocket_router.PipelineOrchestrator = FakeOrchestrator
        websocket_router.rate_limiter = ConnectionRateLimiter(12000, 4, None)

    def tearDown(self):
        websocket_router.PipelineOrchestrator = self.original_orchestrator
        websocket_router.rate_limiter = self.original_limiter

    def test_b6_bad_origin_rejection_does_not_leak_connection_slot(self):
        async def run():
            bad = FakeWebSocket(headers={"origin": "https://evil.example"})
            await websocket_router.audio_websocket_endpoint(bad)
            self.assertEqual(bad.close_code, 1008)
            # All four slots must still be available afterwards. Hold four
            # connections open at once by acquiring through the limiter the
            # endpoint uses, then confirm a fifth is refused.
            limiter = websocket_router.rate_limiter
            acquired = [await limiter.acquire_async("anonymous:local") for _ in range(4)]
            self.assertEqual(acquired, [True, True, True, True])
            self.assertFalse(await limiter.acquire_async("anonymous:local"))
            for _ in range(4):
                await limiter.release_async("anonymous:local")

        asyncio.run(run())

    def test_b5_malformed_messages_error_cleanly_and_session_survives(self):
        ping = '{"type":"ping","protocol_version":"1.0","session_id":"s-1","turn_id":"t-1"}'
        socket = FakeWebSocket(messages=[
            {"text": "not json"},
            {"text": '{"type":"bogus_type","protocol_version":"1.0","session_id":"s-1","turn_id":"t-1"}'},
            {"text": '{"type":"user_text","protocol_version":"1.0","session_id":"s-1","turn_id":"t-1","text":""}'},
            {"text": ping},
        ])
        asyncio.run(websocket_router.audio_websocket_endpoint(socket))

        errors = [m for m in socket.sent_json if m.get("type") == "error"]
        self.assertEqual(len(errors), 3)
        for error in errors:
            self.assertEqual(error["code"], "INVALID_PROTOCOL_MESSAGE")
            self.assertNotIn("pydantic", error["message"].lower())
            self.assertNotIn("validation", error["message"].lower())
        # Session survived: the ping after the bad messages got a pong.
        self.assertTrue(any(m.get("type") == "pong" for m in socket.sent_json))
        self.assertIsNone(socket.close_code)


class VoiceUnavailableWarningTests(unittest.TestCase):
    def test_b2_missing_provider_keys_produce_visible_errors_once(self):
        orchestrator = object.__new__(PipelineOrchestrator)
        orchestrator.turn_id = "t-1"
        orchestrator._voice_unavailable_warned = False
        orchestrator.vad = SimpleNamespace(available=True)
        orchestrator.stt = SimpleNamespace(is_configured=False)
        orchestrator.tts = SimpleNamespace(is_configured=False)
        orchestrator._session_id = lambda: "s-1"
        sent = []

        async def capture(event):
            sent.append(event)

        orchestrator._send_event = capture
        asyncio.run(orchestrator._warn_voice_unavailable())
        asyncio.run(orchestrator._warn_voice_unavailable())

        self.assertEqual([e.code for e in sent], ["STT_NOT_CONFIGURED", "TTS_NOT_CONFIGURED"])


class VadBlockerTests(unittest.TestCase):
    def test_b1_vad_preload_succeeds_and_reports_available(self):
        VADService._model_cache = None
        VADService._utils_cache = None
        self.assertTrue(VADService.preload_model())
        service = object.__new__(VADService)
        service.model = VADService._model_cache
        self.assertTrue(service.available)

    def test_b1_readyz_is_degraded_when_vad_unavailable(self):
        from backend.core.lifecycle import runtime_resources
        from backend.main import readiness_check

        original_ready = runtime_resources.ready
        original_deps = dict(runtime_resources.dependencies)
        try:
            runtime_resources.ready = True
            runtime_resources.dependencies = {"vad_model": "unavailable"}
            response = asyncio.run(readiness_check())
            self.assertEqual(response.status_code, 503)
        finally:
            runtime_resources.ready = original_ready
            runtime_resources.dependencies = original_deps


class FrontendBlockerTests(unittest.TestCase):
    def test_b3_playback_queue_uses_server_sample_rate(self):
        source = (ROOT / "frontend/static/audio-client.js").read_text()
        self.assertIn("new window.VoicePlaybackQueue(this.context, 16000)", source)
        self.assertNotIn("VoicePlaybackQueue(this.context, this.context.sampleRate)", source)

    def test_b4_clear_history_calls_session_route_and_checks_success(self):
        source = (ROOT / "frontend/static/app_modular.js").read_text()
        self.assertIn("/api/v1/memory/${encodeURIComponent(sessionId)}/forget", source)
        self.assertIn("if (!resp.ok)", source)
        self.assertNotIn("fetch('/api/v1/memory/forget'", source)


if __name__ == "__main__":
    unittest.main()
