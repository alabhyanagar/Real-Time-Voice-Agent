"""Regression tests for the 2026-12-21 live-run regression report.

User demands: old interface restored, manual Stop Speaking only
(automatic barge-in stays OFF — background noise kept interrupting),
and the assistant must answer again.
"""

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from backend.core.config import Settings
from backend.services.pipeline_orchestrator import PipelineOrchestrator


def run(coro):
    return asyncio.run(coro)


def make_orchestrator(state="LISTENING"):
    orch = object.__new__(PipelineOrchestrator)
    orch.state = state
    orch.current_task = None
    orch._stt_audio_seconds = 0.0
    orch._send_lock = asyncio.Lock()
    orch.sent_audio = []

    class FakeSTT:
        is_configured = True
        is_connected = True

        async def send_audio(self, chunk):
            orch.sent_audio.append(chunk)

    orch.stt = FakeSTT()
    orch.tts = SimpleNamespace(is_configured=True, cancel=lambda: None)
    orch.llm = SimpleNamespace(is_configured=True)
    orch._warn_voice_unavailable = AsyncMock()
    orch._send_state = AsyncMock()

    async def fake_set_state(new_state):
        orch.state = new_state.upper()

    orch._set_state = fake_set_state
    return orch


class BargeInDefaultTests(unittest.TestCase):
    def test_automatic_barge_in_off_by_default(self):
        # Deliberate product choice: manual Stop Speaking button only.
        self.assertFalse(Settings().BARGE_IN_ENABLED)


class AudioForwardingTests(unittest.TestCase):
    def test_vad_error_still_forwards_audio_to_stt(self):
        orch = make_orchestrator()

        class BrokenVAD:
            available = True
            turn_detector = SimpleNamespace(process=lambda p: None, speaking=False, reset=lambda: None)

            def process_chunk(self, chunk):
                raise RuntimeError("onnx exploded")

        orch.vad = BrokenVAD()
        run(orch.handle_audio_chunk(b"\x00\x01" * 320))
        self.assertEqual(len(orch.sent_audio), 1)

    def test_stuck_processing_state_recovers_and_forwards(self):
        orch = make_orchestrator(state="PROCESSING")
        orch.vad = SimpleNamespace(
            available=True,
            process_chunk=lambda chunk: 0.9,
            turn_detector=SimpleNamespace(process=lambda p: None, speaking=True, reset=lambda: None),
        )
        run(orch.handle_audio_chunk(b"\x00\x01" * 320))
        self.assertEqual(orch.state, "LISTENING")
        self.assertEqual(len(orch.sent_audio), 1)

    def test_audio_not_forwarded_while_speaking_barge_in_off(self):
        # Manual-stop design: while the assistant speaks, mic audio must
        # not trigger automatic interruption or a new turn.
        orch = make_orchestrator(state="SPEAKING")

        async def never():
            await asyncio.sleep(60)

        async def scenario():
            orch.current_task = asyncio.create_task(never())
            orch.vad = SimpleNamespace(
                available=True,
                process_chunk=lambda chunk: 0.99,
                turn_detector=SimpleNamespace(process=lambda p: None, speaking=True, reset=lambda: None),
            )
            await orch.handle_audio_chunk(b"\x00\x01" * 320)
            orch.current_task.cancel()

        run(scenario())
        self.assertEqual(orch.sent_audio, [])


if __name__ == "__main__":
    unittest.main()
