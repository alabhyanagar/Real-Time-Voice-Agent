import base64
import json

import httpx

from backend.tools.confirmation_summary import summarize_confirmation
from backend.tools.google_tools import (
    GMAIL_COMPOSE_SCOPE,
    GMAIL_READ_SCOPE,
    GMAIL_SEND_SCOPE,
    GoogleWorkspaceService,
)
from backend.tools.registry import ToolRegistry, select_tool_names


def _b64(text):
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def _msg(mid, subject, sender, body=None, snippet="gist"):
    payload = {"headers": [
        {"name": "From", "value": sender},
        {"name": "To", "value": "me@example.com"},
        {"name": "Subject", "value": subject},
        {"name": "Date", "value": "Wed, 23 Dec 2026 10:00:00 +0530"},
        {"name": "Message-ID", "value": f"<{mid}@mail>"},
        {"name": "References", "value": "<root@mail>"},
    ]}
    if body is not None:
        payload["mimeType"] = "multipart/alternative"
        payload["parts"] = [
            {"mimeType": "text/html", "body": {"data": _b64("<p>html version</p>")}},
            {"mimeType": "text/plain", "body": {"data": _b64(body)}},
        ]
    return {"id": mid, "threadId": f"t-{mid}", "snippet": snippet, "labelIds": ["INBOX", "UNREAD"], "payload": payload}


def _svc(handler, scopes):
    return GoogleWorkspaceService(
        httpx.Client(transport=httpx.MockTransport(handler)),
        access_token="token", granted_scopes=scopes,
    )


def test_inbox_summary_urgent_first_and_capped():
    def handler(request):
        if request.url.path.endswith("/messages"):
            assert "is:unread" in request.url.params.get("q", "")
            return httpx.Response(200, json={"messages": [{"id": "m1", "threadId": "t1"}, {"id": "m2", "threadId": "t2"}]})
        if request.url.path.endswith("/m1"):
            return httpx.Response(200, json=_msg("m1", "Newsletter", "News <n@example.com>", snippet="weekly"))
        return httpx.Response(200, json=_msg("m2", "URGENT action required", "Boss <b@example.com>", snippet="do it"))

    res = json.loads(_svc(handler, {GMAIL_READ_SCOPE}).gmail_inbox_summary())
    assert res["count"] == 2
    assert res["items"][0]["subject"].startswith("URGENT")
    assert res["items"][0]["urgent"] is True
    assert "never invent" in res["guidance"].lower()


def test_read_aloud_clean_body_and_not_found():
    body = "Hello there.\nThis is the body.\n> quoted old text\nOn Tue, X wrote:\nold\n--\nSignature"
    def handler(request):
        if request.url.path.endswith("/messages"):
            q = request.url.params.get("q", "")
            if "nobody" in q:
                return httpx.Response(200, json={"messages": []})
            return httpx.Response(200, json={"messages": [{"id": "m1", "threadId": "t1"}]})
        return httpx.Response(200, json=_msg("m1", "Hi", "A <a@example.com>", body=body))

    svc = _svc(handler, {GMAIL_READ_SCOPE})
    res = json.loads(svc.gmail_read_aloud(query="from:a@example.com"))
    assert res["found"] is True
    assert "This is the body." in res["message"]["body"]
    assert "quoted old" not in res["message"]["body"]
    assert "Signature" not in res["message"]["body"]
    missing = json.loads(svc.gmail_read_aloud(query="from:nobody"))
    assert missing["found"] is False


def test_reply_send_threading_and_draft():
    sent = {}
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json=_msg("m1", "Project update", "Boss <boss@example.com>"))
        sent["path"] = request.url.path
        sent["json"] = json.loads(request.content)
        return httpx.Response(200, json={"id": "new1", "threadId": "t-m1"})

    svc = _svc(handler, {GMAIL_READ_SCOPE, GMAIL_SEND_SCOPE, GMAIL_COMPOSE_SCOPE})
    res = json.loads(svc.gmail_reply(message_id="m1", to="boss@example.com", subject="Project update", body="Thanks, done."))
    assert res["mode"] == "sent"
    assert sent["json"]["threadId"] == "t-m1"
    raw = base64.urlsafe_b64decode(sent["json"]["raw"] + "==").decode()
    assert "To: boss@example.com" in raw
    assert "Subject: Re: Project update" in raw
    assert "In-Reply-To: <m1@mail>" in raw
    assert "References: <root@mail> <m1@mail>" in raw

    res = json.loads(svc.gmail_reply(message_id="m1", to="boss@example.com", subject="Project update", body="Draft text", draft_only=True))
    assert res["mode"] == "draft"
    assert sent["path"].endswith("/drafts")
    assert sent["json"]["message"]["threadId"] == "t-m1"


def test_registry_routing_and_confirmation():
    registry = ToolRegistry(groups=["safe", "knowledge", "web", "workspace", "google"], core_only=True)
    names = {t.name for t in registry.tools}
    for name in ("google_gmail_inbox_summary", "google_gmail_read_aloud", "google_gmail_reply", "google_gmail_draft"):
        assert name in names
    for phrase in ("summarize my inbox", "what's new in my unread email", "read my latest email", "draft a reply to boss", "reply to that email"):
        selected = select_tool_names(phrase, names)
        assert "google_gmail_inbox_summary" in selected, phrase
        assert "google_gmail_reply" in selected, phrase
    reply_def = registry.get("google_gmail_reply")
    assert reply_def.requires_confirmation is True
    summary = summarize_confirmation("google_gmail_reply", {"to": "boss@example.com", "subject": "Re: Hi", "body": "Thanks", "draft_only": True})
    text = summary["spoken_prompt"]
    assert "boss@example.com" in text and "Re: Hi" in text and "Thanks" in text
