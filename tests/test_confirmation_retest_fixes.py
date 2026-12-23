"""Regressions from 2026-12-23 confirmation-arguments live retest."""
import json
import httpx
from backend.agent.prompts import SYSTEM_PROMPT
from backend.tools.google_tools import CALENDAR_EVENTS_SCOPE, CALENDAR_READ_SCOPE, GoogleWorkspaceService


def _svc(handler, scopes):
    return GoogleWorkspaceService(httpx.Client(transport=httpx.MockTransport(handler)), access_token="t", granted_scopes=scopes)


def test_recreate_after_cancel_inserts_fresh_event():
    posts = []
    def handler(request):
        if request.method == "POST":
            body = json.loads(request.content.decode()); posts.append(body)
            if len(posts) == 1:
                return httpx.Response(409, json={"error": "exists"})
            return httpx.Response(200, json={"id": body["id"], "status": "confirmed", "summary": "confirmation test",
                "start": {"dateTime": "2026-12-24T10:00:00+05:30"}, "end": {"dateTime": "2026-12-24T11:00:00+05:30"}, "hangoutLink": "https://meet.example/x"})
        return httpx.Response(200, json={"id": posts[0]["id"], "status": "cancelled", "summary": "confirmation test"})
    svc = _svc(handler, {CALENDAR_EVENTS_SCOPE})
    out = json.loads(svc.calendar_create(summary="confirmation test", start="2026-12-24T10:00:00", end="2026-12-24T11:00:00"))
    assert out["status"] == "confirmed" and out["duplicate_prevented"] is False
    assert posts[1]["id"] != posts[0]["id"] and out["event_id"] == posts[1]["id"]


def test_list_tomorrow_ist_window_filters_cancelled():
    seen = {}
    def handler(request):
        seen.update(dict(request.url.params))
        return httpx.Response(200, json={"items": [
            {"id": "a", "status": "confirmed", "summary": "confirmation test"},
            {"id": "b", "status": "cancelled", "summary": "old"}]})
    svc = _svc(handler, {CALENDAR_READ_SCOPE})
    out = json.loads(svc.calendar_list(time_min="2026-12-24T00:00:00", time_max="2026-12-25T00:00:00"))
    assert seen["timeMin"] == "2026-12-24T00:00:00+05:30"
    assert seen["timeMax"] == "2026-12-25T00:00:00+05:30"
    assert [i["id"] for i in out["items"]] == ["a"]


def test_prompt_no_preconfirm_and_content_rules():
    assert "without verbally pre-confirming" in SYSTEM_PROMPT
    assert "duplicate_prevented" in SYSTEM_PROMPT
    assert "This file was created as requested" in SYSTEM_PROMPT  # named as forbidden placeholder
