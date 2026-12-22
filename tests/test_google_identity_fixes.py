import json

import httpx
import pytest

from backend.agent.prompts import SYSTEM_PROMPT
from backend.core import config
from backend.tools.google_tools import (
    CONTACTS_OTHER_READ_SCOPE,
    CONTACTS_READ_SCOPE,
    GMAIL_READ_SCOPE,
    GoogleToolError,
    GoogleWorkspaceService,
)
from backend.tools.registry import ToolRegistry
from backend.tools.workspace_tools import WorkspaceService


def _svc(handler, scopes):
    return GoogleWorkspaceService(
        httpx.Client(transport=httpx.MockTransport(handler)),
        access_token="tok",
        granted_scopes=scopes,
    )


def test_contacts_not_connected_never_reports_zero(tmp_path, monkeypatch):
    monkeypatch.setattr(config.settings, "WORKSPACE_ROOTS", [str(tmp_path)])
    svc = GoogleWorkspaceService(access_token="", granted_scopes=frozenset())
    with pytest.raises(GoogleToolError, match="not connected.*reconnect Google"):
        svc.contacts_search(query="")


def test_contacts_list_merges_other_contacts_when_connections_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(config.settings, "WORKSPACE_ROOTS", [str(tmp_path)])

    def handler(request):
        url = str(request.url)
        if "people/me/connections" in url:
            return httpx.Response(200, json={"connections": [], "totalPeople": 0})
        assert "/v1/otherContacts" in url
        return httpx.Response(200, json={
            "otherContacts": [
                {"names": [{"displayName": "Priya Shah"}],
                 "emailAddresses": [{"value": "priya@example.com"}]},
            ],
            "totalSize": 1,
        })

    svc = _svc(handler, {CONTACTS_READ_SCOPE, CONTACTS_OTHER_READ_SCOPE})
    res = json.loads(svc.contacts_search(query=""))
    assert res["total_count"] == 1
    assert res["contacts"][0]["source"] == "google_other_contacts"
    assert res["google_connected"] is True


def test_contacts_missing_other_scope_warns_not_zero(tmp_path, monkeypatch):
    monkeypatch.setattr(config.settings, "WORKSPACE_ROOTS", [str(tmp_path)])
    svc = _svc(lambda r: httpx.Response(200, json={"connections": [], "totalPeople": 0}),
               {CONTACTS_READ_SCOPE})
    res = json.loads(svc.contacts_search(query=""))
    assert res["total_count"] == 0
    assert "Other Contacts are not included" in res["note"]
    assert "reconnect Google" in res["note"]


def test_contacts_people_api_disabled_is_honest(tmp_path, monkeypatch):
    monkeypatch.setattr(config.settings, "WORKSPACE_ROOTS", [str(tmp_path)])
    svc = _svc(
        lambda r: httpx.Response(403, json={"error": {"status": "PERMISSION_DENIED",
                                                       "details": [{"reason": "SERVICE_DISABLED"}]}}),
        {CONTACTS_READ_SCOPE, CONTACTS_OTHER_READ_SCOPE},
    )
    with pytest.raises(GoogleToolError, match="People API.*not enabled"):
        svc.contacts_search(query="")


def test_account_profile_returns_connected_email():
    svc = _svc(lambda r: httpx.Response(200, json={"emailAddress": "me@example.com"}),
               {GMAIL_READ_SCOPE})
    res = json.loads(svc.account_profile())
    assert res == {"connected": True, "email": "me@example.com"}


def test_account_profile_not_connected():
    svc = GoogleWorkspaceService(access_token="", granted_scopes=frozenset())
    with pytest.raises(GoogleToolError, match="not connected"):
        svc.account_profile()


def test_profile_tool_is_core_and_prompted():
    names = {t.name for t in ToolRegistry(groups=["google"], core_only=True).tools}
    assert "google_account_profile" in names
    assert "google_account_profile" in SYSTEM_PROMPT


def test_gmail_search_empty_query_lists_recent():
    seen = {}

    def handler(request):
        seen["params"] = dict(request.url.params)
        return httpx.Response(200, json={"messages": [{"id": "m1", "threadId": "t1"}]})

    svc = _svc(handler, {GMAIL_READ_SCOPE})
    res = json.loads(svc.gmail_search(query=""))
    assert res["items"][0]["id"] == "m1"
    assert "q" not in seen["params"]
    assert "most recent" in res["note"]


def test_gmail_not_connected_honest_error():
    svc = GoogleWorkspaceService(access_token="", granted_scopes={GMAIL_READ_SCOPE})
    with pytest.raises(GoogleToolError, match="not connected.*reconnect Google"):
        svc.gmail_search(query="hello")


def test_workspace_empty_note_mentions_demo_workspace(tmp_path):
    svc = WorkspaceService(roots=[str(tmp_path)])
    res = json.loads(svc.list_files())
    assert res["items"] == []
    assert "demo_workspace" in res["note"]
