import json

import httpx

from backend.agent.prompts import SYSTEM_PROMPT, build_system_prompt
from backend.core import config
from backend.services.pipeline_orchestrator import bounded_history
from backend.tools.google_tools import (
    CONTACTS_OTHER_READ_SCOPE,
    CONTACTS_READ_SCOPE,
    GoogleWorkspaceService,
)


def _svc(handler, scopes):
    return GoogleWorkspaceService(
        httpx.Client(transport=httpx.MockTransport(handler)),
        access_token="test-token",
        granted_scopes=scopes,
    )


def test_empty_retrieval_is_structured_not_found():
    prompt = build_system_prompt([])
    assert "document_status: not_found" in prompt
    assert "could not find it in their documents" in prompt
    assert "Do not invent" in prompt


def test_prompt_grounding_rules_present():
    for phrase in (
        "never volunteer stale topics",
        "Never deny something you said earlier",
        "admit it plainly",
        "never invent a codename",
        "never fabricate a name from the email",
        "names only, list names only and omit email",
        "only available for saved contacts, not Other Contacts",
    ):
        assert phrase in SYSTEM_PROMPT, phrase


def test_history_keeps_own_earlier_statements():
    history = [{"role": "assistant" if i % 2 else "user", "content": f"m{i}"} for i in range(12)]
    bounded = bounded_history(history)
    assert [m["content"] for m in bounded] == [f"m{i}" for i in range(4, 12)]
    long = bounded_history([{"role": "user", "content": "x" * 5000}])
    assert len(long[0]["content"]) == 800


def test_email_only_contact_has_no_fabricated_name(tmp_path, monkeypatch):
    monkeypatch.setattr(config.settings, "WORKSPACE_ROOTS", [str(tmp_path)])

    def handler(request):
        if "people/me/connections" in str(request.url):
            return httpx.Response(200, json={"connections": [], "totalPeople": 0})
        return httpx.Response(200, json={
            "otherContacts": [{"emailAddresses": [{"value": "someone@example.com"}]}],
            "totalSize": 1,
        })

    svc = _svc(handler, {CONTACTS_READ_SCOPE, CONTACTS_OTHER_READ_SCOPE})
    res = json.loads(svc.contacts_search(query=""))
    contact = res["contacts"][0]
    assert contact["name"] == "" and contact["name_saved"] is False
    assert res["with_name_count"] == 0
    assert "never invent a name from the email" in res["guidance"]


def test_duplicate_merge_prefers_phone_bearing_record(tmp_path, monkeypatch):
    monkeypatch.setattr(config.settings, "WORKSPACE_ROOTS", [str(tmp_path)])

    def handler(request):
        url = str(request.url)
        if "people/me/connections" in url:
            assert "phoneNumbers" in url
            return httpx.Response(200, json={
                "connections": [{
                    "names": [{"displayName": "Priya Shah"}],
                    "emailAddresses": [{"value": "priya@example.com"}],
                    "phoneNumbers": [{"value": "+91-90000-00000"}],
                }],
                "totalPeople": 1,
            })
        assert "phoneNumbers" in url  # otherContacts readMask asks for phones too
        return httpx.Response(200, json={
            "otherContacts": [{"emailAddresses": [{"value": "priya@example.com"}]}],
            "totalSize": 1,
        })

    svc = _svc(handler, {CONTACTS_READ_SCOPE, CONTACTS_OTHER_READ_SCOPE})
    res = json.loads(svc.contacts_search(query=""))
    assert res["total_count"] == 1
    contact = res["contacts"][0]
    assert contact["name"] == "Priya Shah"
    assert contact["phone"] == "+91-90000-00000"
    assert contact["source"] == "google_contacts"
    assert res["with_phone_count"] == 1


def test_other_contact_phone_returned_when_api_provides(tmp_path, monkeypatch):
    monkeypatch.setattr(config.settings, "WORKSPACE_ROOTS", [str(tmp_path)])

    def handler(request):
        if "people/me/connections" in str(request.url):
            return httpx.Response(200, json={"connections": [], "totalPeople": 0})
        return httpx.Response(200, json={
            "otherContacts": [{
                "names": [{"displayName": "Asha Rao"}],
                "emailAddresses": [{"value": "asha@example.com"}],
                "phoneNumbers": [{"value": "+91-91111-11111"}],
            }],
            "totalSize": 1,
        })

    svc = _svc(handler, {CONTACTS_READ_SCOPE, CONTACTS_OTHER_READ_SCOPE})
    res = json.loads(svc.contacts_search(query=""))
    assert res["contacts"][0]["phone"] == "+91-91111-11111"
