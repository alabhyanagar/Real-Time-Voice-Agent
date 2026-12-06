import json
import socket

import httpx
import pytest

from backend.core import config
from backend.tools.web_tools import WebService, WebToolError


def public_dns(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))])


def test_search_returns_source_metadata_and_normalizes_results(monkeypatch):
    public_dns(monkeypatch)
    monkeypatch.setattr(config.settings, "WEB_SEARCH_ENDPOINT", "https://search.example.test/api")
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"results": [{"title": "Example", "link": "https://example.com/page", "description": "A result"}]}))
    result = json.loads(WebService(httpx.Client(transport=transport)).search(query="voice agents", max_results=1))
    assert result["items"][0]["title"] == "Example"
    assert result["items"][0]["source"] == "example.com"
    assert result["retrieved_at"]


def test_fetch_extracts_text_and_rejects_private_hosts(monkeypatch):
    public_dns(monkeypatch)
    transport = httpx.MockTransport(lambda request: httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, text="<html><title>News</title><script>bad()</script><p>Hello <b>world</b></p></html>"))
    result = json.loads(WebService(httpx.Client(transport=transport)).fetch(url="https://example.com/news"))
    assert result["title"] == "News"
    assert "bad()" not in result["text"]
    assert "Hello world" in result["text"]
    with pytest.raises(WebToolError):
        WebService().fetch(url="http://127.0.0.1/admin")


def test_fetch_enforces_response_limit(monkeypatch):
    public_dns(monkeypatch)
    monkeypatch.setattr(config.settings, "WEB_MAX_RESPONSE_BYTES", 5)
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text="0123456789"))
    with pytest.raises(WebToolError, match="size limit"):
        WebService(httpx.Client(transport=transport)).fetch(url="https://example.com")


def test_fetch_bounds_extracted_text_for_llm_context(monkeypatch):
    public_dns(monkeypatch)
    long_body = "Python 3.13 release notes. " * 1000
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, headers={"content-type": "text/html"}, text=f"<html><body><p>{long_body}</p></body></html>")
    )
    result = json.loads(WebService(httpx.Client(transport=transport)).fetch(url="https://example.com/py313"))
    assert len(result["text"]) <= 4300


def test_fetch_follows_multiple_redirects_and_strips_nav(monkeypatch):
    public_dns(monkeypatch)
    hops = {"count": 0}

    def handler(request):
        hops["count"] += 1
        if str(request.url) == "http://example.com/":
            return httpx.Response(301, headers={"location": "https://example.com/"})
        if str(request.url) == "https://example.com/":
            return httpx.Response(302, headers={"location": "https://example.com/weather"})
        return httpx.Response(
            200,
            headers={"content-type": "text/html"},
            text="<html><body><nav>Menu Home</nav><main><p>Current weather is 24C Sunny.</p></main><footer>Copyright</footer></body></html>",
        )

    result = json.loads(WebService(httpx.Client(transport=httpx.MockTransport(handler))).fetch(url="http://example.com/"))
    assert hops["count"] == 3
    assert "24C Sunny" in result["text"]
    assert "Menu Home" not in result["text"]


def test_get_weather_returns_current_conditions(monkeypatch):
    from backend.tools.web_tools import WebService

    def handler(request):
        if "geocoding-api.open-meteo.com" in str(request.url):
            return httpx.Response(200, json={"results": [{"name": "New Delhi", "country": "India", "latitude": 28.61, "longitude": 77.23}]})
        return httpx.Response(200, json={"current": {"temperature_2m": 25.4, "relative_humidity_2m": 42, "wind_speed_10m": 8.5, "weather_code": 0}})

    public_dns(monkeypatch)
    data = json.loads(WebService(httpx.Client(transport=httpx.MockTransport(handler))).weather(city="Delhi"))
    assert data["city"] == "New Delhi"
    assert data["temperature_c"] == 25.4
    assert data["condition"] == "Clear sky"
