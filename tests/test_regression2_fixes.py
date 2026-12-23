"""Regression tests for the second 2026-12-21 live-voice debug round.

Findings: streamed delta text lost its spaces (protocol strip), audio
frames counted toward the control-message rate limit (200 msg/s kills a
12,000/min limit in ~60 s), frontend reconnect dropped the mic, and a
dead Deepgram connection silently swallowed speech.
"""

import asyncio
import pathlib
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from backend.protocol.messages import ResponseTextDeltaEvent, TranscriptEvent
from backend.services.pipeline_orchestrator import PipelineOrchestrator

ROOT = pathlib.Path(__file__).resolve().parents[1]


class TestDeltaSpacing(unittest.TestCase):
    def test_delta_text_keeps_leading_space(self):
        event = ResponseTextDeltaEvent(
            session_id="s", turn_id="t", response_id="r",
            text=" How can I help?", is_final=False,
        )
        self.assertEqual(event.text, " How can I help?")
        joined = "Hello!" + event.text
        self.assertEqual(joined, "Hello! How can I help?")

    def test_transcript_text_not_stripped(self):
        event = TranscriptEvent(session_id="s", turn_id="t", text=" hello ", is_final=True)
        self.assertEqual(event.text, " hello ")


class TestAudioRateLimitExemption(unittest.TestCase):
    def test_router_exempts_audio_frames_from_rate_limit(self):
        source = (ROOT / "backend/routers/websocket_router.py").read_text()
        self.assertIn("_is_audio_meta", source)
        self.assertIn('"bytes" not in message', source)


class TestFrontendMicReconnect(unittest.TestCase):
    def test_reconnect_preserves_mic_intent(self):
        source = (ROOT / "frontend/static/app_modular.js").read_text()
        self.assertIn("connect({ withMic: micDesired })", source)
        self.assertNotIn("connect({ withMic: false });\n    }, delay)", source)


class TestSttReconnect(unittest.TestCase):
    def test_dead_stt_reconnects_while_listening(self):
        async def scenario():
            orch = object.__new__(PipelineOrchestrator)
            orch.state = "LISTENING"
            orch.current_task = None
            orch._stt_audio_seconds = 0.0
            orch._closed = False
            orch._stt_reconnect_at = 0.0
            orch._stt_reconnect_task = None
            orch._audio_frames_received = 0
            orch._audio_frames_forwarded = 0
            orch._audio_max_rms = 0.0
            orch._audio_max_vad = 0.0
            orch._warn_voice_unavailable = AsyncMock()
            orch.vad = SimpleNamespace(
                available=True,
                process_chunk=lambda chunk: 0.1,
                turn_detector=SimpleNamespace(process=lambda p: None, speaking=False),
            )

            class FakeSTT:
                is_configured = True
                is_connected = False
                connect_calls = 0

                async def connect(self):
                    FakeSTT.connect_calls += 1
                    self.is_connected = True

                async def send_audio(self, chunk):
                    pass

            orch.stt = FakeSTT()
            await orch.handle_audio_chunk(b"\x00\x10" * 320)
            await asyncio.sleep(0.05)
            return FakeSTT.connect_calls

        self.assertEqual(asyncio.run(scenario()), 1)


if __name__ == "__main__":
    unittest.main()
