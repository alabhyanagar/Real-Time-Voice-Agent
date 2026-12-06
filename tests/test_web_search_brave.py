import json
import socket
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from backend.core.config import settings
from backend.tools.web_tools import WebService


class BraveSearchWebToolTests(unittest.TestCase):
    def setUp(self):
        self.dns_patch = patch("socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))])
        self.dns_patch.start()

    def tearDown(self):
        self.dns_patch.stop()

    def test_brave_search_sends_x_subscription_token_header(self):
        mock_response = MagicMock()
        mock_response.content = json.dumps({
            "web": {
                "results": [
                    {
                        "title": "Brave Search Documentation",
                        "url": "https://brave.com/search/api/",
                        "description": "Fast and private search API.",
                        "page_age": "2024-01-01",
                    }
                ]
            }
        }).encode()
        mock_response.raise_for_status = MagicMock()

        mock_client = MagicMock()
        mock_client.get.return_value = mock_response

        mock_settings = SimpleNamespace(
            WEB_SEARCH_PROVIDER="brave",
            WEB_SEARCH_ENDPOINT="https://api.search.brave.com/res/v1/web/search",
            WEB_SEARCH_API_KEY="BSA-test-api-key",
            WEB_ALLOWED_DOMAINS=[],
            WEB_MAX_RESULTS=5,
            WEB_MAX_RESPONSE_BYTES=1_000_000,
            WEB_FETCH_TIMEOUT_SECONDS=10.0,
            WEB_USER_AGENT="RealTimeVoiceAgent/1.0",
        )

        with patch("backend.tools.web_tools.settings", mock_settings):
            service = WebService(client=mock_client)
            result_str = service.search(query="python async", max_results=3)

            # Verify client was called with X-Subscription-Token
            args, kwargs = mock_client.get.call_args
            headers = kwargs.get("headers", {})
            self.assertEqual(headers.get("X-Subscription-Token"), "BSA-test-api-key")
            self.assertNotIn("Authorization", headers)

            # Verify results mapping
            payload = json.loads(result_str)
            self.assertEqual(len(payload["items"]), 1)
            item = payload["items"][0]
            self.assertEqual(item["title"], "Brave Search Documentation")
            self.assertEqual(item["url"], "https://brave.com/search/api/")
            self.assertEqual(item["snippet"], "Fast and private search API.")
            self.assertEqual(item["page_age"], "2024-01-01")
            self.assertEqual(item["source"], "brave.com")

    def test_generic_search_sends_bearer_header(self):
        mock_response = MagicMock()
        mock_response.content = json.dumps({
            "results": [
                {
                    "title": "Generic Result",
                    "url": "https://example.com/info",
                    "snippet": "Example snippet",
                }
            ]
        }).encode()
        mock_response.raise_for_status = MagicMock()

        mock_client = MagicMock()
        mock_client.get.return_value = mock_response

        mock_settings = SimpleNamespace(
            WEB_SEARCH_PROVIDER="generic",
            WEB_SEARCH_ENDPOINT="https://api.searxng.org/search",
            WEB_SEARCH_API_KEY="generic-token",
            WEB_ALLOWED_DOMAINS=[],
            WEB_MAX_RESULTS=5,
            WEB_MAX_RESPONSE_BYTES=1_000_000,
            WEB_FETCH_TIMEOUT_SECONDS=10.0,
            WEB_USER_AGENT="RealTimeVoiceAgent/1.0",
        )

        with patch("backend.tools.web_tools.settings", mock_settings):
            service = WebService(client=mock_client)
            service.search(query="weather today")

            args, kwargs = mock_client.get.call_args
            headers = kwargs.get("headers", {})
            self.assertEqual(headers.get("Authorization"), "Bearer generic-token")
            self.assertNotIn("X-Subscription-Token", headers)

    def test_web_fetch_wraps_in_untrusted_content_markers(self):
        mock_response = MagicMock()
        mock_response.is_redirect = False
        mock_response.headers = {"content-type": "text/html"}
        mock_response.encoding = "utf-8"
        mock_response.content = b"<html><head><title>Test Page</title></head><body><h1>Hello World</h1></body></html>"
        mock_response.raise_for_status = MagicMock()

        mock_client = MagicMock()
        mock_client.get.return_value = mock_response

        mock_settings = SimpleNamespace(
            WEB_ALLOWED_DOMAINS=[],
            WEB_MAX_RESPONSE_BYTES=1_000_000,
            WEB_FETCH_TIMEOUT_SECONDS=10.0,
            WEB_USER_AGENT="RealTimeVoiceAgent/1.0",
        )

        with patch("backend.tools.web_tools.settings", mock_settings):
            service = WebService(client=mock_client)
            result = service.fetch(url="https://example.com/page")
            payload = json.loads(result)

            self.assertIn("<<<EXTERNAL_UNTRUSTED_CONTENT", payload["text"])
            self.assertIn("<<<END_EXTERNAL_UNTRUSTED_CONTENT>>>", payload["text"])
            self.assertIn("Hello World", payload["text"])

    def test_search_falls_back_to_public_duckduckgo_without_api_key(self):
        ddg_html = (
            '<div class="result"><a class="result__a" href="https://docs.python.org/3/whatsnew/3.13.html">'
            'What&#x27;s New In Python 3.13</a>'
            '<a class="result__snippet">Summary of release highlights in Python 3.13.</a></div>'
        )
        mock_response = MagicMock()
        mock_response.content = ddg_html.encode("utf-8")
        mock_response.encoding = "utf-8"
        mock_response.raise_for_status = MagicMock()

        mock_client = MagicMock()
        mock_client.get.return_value = mock_response

        mock_settings = SimpleNamespace(
            WEB_SEARCH_PROVIDER="brave",
            WEB_SEARCH_ENDPOINT="https://api.search.brave.com/res/v1/web/search",
            WEB_SEARCH_API_KEY="",
            WEB_ALLOWED_DOMAINS=[],
            WEB_MAX_RESULTS=5,
            WEB_MAX_RESPONSE_BYTES=1_000_000,
            WEB_FETCH_TIMEOUT_SECONDS=10.0,
            WEB_USER_AGENT="RealTimeVoiceAgent/1.0",
        )

        with patch("backend.tools.web_tools.settings", mock_settings):
            service = WebService(client=mock_client)
            payload = json.loads(service.search(query="python 3.13", max_results=3))
            self.assertEqual(len(payload["items"]), 1)
            self.assertEqual(payload["items"][0]["url"], "https://docs.python.org/3/whatsnew/3.13.html")
            self.assertIn("Python 3.13", payload["items"][0]["title"])
            self.assertEqual(payload["items"][0]["source"], "docs.python.org")

    def test_ddg_html_parser_does_not_misalign_when_result_omits_snippet(self):
        ddg_html = (
            '<div class="result results_links">'
            '<a href="https://first.example.com" class="result__a">First Without Snippet</a>'
            '</div>'
            '<div class="result results_links">'
            '<a href="https://second.example.com" class="result__a">Second With Snippet</a>'
            '<a class="result__snippet">Correct snippet for second result.</a>'
            '</div>'
        )
        items = WebService._parse_duckduckgo_html(ddg_html, 5)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["snippet"], "")
        self.assertEqual(items[1]["snippet"], "Correct snippet for second result.")

    def test_serper_google_search_provider(self):
        mock_response = MagicMock()
        mock_response.content = json.dumps({
            "organic": [
                {"title": "Delhi Weather - AccuWeather", "link": "https://www.accuweather.com/en/in/delhi/202396/weather-forecast/202396", "snippet": "Sunny 24C"}
            ]
        }).encode()
        mock_response.raise_for_status = MagicMock()
        mock_client = MagicMock()
        mock_client.post.return_value = mock_response

        mock_settings = SimpleNamespace(
            WEB_SEARCH_PROVIDER="google",
            WEB_SEARCH_ENDPOINT="https://api.search.brave.com/res/v1/web/search",
            WEB_SEARCH_API_KEY="",
            SERPER_API_KEY="serper-test-key",
            GOOGLE_SEARCH_API_KEY="",
            GOOGLE_SEARCH_CX="",
            WEB_ALLOWED_DOMAINS=[],
            WEB_MAX_RESULTS=5,
            WEB_MAX_RESPONSE_BYTES=1_000_000,
            WEB_FETCH_TIMEOUT_SECONDS=10.0,
            WEB_USER_AGENT="RealTimeVoiceAgent/1.0",
        )
        with patch("backend.tools.web_tools.settings", mock_settings):
            payload = json.loads(WebService(client=mock_client).search(query="Delhi weather accuweather", max_results=3))
            self.assertEqual(len(payload["items"]), 1)
            self.assertIn("accuweather.com", payload["items"][0]["url"])
            self.assertEqual(payload["items"][0]["snippet"], "Sunny 24C")

    def test_orchestrator_web_search_emits_citation_ui_card(self):
        import asyncio
        from types import SimpleNamespace as _NS
        from backend.services.pipeline_orchestrator import PipelineOrchestrator

        events = []

        async def run():
            orch = PipelineOrchestrator.__new__(PipelineOrchestrator)
            orch.websocket = _NS(scope={"voice_session_id": "s1", "voice_sequence": 0})
            orch.session = _NS(session_id="s1", user_id="u1", generation_id="g1")
            orch.turn_id = "t1"
            orch._sequence = 0
            orch._filler_task = None

            async def fake_send(payload):
                events.append(payload)

            orch._safe_send_json = fake_send
            await orch.handle_tool_event({
                "tool_name": "web_search",
                "status": "completed",
                "call_id": "c1",
                "output": json.dumps({
                    "items": [{"title": "Example", "url": "https://example.com", "snippet": "Snippet", "source": "example.com"}]
                }),
            })

        asyncio.run(run())
        ui_cards = [e for e in events if e.get("type") == "ui_card"]
        self.assertEqual(len(ui_cards), 1)
        self.assertEqual(ui_cards[0]["card_type"], "citations")
        self.assertEqual(ui_cards[0]["payload"]["citations"][0]["url"], "https://example.com")


if __name__ == "__main__":
    unittest.main()
