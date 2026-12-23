"""Bounded, source-aware public web search and fetch tools."""

from __future__ import annotations

import html
from html.parser import HTMLParser
import ipaddress
import json
import re
import socket
from datetime import datetime, timezone
from urllib.parse import parse_qs, unquote, urljoin, urlparse

import httpx
from langchain_core.tools import tool

from backend.core.config import settings


class WebToolError(ValueError):
    """Raised when a web request is unsafe or cannot be represented safely."""


class WebService:
    def __init__(self, client: httpx.Client | None = None):
        self.client = client

    @staticmethod
    def _validate_url(url: str, *, allowed_domains: list[str] | None = None) -> str:
        parsed = urlparse(url.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise WebToolError("Only public http(s) URLs are supported")
        if parsed.username or parsed.password:
            raise WebToolError("URLs with embedded credentials are not allowed")
        if parsed.port not in {None, 80, 443}:
            raise WebToolError("Non-standard URL ports are not allowed")
        hostname = parsed.hostname.rstrip(".").lower()
        if hostname in {"localhost", "localhost.localdomain"} or hostname.endswith(".local"):
            raise WebToolError("Local network hostnames are not allowed")
        try:
            address = ipaddress.ip_address(hostname)
            if address.is_private or address.is_loopback or address.is_link_local or address.is_reserved or address.is_multicast or address.is_unspecified:
                raise WebToolError("Private or special-use network addresses are not allowed")
        except ValueError:
            try:
                resolved = socket.getaddrinfo(hostname, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
            except OSError as exc:
                raise WebToolError("Unable to resolve public hostname") from exc
            for item in resolved:
                address = ipaddress.ip_address(item[4][0])
                if address.is_private or address.is_loopback or address.is_link_local or address.is_reserved or address.is_multicast or address.is_unspecified:
                    raise WebToolError("Hostname resolves to a private or special-use address")
        allowed = [domain.lower().lstrip(".") for domain in (allowed_domains or []) if domain.strip()]
        if allowed and not any(hostname == domain or hostname.endswith(f".{domain}") for domain in allowed):
            raise WebToolError("Domain is not in the configured web allow-list")
        return parsed.geturl()

    @staticmethod
    def _response_bytes(response: httpx.Response) -> bytes:
        raw = response.content
        if len(raw) > settings.WEB_MAX_RESPONSE_BYTES:
            raise WebToolError("Web response exceeds the configured size limit")
        return raw

    @staticmethod
    def _normalise_results(payload: object, query: str, max_results: int) -> list[dict]:
        if isinstance(payload, dict):
            candidates = (
                payload.get("results")
                or payload.get("organic")
                or payload.get("organic_results")
                or payload.get("items")
                or payload.get("web", {}).get("results", [])
            )
            if not candidates and payload.get("RelatedTopics"):
                candidates = payload["RelatedTopics"]
        else:
            candidates = []
        output: list[dict] = []
        queue = list(candidates)
        while queue:
            item = queue.pop(0)
            if not isinstance(item, dict):
                continue
            nested = item.get("Topics")
            if nested:
                queue.extend(nested)
                continue
            url = item.get("url") or item.get("link")
            if not url:
                continue
            age = item.get("page_age") or item.get("age")
            entry = {
                "title": str(item.get("title") or item.get("name") or url)[:300],
                "url": str(url),
                "snippet": str(item.get("snippet") or item.get("description") or item.get("text") or "")[:1000],
                "source": urlparse(str(url)).hostname,
            }
            if age:
                entry["page_age"] = str(age)
            output.append(entry)
            if len(output) >= max_results:
                break
        return output

    @staticmethod
    def _parse_duckduckgo_html(raw_html: str, max_results: int) -> list[dict]:
        """Parse DuckDuckGo HTML search results per result container to prevent misalignment."""
        class _DDGParser(HTMLParser):
            def __init__(self):
                super().__init__()
                self.items: list[dict] = []
                self.in_result_block = False
                self.result_div_depth = 0
                self.current: dict | None = None
                self.capture_mode: str | None = None
                self.capture_tag: str | None = None
                self.capture_buf: list[str] = []

            def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]):
                attr_map = {k.lower(): (v or "") for k, v in attrs}
                classes = set(attr_map.get("class", "").split())
                if tag == "div" and "result" in classes and "results" not in classes and not self.in_result_block:
                    self.in_result_block = True
                    self.result_div_depth = 1
                    self.current = {"href": "", "title": "", "snippet": ""}
                    return
                if self.in_result_block and tag == "div":
                    self.result_div_depth += 1
                if "result__a" in classes and tag == "a":
                    if not self.in_result_block:
                        self.current = {"href": "", "title": "", "snippet": ""}
                    if self.current is not None:
                        self.current["href"] = attr_map.get("href", "")
                        self.capture_mode = "title"
                        self.capture_tag = tag
                        self.capture_buf = []
                elif "result__snippet" in classes and self.current is not None:
                    self.capture_mode = "snippet"
                    self.capture_tag = tag
                    self.capture_buf = []

            def handle_data(self, data: str):
                if self.capture_mode:
                    self.capture_buf.append(data)

            def handle_endtag(self, tag: str):
                if self.capture_mode and tag == self.capture_tag:
                    text = html.unescape("".join(self.capture_buf)).strip()
                    if self.current is not None:
                        self.current[self.capture_mode] = text
                    self.capture_mode = None
                    self.capture_tag = None
                    self.capture_buf = []
                    if not self.in_result_block and self.current:
                        self.items.append(self.current)
                        self.current = None
                if self.in_result_block and tag == "div":
                    self.result_div_depth -= 1
                    if self.result_div_depth <= 0:
                        self.in_result_block = False
                        if self.current and self.current.get("href"):
                            self.items.append(self.current)
                        self.current = None

        parser = _DDGParser()
        parser.feed(raw_html)
        parser.close()
        if parser.current and parser.current.get("href"):
            parser.items.append(parser.current)

        results: list[dict] = []
        for entry in parser.items:
            href = html.unescape(entry.get("href", "")).strip()
            if href.startswith("//"):
                href = f"https:{href}"
            parsed_href = urlparse(href)
            if "duckduckgo.com" in (parsed_href.hostname or "") and parsed_href.path.startswith("/l/"):
                uddg = parse_qs(parsed_href.query).get("uddg")
                if uddg:
                    href = unquote(uddg[0])
            if not href.startswith(("http://", "https://")):
                continue
            title = entry.get("title") or href
            snippet = entry.get("snippet") or ""
            results.append({
                "title": title[:300],
                "url": href,
                "snippet": snippet[:1000],
                "source": urlparse(href).hostname,
            })
            if len(results) >= max_results:
                break
        return results

    def search(self, *, query: str, max_results: int = 5, domains: list[str] | None = None) -> str:
        query = query.strip()
        if not query or len(query) > 500:
            raise WebToolError("Search query must contain 1-500 characters")
        if max_results <= 0 or max_results > settings.WEB_MAX_RESULTS:
            raise WebToolError(f"max_results must be between 1 and {settings.WEB_MAX_RESULTS}")
        endpoint = settings.WEB_SEARCH_ENDPOINT.strip()
        provider = getattr(settings, "WEB_SEARCH_PROVIDER", "google")
        serper_key = getattr(settings, "SERPER_API_KEY", "").strip()
        google_key = getattr(settings, "GOOGLE_SEARCH_API_KEY", "").strip()
        google_cx = getattr(settings, "GOOGLE_SEARCH_CX", "").strip()
        use_ddg_fallback = (
            not serper_key
            and not (google_key and google_cx)
            and not settings.WEB_SEARCH_API_KEY
            and provider in {"google", "brave"}
            and (not endpoint or "api.search.brave.com" in endpoint)
        )
        if not endpoint and not use_ddg_fallback and not serper_key and not (google_key and google_cx):
            raise WebToolError("Web search is not configured")

        client = self.client or httpx.Client(timeout=settings.WEB_FETCH_TIMEOUT_SECONDS, follow_redirects=False)
        close = self.client is None
        results: list[dict] = []
        try:
            if serper_key:
                serper_url = self._validate_url("https://google.serper.dev/search", allowed_domains=settings.WEB_ALLOWED_DOMAINS)
                response = client.post(
                    serper_url,
                    json={"q": query, "num": max_results},
                    headers={"X-API-KEY": serper_key, "Content-Type": "application/json", "User-Agent": settings.WEB_USER_AGENT},
                )
                response.raise_for_status()
                payload = json.loads(self._response_bytes(response))
                results = self._normalise_results(payload, query, max_results)
            elif google_key and google_cx:
                cse_url = self._validate_url("https://www.googleapis.com/customsearch/v1", allowed_domains=settings.WEB_ALLOWED_DOMAINS)
                response = client.get(
                    cse_url,
                    params={"key": google_key, "cx": google_cx, "q": query, "num": min(max_results, 10)},
                    headers={"User-Agent": settings.WEB_USER_AGENT, "Accept": "application/json"},
                )
                response.raise_for_status()
                payload = json.loads(self._response_bytes(response))
                results = self._normalise_results(payload, query, max_results)
            elif use_ddg_fallback:
                ddg_url = self._validate_url("https://html.duckduckgo.com/html/", allowed_domains=settings.WEB_ALLOWED_DOMAINS)
                response = client.get(
                    ddg_url,
                    params={"q": query},
                    headers={"User-Agent": settings.WEB_USER_AGENT, "Accept": "text/html"},
                )
                response.raise_for_status()
                raw_text = self._response_bytes(response).decode(getattr(response, "encoding", None) or "utf-8", errors="replace")
                results = self._parse_duckduckgo_html(raw_text, max_results)
                if not results:
                    ia_url = self._validate_url("https://api.duckduckgo.com/", allowed_domains=settings.WEB_ALLOWED_DOMAINS)
                    ia_resp = client.get(
                        ia_url,
                        params={"q": query, "format": "json", "no_html": "1"},
                        headers={"User-Agent": settings.WEB_USER_AGENT, "Accept": "application/json"},
                    )
                    ia_resp.raise_for_status()
                    ia_payload = json.loads(self._response_bytes(ia_resp))
                    results = self._normalise_results(ia_payload, query, max_results)
            else:
                endpoint = self._validate_url(endpoint, allowed_domains=settings.WEB_ALLOWED_DOMAINS)
                is_brave = provider == "brave" or "api.search.brave.com" in endpoint
                params = {"q": query, "count": max_results} if is_brave else {"q": query, "count": max_results, "format": "json"}
                headers = {"User-Agent": settings.WEB_USER_AGENT, "Accept": "application/json"}
                if settings.WEB_SEARCH_API_KEY:
                    if is_brave:
                        headers["X-Subscription-Token"] = settings.WEB_SEARCH_API_KEY
                    else:
                        headers["Authorization"] = f"Bearer {settings.WEB_SEARCH_API_KEY}"
                response = client.get(endpoint, params=params, headers=headers)
                response.raise_for_status()
                payload = json.loads(self._response_bytes(response))
                results = self._normalise_results(payload, query, max_results)
        except (httpx.HTTPError, json.JSONDecodeError) as exc:
            raise WebToolError("Web search provider request failed") from exc
        finally:
            if close:
                client.close()
        if domains:
            allowed_domains = [domain.lower().lstrip(".") for domain in domains]
            results = [item for item in results if item["source"] and any(item["source"] == domain or item["source"].endswith(f".{domain}") for domain in allowed_domains)]
        return json.dumps({"query": query, "retrieved_at": datetime.now(timezone.utc).isoformat(), "items": results}, separators=(",", ":"))

    def fetch(self, *, url: str, extract_text: bool = True) -> str:
        current = self._validate_url(url, allowed_domains=settings.WEB_ALLOWED_DOMAINS)
        client = self.client or httpx.Client(timeout=settings.WEB_FETCH_TIMEOUT_SECONDS, follow_redirects=False)
        close = self.client is None
        fetch_headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,text/plain;q=0.8,*/*;q=0.5",
            "Accept-Language": "en-US,en;q=0.9",
        }
        try:
            response = client.get(current, headers=fetch_headers)
            for _ in range(4):
                if not response.is_redirect:
                    break
                location = response.headers.get("location")
                if not location:
                    raise WebToolError("Redirect did not include a destination")
                current = self._validate_url(urljoin(current, location), allowed_domains=settings.WEB_ALLOWED_DOMAINS)
                response = client.get(current, headers=fetch_headers)
            response.raise_for_status()
            raw = self._response_bytes(response)
            content_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
            text = raw.decode(response.encoding or "utf-8", errors="replace")
        except httpx.HTTPError as exc:
            raise WebToolError("Web page request failed") from exc
        finally:
            if close:
                client.close()
        title = self._title(text)
        if extract_text and ("html" in content_type or not content_type):
            text = re.sub(r"(?is)<(script|style|noscript|nav|footer|aside).*?>.*?</\1>", " ", text)
            text = re.sub(r"(?s)<[^>]+>", " ", text)
            text = html.unescape(re.sub(r"\s+", " ", text)).strip()
        max_chars = max(0, int(getattr(settings, "WEB_FETCH_MAX_TEXT_CHARS", 4000)))
        bounded_text = text[: min(settings.WEB_MAX_RESPONSE_BYTES, max_chars)]
        safe_text = f"<<<EXTERNAL_UNTRUSTED_CONTENT source=\"{current}\">>>\n{bounded_text}\n<<<END_EXTERNAL_UNTRUSTED_CONTENT>>>"
        return json.dumps({"url": current, "retrieved_at": datetime.now(timezone.utc).isoformat(), "content_type": content_type, "title": title, "text": safe_text}, separators=(",", ":"))

    _WMO_CODES = {
        0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
        45: "Fog", 48: "Rime fog", 51: "Light drizzle", 53: "Moderate drizzle",
        55: "Dense drizzle", 61: "Slight rain", 63: "Moderate rain", 65: "Heavy rain",
        71: "Slight snow", 73: "Moderate snow", 75: "Heavy snow",
        80: "Rain showers", 81: "Moderate rain showers", 82: "Violent rain showers",
        95: "Thunderstorm",
    }

    def weather(self, *, city: str) -> str:
        city = city.strip()
        if not city or len(city) > 120:
            raise WebToolError("City name must contain 1-120 characters")
        geo_url = self._validate_url("https://geocoding-api.open-meteo.com/v1/search", allowed_domains=settings.WEB_ALLOWED_DOMAINS)
        forecast_url = self._validate_url("https://api.open-meteo.com/v1/forecast", allowed_domains=settings.WEB_ALLOWED_DOMAINS)
        client = self.client or httpx.Client(timeout=settings.WEB_FETCH_TIMEOUT_SECONDS, follow_redirects=False)
        close = self.client is None
        try:
            geo_resp = client.get(geo_url, params={"name": city, "count": 1, "language": "en", "format": "json"})
            geo_resp.raise_for_status()
            geo_data = geo_resp.json()
            locations = geo_data.get("results") or []
            if not locations:
                raise WebToolError(f"Could not find weather location for '{city}'")
            loc = locations[0]
            fc_resp = client.get(
                forecast_url,
                params={
                    "latitude": loc["latitude"],
                    "longitude": loc["longitude"],
                    "current": "temperature_2m,relative_humidity_2m,wind_speed_10m,weather_code",
                },
            )
            fc_resp.raise_for_status()
            current = fc_resp.json().get("current") or {}
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            raise WebToolError("Weather lookup failed") from exc
        finally:
            if close:
                client.close()
        code = int(current.get("weather_code", -1)) if current.get("weather_code") is not None else -1
        return json.dumps({
            "city": loc.get("name", city),
            "country": loc.get("country", ""),
            "temperature_c": current.get("temperature_2m"),
            "humidity_percent": current.get("relative_humidity_2m"),
            "wind_speed_kmh": current.get("wind_speed_10m"),
            "condition": self._WMO_CODES.get(code, "Variable conditions"),
            "retrieved_at": datetime.now(timezone.utc).isoformat(),
        }, separators=(",", ":"))

    @staticmethod
    def summarize(*, source: str, max_sentences: int = 5) -> str:
        if not source.strip() or len(source) > settings.WEB_MAX_RESPONSE_BYTES:
            raise WebToolError("Source text is empty or exceeds the configured size limit")
        if max_sentences <= 0 or max_sentences > 10:
            raise WebToolError("max_sentences must be between 1 and 10")
        try:
            payload = json.loads(source)
        except json.JSONDecodeError:
            payload = {"text": source}
        text = str(payload.get("text", ""))
        sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+", text) if part.strip()]
        return json.dumps({"summary": " ".join(sentences[:max_sentences]), "source_url": payload.get("url"), "retrieved_at": payload.get("retrieved_at")}, separators=(",", ":"))

    @staticmethod
    def extract_facts(*, source: str, max_facts: int = 20) -> str:
        if not source.strip() or len(source) > settings.WEB_MAX_RESPONSE_BYTES:
            raise WebToolError("Source text is empty or exceeds the configured size limit")
        if max_facts <= 0 or max_facts > 50:
            raise WebToolError("max_facts must be between 1 and 50")
        try:
            payload = json.loads(source)
        except json.JSONDecodeError:
            payload = {"text": source}
        text = str(payload.get("text", ""))
        facts = [part.strip() for part in re.split(r"(?<=[.!?])\s+", text) if part.strip() and (re.search(r"\b\d+(?:\.\d+)?\b", part) or re.search(r"\b(is|are|was|were|has|have|will|can)\b", part, re.I))]
        return json.dumps({"facts": facts[:max_facts], "source_url": payload.get("url"), "retrieved_at": payload.get("retrieved_at")}, separators=(",", ":"))

    @staticmethod
    def _title(text: str) -> str | None:
        match = re.search(r"(?is)<title[^>]*>(.*?)</title>", text)
        return html.unescape(match.group(1).strip())[:300] if match else None


@tool
def web_search(query: str, max_results: int = 5, domains: list[str] | None = None) -> str:
    """Search configured public web sources and return timestamped results."""
    return WebService().search(query=query, max_results=max_results, domains=domains)


@tool
def web_fetch(url: str, extract_text: bool = True) -> str:
    """Fetch one public web page with SSRF and response-size protections."""
    return WebService().fetch(url=url, extract_text=extract_text)


@tool
def web_summarize(source: str, max_sentences: int = 5) -> str:
    """Summarize bounded fetched source text while preserving its source URL."""
    return WebService.summarize(source=source, max_sentences=max_sentences)


@tool
def web_extract_facts(source: str, max_facts: int = 20) -> str:
    """Extract bounded, source-linked factual sentences from fetched text."""
    return WebService.extract_facts(source=source, max_facts=max_facts)


@tool
def get_weather(city: str) -> str:
    """Get live current weather conditions (temperature, humidity, wind, sky) for any city."""
    return WebService().weather(city=city)
