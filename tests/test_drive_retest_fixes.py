import json
import httpx
import pytest
from backend.tools.confirmation_summary import summarize_confirmation
from backend.tools.google_tools import (
    DRIVE_METADATA_SCOPE, DRIVE_READ_SCOPE, DRIVE_SCOPE,
    GoogleToolError, GoogleWorkspaceService, clean_drive_content)
from backend.tools.registry import ToolRegistry, select_tool_names

ALL = {DRIVE_METADATA_SCOPE, DRIVE_READ_SCOPE, DRIVE_SCOPE}
ZIP = {"id": "zip12345678901234567890", "name": "apache-tomcat-10.1.46-windows-x64.zip",
       "mimeType": "application/zip", "size": "12345"}
DOC = {"id": "doc12345678901234567890", "name": "drive test",
       "mimeType": "application/vnd.google-apps.document", "size": "100"}


def _svc(handler):
    return GoogleWorkspaceService(
        httpx.Client(transport=httpx.MockTransport(handler)),
        access_token="test-token", granted_scopes=ALL)


def test_clean_drive_content_strips_instruction():
    assert clean_drive_content(
        "and a second line to the drive test file saying appended line") == "appended line"
    assert clean_drive_content(
        "add a line to Drive Test saying hello world") == "hello world"
    assert clean_drive_content("hello from voice agent") == "hello from voice agent"
    assert clean_drive_content("saying hello is polite") == "saying hello is polite"
    assert clean_drive_content(None) is None


def test_append_sends_only_content_after_saying():
    def handler(request):
        if request.method == "GET" and request.url.path.endswith("/export"):
            return httpx.Response(200, text="hello from voice agent")
        if request.method == "GET":
            return httpx.Response(200, json={"files": [DOC]})
        if request.method == "PATCH" and "/upload/" in request.url.path:
            assert request.content == b"hello from voice agent\nappended line"
            return httpx.Response(200, json=DOC)
        return httpx.Response(404, json={})
    res = json.loads(_svc(handler).drive_update(
        name_or_id="drive test",
        append_text="and a second line to the drive test file saying appended line"))
    assert res["updated"]


def test_delete_unrelated_single_match_is_not_found():
    # Live trap: only an unrelated zip matches the search; must not
    # substitute it for workspace-test-notes.txt.
    def handler(request):
        return httpx.Response(200, json={"files": [ZIP]})
    with pytest.raises(GoogleToolError, match="not found|No file matching"):
        _svc(handler).drive_delete(name_or_id="late workspace test notes dot t x t from drive")
    with pytest.raises(GoogleToolError, match="No file matching"):
        _svc(handler).drive_read(name_or_id="workspace-test-notes.txt")


def test_resolve_name_only_query_and_subset_match():
    seen = []
    def handler(request):
        seen.append(request.url.params.get("q", ""))
        return httpx.Response(200, json={"files": [{**DOC, "name": "a drive test"}]})
    meta = _svc(handler)._drive_resolve("drive test")
    assert meta["name"] == "a drive test"
    assert "name contains" in seen[0] and "fullText" not in seen[0]


def test_download_doc_exports_pdf_and_dedupes(tmp_path):
    def handler(request):
        if request.url.path.endswith("/export"):
            assert request.url.params["mimeType"] == "application/pdf"
            return httpx.Response(200, content=b"%PDF-fake")
        return httpx.Response(200, json={"files": [DOC]})
    svc = _svc(handler)
    res = json.loads(svc.drive_download(name_or_id="drive test", download_dir=tmp_path))
    assert res["downloaded"] and res["size_bytes"] == 9
    assert (tmp_path / "drive test.pdf").read_bytes() == b"%PDF-fake"
    res2 = json.loads(svc.drive_download(name_or_id="drive test", download_dir=tmp_path))
    assert res2["saved_to"].endswith("drive test (1).pdf")


def test_download_native_and_oversize(tmp_path):
    def handler(request):
        if request.url.params.get("alt") == "media":
            return httpx.Response(200, content=b"zip-bytes")
        return httpx.Response(200, json={"files": [ZIP]})
    res = json.loads(_svc(handler).drive_download(
        name_or_id="apache-tomcat-10.1.46-windows-x64.zip", download_dir=tmp_path))
    assert (tmp_path / "apache-tomcat-10.1.46-windows-x64.zip").exists()
    big = {**ZIP, "size": str(30 * 1024 * 1024)}
    def handler2(request):
        return httpx.Response(200, json={"files": [big]})
    with pytest.raises(GoogleToolError, match="25 MB"):
        _svc(handler2).drive_download(name_or_id=big["name"], download_dir=tmp_path)


def test_download_core_intent_confirmation():
    reg = ToolRegistry(groups=["safe", "knowledge", "web", "workspace", "google"], core_only=True)
    names = {t.name for t in reg.tools}
    assert "google_drive_download" in names
    assert reg.get("google_drive_download").requires_confirmation
    picked = select_tool_names("download drive test from google drive", names)
    assert "google_drive_download" in picked
    summary = summarize_confirmation("google_drive_download", {
        "name_or_id": "drive test", "format": "pdf", "size": "0.10 MB",
        "destination": "downloads folder in the app directory"})
    assert "Download" in summary["action"]
    assert "drive test" in summary["spoken_prompt"]
    assert "downloads folder" in summary["spoken_prompt"]
