"""Regression tests for the 2026-12-21 major bug fixes (M1-M9)."""

import asyncio
import base64
import io
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from backend.core.local_state import SqliteStateStore
from backend.core.quota_manager import QuotaManager
from backend.main import app
from backend.memory.rag import DocumentIngestor, RAGRetriever, RAGStore
from backend.memory.redis_window import RedisMemoryWindow
from backend.routers import websocket_router
from backend.services.llm_service import LLMService, ProviderTurnError
from backend.services.pipeline_orchestrator import PipelineOrchestrator
from backend.services.tts_service import TTSProviderError, TTSService
from backend.sessions.session_manager import SessionManager

ROOT = Path(__file__).resolve().parents[1]


def run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------- M1
class ProviderTimeoutTests(unittest.TestCase):
    def test_m1_llm_stream_times_out_visibly(self):
        service = object.__new__(LLMService)
        service.model = object()
        service.tools_enabled = False

        class HangingGraph:
            async def astream(self, *_a, **_k):
                await asyncio.sleep(60)
                yield "never"

        service.graph = HangingGraph()
        with patch("backend.services.llm_service.settings") as mock_settings:
            mock_settings.PROVIDER_TURN_TIMEOUT_SECONDS = 0.2
            mock_settings.LLM_PROVIDER = "groq"

            async def collect():
                return [t async for t in service.stream_response([{"role": "user", "content": "hi"}])]

            with self.assertRaises(ProviderTurnError) as ctx:
                run(collect())
        self.assertEqual(ctx.exception.code, "PROVIDER_TIMEOUT")

    def test_m1_llm_failure_raises_instead_of_canned_text(self):
        service = object.__new__(LLMService)
        service.model = object()
        service.tools_enabled = False

        class FailingGraph:
            async def astream(self, *_a, **_k):
                raise ConnectionError("unreachable")
                yield "never"

        service.graph = FailingGraph()

        async def collect():
            return [t async for t in service.stream_response([{"role": "user", "content": "hi"}])]

        with self.assertRaises(ProviderTurnError) as ctx:
            run(collect())
        self.assertEqual(ctx.exception.code, "PROVIDER_FAILURE")

    def test_m1_tts_configured_but_failing_raises(self):
        service = TTSService.__new__(TTSService)
        service.elevenlabs_api_key = "dummy"
        service.deepgram_api_key = "dummy"
        service._cancelled = False
        service._elevenlabs_disabled = False
        service._client = None

        async def failing(_text):
            raise ConnectionError("down")
            yield b""

        service._stream_elevenlabs = failing
        service._stream_deepgram = failing

        async def collect():
            async def text_iter():
                yield "Hello there."

            return [c async for c in service.stream_audio_from_text(text_iter())]

        with self.assertRaises(TTSProviderError):
            run(collect())

    def test_m1_tts_unconfigured_stays_silent_text_only(self):
        service = TTSService.__new__(TTSService)
        service.elevenlabs_api_key = ""
        service.deepgram_api_key = ""
        service._cancelled = False
        service._elevenlabs_disabled = False
        service._client = None

        async def collect():
            async def text_iter():
                yield "Hello there."

            return [c async for c in service.stream_audio_from_text(text_iter())]

        self.assertEqual(run(collect()), [])


# ---------------------------------------------------------------- M2
class CapabilitiesMetricsTests(unittest.TestCase):
    def test_m2_capabilities_report_provider_configuration(self):
        with TestClient(app) as client:
            cap = client.get("/api/v1/capabilities").json()
        for field in ("llm_configured", "stt_configured", "tts_configured",
                      "microsoft_oauth_configured", "telemetry_enabled",
                      "metrics_recording", "rag_available"):
            self.assertIn(field, cap)

    def test_m2_metrics_require_auth_when_jwt_configured(self):
        with patch("backend.routers.metrics_router.settings") as mock_settings:
            mock_settings.ENVIRONMENT = "production"
            mock_settings.JWT_SECRET = "secret"
            with TestClient(app) as client:
                self.assertEqual(client.get("/api/v1/metrics").status_code, 401)
                self.assertEqual(client.get("/api/v1/metrics/costs").status_code, 401)

    def test_m2_metrics_record_real_turns_and_sessions(self):
        from backend.observability.metrics import MetricsCollector

        collector = MetricsCollector.__new__(MetricsCollector)
        MetricsCollector.__init__(collector)
        collector.record_session_start()
        collector.turns_completed.increment()
        collector.record_provider_success("groq")
        collector.record_frames(received=3)
        collector.record_session_end()
        snap = collector.snapshot()
        self.assertEqual(snap["sessions"]["total"], 1)
        self.assertEqual(snap["sessions"]["active"], 0)
        self.assertEqual(snap["turns"]["completed"], 1)
        self.assertEqual(snap["providers"]["groq"]["success"], 1)
        self.assertEqual(snap["audio"]["frames_received"], 3)


# ---------------------------------------------------------------- M3/M7
class QuotaAndDurabilityTests(unittest.TestCase):
    def test_m3_quota_refund_and_peek(self):
        async def scenario():
            manager = QuotaManager()
            with patch("backend.core.quota_manager.settings") as mock_settings:
                mock_settings.QUOTA_ENABLED = True
                mock_settings.QUOTA_MAX_TURNS_PER_DAY = 1
                mock_settings.LOCAL_STATE_PERSISTENCE = False
                self.assertTrue((await manager.check_turn("u1"))[0])
                self.assertFalse((await manager.peek_turn("u1"))[0])
                await manager.refund_turn("u1")
                self.assertTrue((await manager.peek_turn("u1"))[0])
                self.assertTrue((await manager.check_turn("u1"))[0])

        run(scenario())

    def test_m3_anonymous_quota_identity_is_per_session(self):
        orch = object.__new__(PipelineOrchestrator)
        orch.session = SimpleNamespace(user_id="anonymous:local", session_id="sess-a")
        orch._session_id = lambda: "sess-a"
        self.assertEqual(orch._quota_identity(), "anonymous:sess-a")
        orch.session = SimpleNamespace(user_id="user-42", session_id="sess-a")
        self.assertEqual(orch._quota_identity(), "user-42")

    def test_m7_memory_and_quota_survive_restart_via_sqlite(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "state.sqlite3")

            async def first_boot():
                store = SqliteStateStore(db)
                memory = RedisMemoryWindow(store=store)
                await memory.append_turn("anonymous:local", "sess-1", role="user",
                                         content="remember me", turn_id="t1")
                quota = QuotaManager(store=store)
                with patch("backend.core.quota_manager.settings") as mock_settings:
                    mock_settings.QUOTA_ENABLED = True
                    mock_settings.QUOTA_MAX_TURNS_PER_DAY = 50
                    mock_settings.LOCAL_STATE_PERSISTENCE = True
                    await quota.check_turn("anonymous:sess-1")
                store.close()

            async def second_boot():
                store = SqliteStateStore(db)
                memory = RedisMemoryWindow(store=store)
                snapshot = await memory.load("anonymous:local", "sess-1")
                quota = QuotaManager(store=store)
                with patch("backend.core.quota_manager.settings") as mock_settings:
                    mock_settings.QUOTA_ENABLED = True
                    mock_settings.QUOTA_MAX_TURNS_PER_DAY = 50
                    mock_settings.LOCAL_STATE_PERSISTENCE = True
                    allowed, _ = await quota.peek_turn("anonymous:sess-1")
                    # One turn already counted before the restart.
                    key = f"quota:anonymous:sess-1:{QuotaManager._today_str()}:turns"
                    count = await store.get(key)
                store.close()
                return snapshot, allowed, count

            run(first_boot())
            snapshot, allowed, count = run(second_boot())
            self.assertEqual(snapshot.messages[0]["content"], "remember me")
            self.assertTrue(allowed)
            self.assertEqual(float(count), 1.0)


# ---------------------------------------------------------------- M4
class FakeSocket:
    def __init__(self, messages=(), session_id="s-1"):
        self.client = SimpleNamespace(host="major-test")
        self.headers = {}
        self.query_params = {"session_id": session_id}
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


class SessionSecurityTests(unittest.TestCase):
    def test_m4_second_live_connection_cannot_claim_session(self):
        manager = SessionManager()
        first = manager.claim("sess", "anonymous:local")
        self.assertIsNotNone(first)
        self.assertIsNone(manager.claim("sess", "anonymous:local"))
        manager.remove("sess", first)
        self.assertIsNotNone(manager.claim("sess", "anonymous:local"))

    def test_m4_event_for_other_session_is_ignored(self):
        handled = []

        class FakeOrchestrator:
            def __init__(self, websocket, session=None):
                self.websocket = websocket
                self.session = session

            async def start(self):
                pass

            async def handle_audio_chunk(self, chunk):
                pass

            async def handle_text_input(self, text):
                handled.append(text)

            async def handle_tool_confirmation(self, cid, approved):
                pass

            async def interrupt(self, **_k):
                pass

            async def close(self):
                pass

        original = websocket_router.PipelineOrchestrator
        websocket_router.PipelineOrchestrator = FakeOrchestrator
        try:
            socket = FakeSocket(messages=[
                {"text": '{"type":"user_text","protocol_version":"1.0","session_id":"other","turn_id":"t1","text":"hijack"}'},
                {"text": '{"type":"user_text","protocol_version":"1.0","session_id":"s-1","turn_id":"t1","text":"mine"}'},
            ])
            run(websocket_router.audio_websocket_endpoint(socket))
        finally:
            websocket_router.PipelineOrchestrator = original
        self.assertEqual(handled, ["mine"])
        errors = [m for m in socket.sent_json if m.get("code") == "SESSION_ID_MISMATCH"]
        self.assertEqual(len(errors), 1)

    def test_m4_anonymous_memory_list_is_scoped_and_404s(self):
        with TestClient(app) as client:
            self.assertEqual(client.get("/api/v1/memory").status_code, 400)
            self.assertEqual(
                client.get("/api/v1/memory", params={"session_id": "no-such-session-xyz"}).status_code,
                404,
            )
            self.assertEqual(client.get("/api/v1/memory/no-such-session-xyz").status_code, 404)
            self.assertEqual(client.delete("/api/v1/memory/no-such-session-xyz").status_code, 404)
            self.assertEqual(client.post("/api/v1/memory/no-such-session-xyz/forget").status_code, 404)


# ---------------------------------------------------------------- M5
class RagTests(unittest.TestCase):
    def test_m5_irrelevant_document_not_cited_relevant_kept(self):
        async def scenario():
            import tempfile

            with tempfile.TemporaryDirectory() as tmp:
                store = RAGStore(path=str(Path(tmp) / "chroma"))
                ingestor = DocumentIngestor(store=store)
                await ingestor.ingest(
                    b"The Zorblax banana harvest festival happens every spring in the valley.",
                    filename="banana.md", user_id="u", tenant_id="u",
                )
                retriever = RAGRetriever(store=store)
                irrelevant = await retriever.retrieve(
                    "quantum chromodynamics lattice gauge theory", user_id="u", tenant_id="u"
                )
                relevant = await retriever.retrieve(
                    "When is the Zorblax banana harvest festival?", user_id="u", tenant_id="u"
                )
                return irrelevant, relevant

        irrelevant, relevant = run(scenario())
        self.assertEqual(irrelevant["results"], [])
        self.assertEqual(irrelevant["citations"], [])
        self.assertTrue(relevant["results"])

    def test_m5_delete_nonexistent_document_404(self):
        with TestClient(app) as client:
            response = client.delete("/api/v1/rag/documents/no-such-doc-xyz")
        self.assertEqual(response.status_code, 404)

    def test_m5_pdf_upload_via_base64(self):
        pypdf = pytest.importorskip("pypdf")
        writer = pypdf.PdfWriter()
        writer.add_blank_page(width=200, height=200)
        buffer = io.BytesIO()
        writer.write(buffer)
        # Blank page has no text: clean user-facing error, no jargon.
        with TestClient(app) as client:
            response = client.post("/api/v1/rag/documents", json={
                "filename": "blank.pdf",
                "content_type": "application/pdf",
                "content_base64": base64.b64encode(buffer.getvalue()).decode(),
            })
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("pypdf", response.json()["detail"])


# ---------------------------------------------------------------- M6
class OAuthPageTests(unittest.TestCase):
    def test_m6_google_popup_unconfigured_is_human_page(self):
        with TestClient(app) as client:
            response = client.get(
                "/api/v1/oauth/google/start",
                params={"scopes": "openid", "redirect": "true"},
            )
        self.assertIn("text/html", response.headers["content-type"])
        self.assertIn("not set up", response.text)
        self.assertNotIn('"detail"', response.text)

    def test_m6_microsoft_status_and_popup_page(self):
        with TestClient(app) as client:
            status = client.get("/api/v1/oauth/microsoft/status")
            self.assertEqual(status.status_code, 200)
            self.assertIn("configured", status.json())
            self.assertIn("connected", status.json())
            popup = client.get(
                "/api/v1/oauth/microsoft/start",
                params={"scopes": "User.Read", "redirect": "true"},
            )
        self.assertIn("text/html", popup.headers["content-type"])
        self.assertIn("not set up", popup.text)


# ---------------------------------------------------------------- M8/M9
class FlushAndSpeakingTests(unittest.TestCase):
    def test_m8_router_does_not_emit_second_audio_flush(self):
        source = (ROOT / "backend/routers/websocket_router.py").read_text()
        self.assertNotIn('"type": "audio_flush"', source)

    def test_m9_text_only_turn_has_no_fake_speaking(self):
        events = []
        sent_bytes = []

        async def scenario():
            orch = object.__new__(PipelineOrchestrator)
            orch.websocket = SimpleNamespace(scope={"voice_session_id": "s-9", "voice_sequence": 0})
            orch.session = SimpleNamespace(
                session_id="s-9", user_id="u-9", tenant_id="u-9",
                generation_id="g-9", granted_scopes=frozenset(),
            )
            orch.turn_id = "t-9"
            orch._sequence = 0
            orch.state = "PROCESSING"
            orch.accumulated_transcript = "hello"
            orch.conversation_history = [{"role": "user", "content": "hello"}]
            orch.current_task = None
            orch._quota_counted_turn = None
            orch._turn_started_at = 0.0
            orch._pending_confirmations = {}
            orch.memory = SimpleNamespace(
                is_cancelled=AsyncMock(return_value=False),
                append_turn=AsyncMock(),
            )
            orch.rag = SimpleNamespace(
                retrieve=AsyncMock(return_value={"context": [], "results": [], "citations": []})
            )

            async def llm_stream(*_a, **_k):
                yield "Text only reply."

            orch.llm = SimpleNamespace(stream_response=llm_stream, is_configured=True)

            async def tts_stream(text_iter):
                async for _ in text_iter:
                    pass
                if False:
                    yield b""

            orch.tts = SimpleNamespace(stream_audio_from_text=tts_stream, is_configured=False)

            async def fake_send(payload):
                events.append(payload)

            async def fake_bytes(data):
                sent_bytes.append(data)

            async def fake_set_state(state):
                orch.state = state

            orch._safe_send_json = fake_send
            orch._safe_send_bytes = fake_bytes
            orch._set_state = fake_set_state
            await orch.generate_and_stream_response()

        run(scenario())
        types = [e.get("type") for e in events]
        self.assertNotIn("audio_start", types)
        self.assertNotIn("audio_end", types)
        self.assertFalse(any(e.get("type") == "state" and e.get("state") == "speaking" for e in events))
        self.assertEqual(sent_bytes, [])
        final = [e for e in events if e.get("type") == "response_text_delta" and e.get("is_final")]
        # Final delta is an empty terminator; text arrives via streaming.
        self.assertEqual(final[-1]["text"], "")
        streamed = "".join(
            e["text"] for e in events
            if e.get("type") == "response_text_delta" and not e.get("is_final")
        )
        self.assertEqual(streamed, "Text only reply.")
        sequences = [e["sequence"] for e in events]
        self.assertEqual(sequences, sorted(sequences))
        self.assertEqual(len(sequences), len(set(sequences)))


if __name__ == "__main__":
    unittest.main()
