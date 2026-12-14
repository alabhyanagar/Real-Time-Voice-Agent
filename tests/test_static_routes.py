import unittest
from fastapi.testclient import TestClient

from backend.main import app


class StaticRoutesTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_index_route(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Real-Time Multimodal Voice Agent", response.text)
        self.assertIn("[hidden] { display: none !important; }", response.text)
        self.assertNotIn('id="confirmation-modal" class="fixed inset-0 bg-slate-950/80 backdrop-blur-sm z-50 flex', response.text)
        self.assertIn('id="transcript-log" class="text-sm text-slate-300 space-y-2.5 flex-1 overflow-y-auto', response.text)

    def test_privacy_route(self):
        response = self.client.get("/privacy")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Privacy Policy", response.text)
        self.assertIn("Human-in-the-Loop Confirmation", response.text)

    def test_support_route(self):
        response = self.client.get("/support")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Application Support", response.text)

    def test_capabilities_endpoint_returns_runtime_summary(self):
        response = self.client.get("/api/v1/capabilities")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("tools_enabled", data)
        self.assertIn("active_tools", data)
        self.assertIn("web_search_mode", data)
        self.assertIn("google_oauth_configured", data)

    def test_google_oauth_status_endpoint(self):
        response = self.client.get("/api/v1/oauth/google/status")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("configured", data)
        self.assertIn("connected", data)
        self.assertIsInstance(data["scopes"], list)

    def test_app_modular_handles_audio_flush_before_generation_filter(self):
        response = self.client.get("/static/app_modular.js")
        self.assertEqual(response.status_code, 200)
        js = response.text
        self.assertLess(
            js.index("if (data.type === 'audio_flush')"),
            js.index("if (protocol && !protocol.accepts(data))"),
        )


if __name__ == "__main__":
    unittest.main()
