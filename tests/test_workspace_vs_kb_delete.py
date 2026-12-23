"""Workspace (demo_workspace on disk) vs knowledge-base (uploaded) delete.

Live failure: conversation was about workspace files hello.txt and
workspace-test-notes.txt; user said bare "delete"; agent called
knowledge_base_delete on a stale kb-test-document.md that was not even
in the KB. workspace_delete_file existed but was not a core tool nor in
the intent subset, so KB delete was the only delete bound.
"""
from backend.agent.prompts import SYSTEM_PROMPT
from backend.tools.registry import ToolRegistry, select_tool_names


def _registry():
    return ToolRegistry(
        groups=["safe", "knowledge", "web", "workspace", "google", "telephony"],
        core_only=True,
    )


def _available():
    return {t.name for t in _registry().tools}


def test_workspace_delete_is_core_and_confirmation_gated():
    registry = _registry()
    assert "workspace_delete_file" in ToolRegistry.CORE_TOOL_NAMES
    definition = registry.get("workspace_delete_file")
    assert definition.requires_confirmation is True
    assert definition.group == "workspace"


def test_workspace_delete_phrases_bind_workspace_delete():
    available = _available()
    for phrase in (
        "delete hello.txt from my workspace",
        "remove workspace-test-notes.txt from demo_workspace",
        "delete the files in my codebase",
        "how many files do I have in my codebase? delete",
        # Bare follow-up after workspace discussion (recent tool names
        # are part of the routing text).
        "workspace_list_files workspace_read_file hello.txt delete",
    ):
        selected = select_tool_names(phrase, available)
        assert "workspace_delete_file" in selected, phrase


def test_kb_delete_phrases_still_bind_kb_delete():
    available = _available()
    for phrase in (
        "remove kb-test-document.md from my knowledge base",
        "delete the uploaded document",
        "how many files do I have in my knowledge base?",
    ):
        selected = select_tool_names(phrase, available)
        assert "knowledge_base_delete" in selected, phrase
        assert "knowledge_base_list" in selected, phrase


def test_workspace_list_search_read_routable_from_codebase_phrases():
    available = _available()
    selected = select_tool_names("list files in my codebase and read hello.txt", available)
    assert {"workspace_list_files", "workspace_search", "workspace_read_file"} <= selected


def test_prompt_disambiguates_workspace_vs_knowledge_base():
    assert "workspace_delete_file" in SYSTEM_PROMPT
    assert "different systems" in SYSTEM_PROMPT
    assert "Never call knowledge_base_delete for a workspace file" in SYSTEM_PROMPT
    assert "most recently discussed" in SYSTEM_PROMPT
    assert "never assume a filename from stale context" in SYSTEM_PROMPT
    assert "ask which one before calling any delete tool" in SYSTEM_PROMPT
