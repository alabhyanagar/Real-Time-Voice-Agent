"""Regression tests for the 2026-12-21 minor bug fixes."""

import asyncio
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from backend.main import app
from backend.protocol import parse_event, serialize_event
from backend.protocol.messages import HelloAckEvent
from backend.services.pipeline_orchestrator import PipelineOrchestrator

ROOT = Path(__file__).resolve().parents[1]


def _receive_until(ws, wanted, limit=20):
    for _ in range(limit):
        msg = ws.receive_json()
        if msg.get("type") == wanted:
            return msg
    raise AssertionError(f"never received {wanted}")


class HelloAckTests(unittest.TestCase):
    def test_hello_ack_is_a_valid_server_event(self):
        ack = HelloAckEvent(session_id="s1", turn_id="t1", resumed=True)
        parsed = parse_event(serialize_event(ack), direction="server")
        self.assertEqual(parsed.type, "hello_ack")
        self.assertTrue(parsed.resumed)

    def test_fresh_hello_acknowledged_not_resumed(self):
        with TestClient(app) as client:
            with client.websocket_connect("/api/v1/ws/audio") as ws:
                ready = _receive_until(ws, "ready")
                ws.send_json({
                    "type": "hello", "protocol_version": "1.0",
                    "session_id": ready["session_id"], "turn_id": "t1",
                    "client_name": "web",
                })
                ack = _receive_until(ws, "hello_ack")
                self.assertFalse(ack["resumed"])
                self.assertEqual(ack["session_id"], ready["session_id"])

    def test_resume_hello_acknowledged_as_resumed(self):
        with TestClient(app) as client:
            with client.websocket_connect("/api/v1/ws/audio?session_id=minor-resume-1") as ws:
                ready = _receive_until(ws, "ready")
                self.assertEqual(ready["session_id"], "minor-resume-1")
                ws.send_json({
                    "type": "hello", "protocol_version": "1.0",
                    "session_id": "minor-resume-1", "turn_id": "t1",
                    "client_name": "web", "resume_token": "minor-resume-1",
                })
                ack = _receive_until(ws, "hello_ack")
                self.assertTrue(ack["resumed"])

    def test_frontend_only_sends_resume_token_for_prior_session(self):
        js = (ROOT / "frontend/static/app_modular.js").read_text()
        self.assertIn("priorSessionId", js)
        self.assertNotIn("resume_token: state.reconnectId", js)


class FinalDeltaTests(unittest.TestCase):
    def test_final_delta_is_empty_terminator_not_duplicate(self):
        events = []

        async def scenario():
            orch = PipelineOrchestrator.__new__(PipelineOrchestrator)
            orch.websocket = SimpleNamespace(scope={"voice_session_id": "s-minor", "voice_sequence": 0})
            orch.session = SimpleNamespace(
                session_id="s-minor", user_id="u-minor", generation_id="g-minor",
                granted_scopes=frozenset(), tenant_id="u-minor",
            )
            orch.turn_id = "t-minor"
            orch.response_id = "r-minor"
            orch._sequence = 0
            orch.state = "PROCESSING"
            orch.accumulated_transcript = "hi"
            orch.conversation_history = [{"role": "user", "content": "hi"}]
            orch.current_task = None
            orch._quota_counted_turn = None
            orch._turn_started_at = 0.0
            orch._pending_confirmations = {}
            orch.memory = SimpleNamespace(
                is_cancelled=AsyncMock(return_value=False), append_turn=AsyncMock(),
            )
            orch.rag = SimpleNamespace(
                retrieve=AsyncMock(return_value={"context": [], "results": [], "citations": []})
            )

            async def llm_stream(*_a, **_k):
                yield "Hello"
                yield "world."

            orch.llm = SimpleNamespace(stream_response=llm_stream, is_configured=True)

            async def tts_stream(text_iter):
                async for _ in text_iter:
                    pass
                if False:
                    yield b""

            orch.tts = SimpleNamespace(stream_audio_from_text=tts_stream, is_configured=False)

            async def fake_send(payload):
                events.append(payload)

            async def fake_set_state(state):
                orch.state = state

            orch._safe_send_json = fake_send
            orch._safe_send_bytes = AsyncMock()
            orch._set_state = fake_set_state
            await orch.generate_and_stream_response()

        asyncio.run(scenario())
        deltas = [e for e in events if e.get("type") == "response_text_delta"]
        streamed = "".join(e["text"] for e in deltas if not e.get("is_final"))
        finals = [e for e in deltas if e.get("is_final")]
        self.assertEqual(streamed, "Helloworld.")  # protocol strips token whitespace
        self.assertEqual(len(finals), 1)
        self.assertEqual(finals[0]["text"], "")


class PackagingAndDocsTests(unittest.TestCase):
    def test_cryptography_is_explicit_dependency(self):
        req = (ROOT / "backend/requirements.txt").read_text()
        self.assertRegex(req, r"(?m)^cryptography>=")

    def test_cpu_requirements_point_at_cpu_index(self):
        cpu = (ROOT / "backend/requirements-cpu.txt").read_text()
        self.assertIn("download.pytorch.org/whl/cpu", cpu)
        self.assertIn("-r requirements.txt", cpu)

    def test_readme_links_resolve(self):
        readme = (ROOT / "README.md").read_text()
        for target in re.findall(r"\]\(([^)]+)\)", readme):
            if target.startswith(("http://", "https://", "#")):
                continue
            self.assertTrue((ROOT / target).exists(), f"broken README link: {target}")
        self.assertIn("requirements-cpu.txt", readme)
        self.assertNotIn("Steps 0–16 are complete", readme)


class CdnHardeningTests(unittest.TestCase):
    def test_pages_pin_tailwind_with_sri_and_fallback(self):
        for page in ("index.html", "privacy.html", "support.html"):
            html = (ROOT / "frontend" / page).read_text()
            self.assertIn("https://cdn.tailwindcss.com/3.4.17", html, page)
            self.assertIn('integrity="sha384-', html, page)
            self.assertIn('crossorigin="anonymous"', html, page)
            self.assertIn("/static/fallback.css", html, page)
        self.assertTrue((ROOT / "frontend/static/fallback.css").exists())

    def test_csp_header_and_page_load(self):
        with TestClient(app) as client:
            resp = client.get("/")
            self.assertEqual(resp.status_code, 200)
            csp = resp.headers.get("content-security-policy", "")
            self.assertIn("default-src 'self'", csp)
            self.assertIn("https://cdn.tailwindcss.com", csp)
            self.assertEqual(client.get("/static/fallback.css").status_code, 200)


class AlreadyFixedMinorsTests(unittest.TestCase):
    def test_capabilities_report_unconfigured_providers(self):
        with TestClient(app) as client:
            cap = client.get("/api/v1/capabilities").json()
            for key in ("llm_configured", "stt_configured", "tts_configured"):
                self.assertIn(key, cap)
        js = (ROOT / "frontend/static/app_modular.js").read_text()
        self.assertIn("not configured", js)

    def test_rag_upload_returns_chunks_added(self):
        with TestClient(app) as client:
            resp = client.post("/api/v1/rag/documents", json={
                "filename": "minor-test.txt",
                "text": "Zorblax bananas are yellow. " * 20,
                "source_id": "minor-test-doc",
            })
            self.assertEqual(resp.status_code, 200, resp.text)
            body = resp.json()
            self.assertIn("chunks_added", body)
            self.assertGreaterEqual(body["chunks_added"], 1)
            client.delete("/api/v1/rag/documents/minor-test-doc")


if __name__ == "__main__":
    unittest.main()
