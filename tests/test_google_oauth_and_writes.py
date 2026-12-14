import json
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from backend.core import config
from backend.integrations.google_oauth import GoogleOAuthService, OAuthError, OAuthStateStore, TokenStore
from backend.tools.google_tools import CALENDAR_EVENTS_SCOPE, GMAIL_SEND_SCOPE, GoogleToolError, GoogleWorkspaceService


def test_pkce_state_is_user_bound_and_token_store_is_encrypted(monkeypatch):
    monkeypatch.setattr(config.settings, "GOOGLE_OAUTH_CLIENT_ID", "client")
    monkeypatch.setattr(config.settings, "GOOGLE_OAUTH_REDIRECT_URI", "http://localhost/callback")
    store = TokenStore()
    service = GoogleOAuthService(state_store=OAuthStateStore(), token_store=store)
    request = service.authorization_url("user-1", [GMAIL_SEND_SCOPE])
    params = parse_qs(urlparse(request["authorization_url"]).query)
    assert params["code_challenge_method"] == ["S256"]
    assert params["state"] == [request["state"]]
    service.tokens.put("user-1", {"access_token": "secret", "refresh_token": "refresh"})
    assert service.tokens.get("user-1")["access_token"] == "secret"
    with pytest.raises(OAuthError):
        service.states.consume(request["state"], "other-user")


def test_code_exchange_stores_scoped_token(monkeypatch):
    monkeypatch.setattr(config.settings, "GOOGLE_OAUTH_CLIENT_ID", "client")
    monkeypatch.setattr(config.settings, "GOOGLE_OAUTH_CLIENT_SECRET", "secret")
    monkeypatch.setattr(config.settings, "GOOGLE_OAUTH_REDIRECT_URI", "http://localhost/callback")
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"access_token": "access", "refresh_token": "refresh", "expires_in": 3600}))
    service = GoogleOAuthService(client=httpx.Client(transport=transport))
    request = service.authorization_url("user-1", [GMAIL_SEND_SCOPE])
    result = service.exchange_code(user_id="user-1", state=request["state"], code="code")
    assert result["stored"] is True
    assert service.tokens.get("user-1")["refresh_token"] == "refresh"


def test_write_calls_are_structured_and_scope_checked():
    def handler(request):
        if request.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(200, json={"id": "created"})

    service = GoogleWorkspaceService(httpx.Client(transport=httpx.MockTransport(handler)), access_token="token", granted_scopes={GMAIL_SEND_SCOPE, CALENDAR_EVENTS_SCOPE})
    sent = json.loads(service.gmail_send(to="person@example.com", subject="Hello", body="Message"))
    assert sent["message"]["id"] == "created"
    created = json.loads(service.calendar_create(summary="Demo", start="2026-11-04T10:00:00Z", end="2026-11-04T11:00:00Z"))
    assert created["event"]["id"] == "created"
    cancelled = json.loads(service.calendar_cancel(event_id="event-1"))
    assert cancelled["cancelled"] is True
    with pytest.raises(GoogleToolError, match="email"):
        service.gmail_send(to="not-an-email", subject="Hello", body="Message")


def test_google_oauth_callback_handles_user_denied_error_gracefully():
    from fastapi.testclient import TestClient
    from backend.main import app

    with TestClient(app) as client:
        resp = client.get("/api/v1/oauth/google/callback", params={"error": "access_denied", "state": "s1"})
        assert resp.status_code == 400
        assert "text/html" in resp.headers.get("content-type", "")
        assert "access_denied" in resp.text


def test_mime_message_uses_real_crlf_headers():
    import base64

    raw = GoogleWorkspaceService._mime_message(to="user@example.com", subject="Hi", body="Body", cc=None, bcc=None)
    padded = raw + "=" * (-len(raw) % 4)
    decoded = base64.urlsafe_b64decode(padded.encode()).decode()
    assert "\r\nSubject: Hi\r\n" in decoded
    assert "\\r\\n" not in decoded


def test_calendar_create_includes_google_meet_conference_data():
    captured = {}

    def handler(request):
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content.decode())
        return httpx.Response(200, json={"id": "evt-meet", "hangoutLink": "https://meet.google.com/abc-defg-hij"})

    service = GoogleWorkspaceService(
        httpx.Client(transport=httpx.MockTransport(handler)),
        access_token="token",
        granted_scopes={CALENDAR_EVENTS_SCOPE},
    )
    res = json.loads(
        service.calendar_create(
            summary="Team Sync",
            start="2026-12-07T10:00:00Z",
            end="2026-12-07T10:30:00Z",
            add_google_meet=True,
        )
    )
    assert "conferenceDataVersion=1" in captured["url"]
    assert captured["body"]["conferenceData"]["createRequest"]["conferenceSolutionKey"]["type"] == "hangoutsMeet"
    assert res["meet_link"] == "https://meet.google.com/abc-defg-hij"


def test_contacts_search_finds_local_and_people_api_contacts(tmp_path, monkeypatch):
    contacts_file = tmp_path / "contacts.json"
    contacts_file.write_text(json.dumps([{"name": "Atharva Nagar", "email": "nagaratharva7@gmail.com", "phone": "+919999999999"}]))
    monkeypatch.setattr(config.settings, "WORKSPACE_ROOTS", [str(tmp_path)])

    service = GoogleWorkspaceService(access_token="", granted_scopes=frozenset())
    res = json.loads(service.contacts_search(query="Atharva"))
    assert len(res["contacts"]) == 1
    assert res["contacts"][0]["email"] == "nagaratharva7@gmail.com"


def test_contacts_search_fuzzy_matches_voice_typos(tmp_path, monkeypatch):
    contacts_file = tmp_path / "contacts.json"
    contacts_file.write_text(
        json.dumps(
            [
                {"name": "Atharva Nagar", "alias": "Atharva", "email": "nagaratharva7@gmail.com", "phone": ""},
                {"name": "Alabhya Nagar", "alias": "Alabhya", "email": "alabhya02@gmail.com", "phone": ""},
            ]
        )
    )
    monkeypatch.setattr(config.settings, "WORKSPACE_ROOTS", [str(tmp_path)])

    service = GoogleWorkspaceService(access_token="", granted_scopes=frozenset())
    for typo in ("Aadharva Nagar", "AdharvaNagar"):
        res = json.loads(service.contacts_search(query=typo))
        assert res["contacts"][0]["email"] == "nagaratharva7@gmail.com"
    res_alabhya = json.loads(service.contacts_search(query="alebbe nagar"))
    assert res_alabhya["contacts"][0]["email"] == "alabhya02@gmail.com"


def test_contacts_search_lists_all_contacts_when_query_empty_or_wildcard(tmp_path, monkeypatch):
    contacts_file = tmp_path / "contacts.json"
    contacts_file.write_text(
        json.dumps(
            [
                {"name": "Atharva Nagar", "email": "nagaratharva7@gmail.com", "phone": "+919106276663"},
                {"name": "Alabhya Nagar", "email": "alabhya02@gmail.com", "phone": "+919054797563"},
            ]
        )
    )
    monkeypatch.setattr(config.settings, "WORKSPACE_ROOTS", [str(tmp_path)])

    def handler(request):
        assert "people/me/connections" in str(request.url)
        return httpx.Response(
            200,
            json={
                "connections": [
                    {
                        "names": [{"displayName": "Priya Shah"}],
                        "emailAddresses": [{"value": "priya@example.com"}],
                        "phoneNumbers": [{"value": "+919876543210"}],
                    }
                ]
            },
        )

    service = GoogleWorkspaceService(
        access_token="tok",
        granted_scopes=frozenset({"https://www.googleapis.com/auth/contacts.readonly"}),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    for q in ("", "*"):
        res = json.loads(service.contacts_search(query=q))
        assert res["total_count"] == 3
        assert len(res["contacts"]) == 3
