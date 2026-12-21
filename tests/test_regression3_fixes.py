"""Regression tests for the third 2026-12-21 live-voice debug round.

User log proved the browser streamed exact digital silence
(max_rms=0.0000 over 1500 forwarded frames) while backend/Deepgram were
healthy. Fixes: frontend silence detection with a clear UI warning,
mic diagnostics via the existing client_metrics protocol event,
browser-default microphone unless the user explicitly picks one, and
dropping the forced 16 kHz capture constraint (worklet resamples).
"""

import json
import pathlib
import subprocess
import unittest

from backend.protocol import parse_event

ROOT = pathlib.Path(__file__).resolve().parents[1]


def read(rel):
    return (ROOT / rel).read_text()


class TestSilenceDetection(unittest.TestCase):
    def test_frontend_monitors_rms_and_warns(self):
        source = read("frontend/static/app_modular.js")
        self.assertIn("function frameRms", source)
        self.assertIn("SILENCE_WARN_AFTER_MS = 3000", source)
        self.assertIn("monitorSilence(buffer)", source)
        self.assertIn("No sound is coming from the microphone", source)
        self.assertIn("silence_detected", source)

    def test_frame_rms_logic_in_node(self):
        # Extract frameRms and run it: silence -> 0, loud tone -> > threshold.
        source = read("frontend/static/app_modular.js")
        start = source.index("function frameRms")
        end = source.index("\n}\n", start) + 3
        script = source[start:end] + """
const silent = new Int16Array(320).buffer;
const loud = new Int16Array(320).fill(16384).buffer;
console.log(JSON.stringify({silent: frameRms(silent), loud: frameRms(loud)}));
"""
        out = subprocess.run(
            ["node", "-e", script], capture_output=True, text=True, timeout=30
        )
        self.assertEqual(out.returncode, 0, out.stderr)
        result = json.loads(out.stdout.strip())
        self.assertEqual(result["silent"], 0)
        self.assertGreater(result["loud"], 0.0005)


class TestDeviceHandling(unittest.TestCase):
    def test_system_default_unless_explicit_choice(self):
        source = read("frontend/static/app_modular.js")
        self.assertIn("System default microphone", source)
        self.assertIn("explicitDeviceId", source)
        self.assertIn("audio.start(explicitDeviceId)", source)
        # Never adopt the raw select value (first enumerated device) on connect.
        self.assertNotIn("audio.start(deviceSelect?.value", source)

    def test_no_forced_16khz_capture_constraint(self):
        source = read("frontend/static/audio-client.js")
        self.assertNotIn("sampleRate: 16000,", source)
        # Worklet still resamples to 16 kHz for the server.
        self.assertIn("targetSampleRate: 16000", source)

    def test_track_mute_and_diagnostics_surfaced(self):
        source = read("frontend/static/audio-client.js")
        self.assertIn("track.onmute", source)
        self.assertIn("trackDiagnostics()", source)
        self.assertIn("mic_track_label", source)
        self.assertIn("track.enabled = !this.muted", source)


class TestClientMetricsDiagnostics(unittest.TestCase):
    def test_client_metrics_event_parses(self):
        event = parse_event(
            json.dumps(
                {
                    "type": "client_metrics",
                    "protocol_version": "1.0",
                    "session_id": "s1",
                    "turn_id": "t1",
                    "sequence": 1,
                    "metrics": {
                        "mic_event": "silence_detected",
                        "mic_track_label": "Microphone (Realtek(R) Audio)",
                        "mic_track_muted": 0,
                        "mic_silent_ms": 3000,
                    },
                }
            ),
            direction="client",
        )
        self.assertEqual(event.type, "client_metrics")
        self.assertEqual(event.metrics["mic_event"], "silence_detected")

    def test_router_logs_client_metrics(self):
        source = read("backend/routers/websocket_router.py")
        self.assertIn('event.type == "client_metrics"', source)
        self.assertIn("Client metrics session=%s", source)


class TestInterfaceUntouched(unittest.TestCase):
    def test_no_interface_html_changes_in_this_round(self):
        # HTML must stay byte-identical to base 48ad318; guard the markers
        # of the reverted interface (no fallback.css / SRI regression).
        for rel in ("frontend/index.html", "frontend/privacy.html", "frontend/support.html"):
            source = read(rel)
            self.assertNotIn("fallback.css", source)
            self.assertNotIn('crossorigin="anonymous"', source)


if __name__ == "__main__":
    unittest.main()
