"""Spoken-filename workspace delete/read/search + honest not-found.

Live failure: hello.txt was already in .voice_agent_trash; user said
'Delete hello dot d x t file from workspace', workspace_delete_file
failed with 'Workspace path is not an accessible file', and the agent
then falsely claimed it had no permission to delete.
"""
import asyncio
import json

import pytest

from backend.agent.prompts import SYSTEM_PROMPT
from backend.tools.workspace_tools import (
    WorkspaceService,
    WorkspaceToolError,
    fuzzy_filename_match,
    normalize_spoken_filename,
)


def service(tmp_path):
    return WorkspaceService(roots=[str(tmp_path)], max_results=20)


@pytest.mark.parametrize("spoken,expected", [
    ("hello dot t x t", "hello.txt"),
    ("hello dot txt", "hello.txt"),
    ("hello . txt", "hello.txt"),
    ("hello dot t x t file", "hello.txt"),
    ("kb-test-document dot m d", "kb-test-document.md"),
    ("data dot j s o n", "data.json"),
    ("report dot p d f", "report.pdf"),
    ("script dot p y", "script.py"),
    ("meeting underscore notes dot txt", "meeting_notes.txt"),
    ("hello.txt", "hello.txt"),
])
def test_normalize_spoken_filename(spoken, expected):
    assert normalize_spoken_filename(spoken) == expected


def test_fuzzy_match_misheard_extension_and_ambiguity():
    files = ["hello.txt", "meeting_notes.txt", "project_overview.md"]
    assert fuzzy_filename_match("hello.dxt", files) == "hello.txt"
    assert fuzzy_filename_match("meeting notes.txt", files) == "meeting_notes.txt"
    assert fuzzy_filename_match("nonexistent.xyz", files) is None
    assert fuzzy_filename_match("a.txt", ["a.txt", "a_txt"]) == "a.txt"


def test_delete_spoken_filename(tmp_path):
    (tmp_path / "hello.txt").write_text("hi", encoding="utf-8")
    result = json.loads(service(tmp_path).delete_file(relative_path="hello dot t x t"))
    assert result["original_path"] == "hello.txt"
    assert result["reversible"] is True
    assert not (tmp_path / "hello.txt").exists()


def test_delete_misheard_extension_fuzzy_matches(tmp_path):
    (tmp_path / "hello.txt").write_text("hi", encoding="utf-8")
    result = json.loads(service(tmp_path).delete_file(relative_path="hello.dxt"))
    assert result["original_path"] == "hello.txt"


def test_delete_already_trashed_is_honest_with_listing(tmp_path):
    (tmp_path / "hello.txt").write_text("hi", encoding="utf-8")
    (tmp_path / "meeting_notes.txt").write_text("notes", encoding="utf-8")
    workspace = service(tmp_path)
    workspace.delete_file(relative_path="hello.txt")
    with pytest.raises(WorkspaceToolError) as excinfo:
        workspace.delete_file(relative_path="hello dot t x t")
    message = str(excinfo.value)
    assert "not found" in message.lower()
    assert "already in the workspace trash" in message
    assert "meeting_notes.txt" in message
    assert "not an accessible file" not in message


def test_delete_nonexistent_lists_current_files(tmp_path):
    (tmp_path / "workspace-test-notes.txt").write_text("x", encoding="utf-8")
    with pytest.raises(WorkspaceToolError) as excinfo:
        service(tmp_path).delete_file(relative_path="ghost dot txt")
    message = str(excinfo.value)
    assert "ghost.txt" in message
    assert "workspace-test-notes.txt" in message
    assert "not an accessible file" not in message


def test_delete_outside_workspace_still_rejected_as_unsafe(tmp_path):
    with pytest.raises(WorkspaceToolError, match="stay inside|outside"):
        service(tmp_path).delete_file(relative_path="../outside.txt")


def test_read_and_search_spoken_filename(tmp_path):
    (tmp_path / "hello.txt").write_text("test successful\n", encoding="utf-8")
    workspace = service(tmp_path)
    read = json.loads(workspace.read_file(relative_path="hello dot t x t"))
    assert read["path"] == "hello.txt"
    assert "test successful" in read["content"]
    search = json.loads(workspace.search(query="hello dot t x t"))
    assert any(item["path"] == "hello.txt" for item in search["items"])
    fuzzy_search = json.loads(workspace.search(query="hello.dxt"))
    assert any(item["path"] == "hello.txt" for item in fuzzy_search["items"])


def test_read_missing_file_helpful_error(tmp_path):
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    with pytest.raises(WorkspaceToolError, match="not found"):
        service(tmp_path).read_file(relative_path="missing dot txt")


def test_prompt_never_claims_no_delete_permission():
    assert "never claim you lack permission" in SYSTEM_PROMPT
    assert "hello dot t x t" in SYSTEM_PROMPT
    assert "list the current files" in SYSTEM_PROMPT


def test_kb_delete_spoken_filename(monkeypatch):
    from backend.tools import knowledge_tools

    deleted = []

    class FakeStore:
        async def list_sources(self, *, user_id, tenant_id):
            return [{"source_id": "abc", "filename": "kb-test-document.md"}]

        async def delete_source(self, *, user_id, tenant_id, source_id):
            deleted.append(source_id)
            return 3

    class FakeRetriever:
        store = FakeStore()

    monkeypatch.setattr(knowledge_tools, "get_default_retriever", lambda: FakeRetriever())
    result = asyncio.run(
        knowledge_tools.knowledge_base_delete.ainvoke(
            {"filename_or_source_id": "kb-test-document dot m d"}
        )
    )
    assert deleted == ["abc"]
    assert "kb-test-document.md" in result
