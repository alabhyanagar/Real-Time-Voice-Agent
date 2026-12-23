import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from backend.core.config import settings
from backend.sessions.session_state import ALLOWED_TRANSITIONS, SessionState
from backend.services import stt_service
from backend.services.llm_service import LLMService


class SttConfigTests(unittest.TestCase):
    def test_keyterms_and_hints_parsed(self):
        self.assertEqual(settings.STT_LANGUAGE_HINTS, "en,hi")
        src = open(stt_service.__file__).read()
        self.assertIn('connect_kwargs["keyterm"] = keyterms', src)
        self.assertIn("language_hint=hints", src)

    def test_listening_to_speaking_allowed(self):
        self.assertIn(SessionState.SPEAKING, ALLOWED_TRANSITIONS[SessionState.LISTENING])


class SlowStreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_slow_tool_gap_within_idle_timeout_completes(self):
        svc = LLMService.__new__(LLMService)

        async def raw(*a, **k):
            await asyncio.sleep(0.05)
            yield "done"

        svc._raw_stream = raw
        with patch.object(settings, "PROVIDER_TURN_TIMEOUT_SECONDS", 1.0), \
             patch.object(settings, "PROVIDER_TURN_TOTAL_TIMEOUT_SECONDS", 5.0):
            out = [t async for t in svc.stream_response([])]
        self.assertEqual(out, ["done"])

    async def test_total_cap_enforced(self):
        svc = LLMService.__new__(LLMService)

        async def raw(*a, **k):
            while True:
                await asyncio.sleep(0.02)
                yield "x"

        svc._raw_stream = raw
        with patch.object(settings, "PROVIDER_TURN_TIMEOUT_SECONDS", 1.0), \
             patch.object(settings, "PROVIDER_TURN_TOTAL_TIMEOUT_SECONDS", 0.05):
            with self.assertRaises(Exception):
                [t async for t in svc.stream_response([])]


class ConfirmationStateTests(unittest.IsolatedAsyncioTestCase):
    async def test_speak_text_from_listening(self):
        from backend.services.pipeline_orchestrator import PipelineOrchestrator
        orch = PipelineOrchestrator.__new__(PipelineOrchestrator)
        orch.state = "LISTENING"
        orch.turn_id = "t1"
        orch.conversation_history = []
        orch.session = SimpleNamespace(user_id="u", generation_id="g", state=SessionState.LISTENING)
        orch.session.transition = lambda target: setattr(orch.session, "state", target)
        orch.memory = SimpleNamespace(
            set_session_state=lambda *a, **k: asyncio.sleep(0),
            append_turn=lambda *a, **k: asyncio.sleep(0),
        )
        sent = []
        orch._send_event = lambda e: sent.append(e) or asyncio.sleep(0)
        orch._safe_send_bytes = lambda b: asyncio.sleep(0)
        orch._session_id = lambda: "s1"

        async def tts_stream(_):
            yield b"\x00\x01" * 100

        orch.tts = SimpleNamespace(stream_audio_from_text=tts_stream)
        await orch._speak_text("Email sent.", turn_id="t1")
        self.assertEqual(orch.state, "LISTENING")
        self.assertTrue(sent)


if __name__ == "__main__":
    unittest.main()
