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


if __name__ == "__main__":
    unittest.main()
