import json
import httpx
from backend.tools.confirmation_summary import summarize_confirmation
from backend.tools.google_tools import (
    DRIVE_METADATA_SCOPE, DRIVE_READ_SCOPE, DRIVE_SCOPE, GoogleWorkspaceService)
from backend.tools.registry import ToolRegistry, select_tool_names

ALL = {DRIVE_METADATA_SCOPE, DRIVE_READ_SCOPE, DRIVE_SCOPE}
DOC = {"id": "doc12345678901234567890", "name": "Resume",
       "mimeType": "application/vnd.google-apps.document",
       "modifiedTime": "2026-12-20T10:00:00Z", "webViewLink": "https://drive.example/resume"}

def _svc(handler):
    return GoogleWorkspaceService(httpx.Client(transport=httpx.MockTransport(handler)),
                                  access_token="tok", granted_scopes=ALL)

def test_search_natural_and_recent_and_not_found():
    seen = []
    def handler(request):
        q = request.url.params.get("q", ""); seen.append(q)
        if "resume" in q:
            return httpx.Response(200, json={"files": [DOC]})
        if "ghost" in q:
            return httpx.Response(200, json={"files": []})
        return httpx.Response(200, json={"files": [DOC]})
    svc = _svc(handler)
    res = json.loads(svc.drive_search(query="resume"))
    assert res["found"] and res["items"][0]["name"] == "Resume"
    assert "name contains 'resume'" in seen[0] and "fullText contains" in seen[0]
    recent = json.loads(svc.drive_search(query=""))
    assert recent["query"] == "recent files"
    missing = json.loads(svc.drive_search(query="ghost"))
    assert missing["found"] is False and missing["suggestions"]

def test_read_export_doc_by_name():
    def handler(request):
        if request.url.path.endswith("/export"):
            assert request.url.params["mimeType"] == "text/plain"
            return httpx.Response(200, text="Alabhya Nagar\nSoftware tester")
        return httpx.Response(200, json={"files": [DOC]})
    res = json.loads(_svc(handler).drive_read(name_or_id="Resume"))
    assert res["found"] and "Software tester" in res["content"]
    assert "never invent" in res["guidance"].lower()

def test_create_multipart_with_content():
    def handler(request):
        assert request.url.path == "/upload/drive/v3/files"
        body = request.content.decode()
        assert "Trip Notes" in body and "pack charger" in body
        assert "application/vnd.google-apps.document" in body
        return httpx.Response(200, json={**DOC, "name": "Trip Notes"})
    res = json.loads(_svc(handler).drive_create(name="Trip Notes", content="pack charger"))
    assert res["created"] and res["system"] == "Google Drive"

def test_append_and_trash_delete():
    calls = []
    def handler(request):
        calls.append((request.method, request.url.path))
        if request.method == "GET" and request.url.path.endswith("/export"):
            return httpx.Response(200, text="line one")
        if request.method == "GET":
            return httpx.Response(200, json={"files": [DOC]})
        if request.method == "PATCH" and "/upload/" in request.url.path:
            assert b"line one\nline two" in request.content
            return httpx.Response(200, json=DOC)
        if request.method == "PATCH":
            assert json.loads(request.content) == {"trashed": True}
            return httpx.Response(200, json=DOC)
        return httpx.Response(404, json={})
    svc = _svc(handler)
    assert json.loads(svc.drive_update(name_or_id="Resume", append_text="line two"))["updated"]
    assert json.loads(svc.drive_delete(name_or_id="Resume"))["trashed"]

def test_core_intent_and_confirmation():
    reg = ToolRegistry(groups=["safe", "knowledge", "web", "workspace", "google"], core_only=True)
    names = {t.name for t in reg.tools}
    assert {"google_drive_search", "google_drive_read", "google_drive_create",
            "google_drive_update", "google_drive_delete"} <= names
    picked = select_tool_names("find my resume in google drive", names)
    assert "google_drive_search" in picked and "google_drive_delete" in picked
    summary = summarize_confirmation("google_drive_delete", {"name_or_id": "Resume"})
    assert "Google Drive trash" in summary["action"]
    assert "not workspace" in summary["spoken_prompt"]
    create = summarize_confirmation("google_drive_create", {"name": "Notes", "content": "hello"})
    assert "Notes" in create["spoken_prompt"] and "hello" in create["spoken_prompt"]
