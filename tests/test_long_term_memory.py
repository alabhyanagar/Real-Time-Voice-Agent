import pytest
from backend.memory.long_term import LongTermMemoryStore, extract_auto_memories
from backend.tools.registry import ToolRegistry, select_tool_names
from backend.tools.confirmation_summary import summarize_confirmation
from backend.agent.prompts import build_system_prompt

@pytest.fixture()
def store(tmp_path):
    return LongTermMemoryStore(str(tmp_path / "state.sqlite3"))

def test_remember_dedupe_conflict_and_persist(store, tmp_path):
    assert store.remember("u1", "u1", "my favourite colour is blue")["stored"]
    assert store.remember("u1", "u1", "my favourite colour is blue")["duplicate"]
    r = store.remember("u1", "u1", "my favourite colour is green")
    assert r["replaced"] == "my favourite colour is blue"
    assert [m["text"] for m in store.list_memories("u1", "u1")] == ["my favourite colour is green"]
    reopened = LongTermMemoryStore(str(tmp_path / "state.sqlite3"))
    assert reopened.list_memories("u1", "u1")[0]["text"].endswith("green")
    assert reopened.list_memories("other", "other") == []

def test_secrets_rejected(store):
    assert not store.remember("u", "u", "my password is hunter2")["stored"]
    assert extract_auto_memories("remember that my api key is abc") == []

def test_forget_match_ambiguous_and_that(store):
    store.remember("u", "u", "I like tea")
    store.remember("u", "u", "I like coffee")
    assert store.forget("u", "u", "tea")["forgotten"] == ["I like tea"]
    assert store.forget("u", "u", "spaceships")["forgotten"] == []
    assert store.forget("u", "u", "that")["forgotten"] == ["I like coffee"]

def test_auto_capture_only_clear_first_person():
    assert extract_auto_memories("Remember that my dog is Biscuit")
    assert extract_auto_memories("I prefer short answers")
    assert extract_auto_memories("What is my favourite colour?") == []
    assert extract_auto_memories("Send an email to my mother") == []
    assert extract_auto_memories("The weather is nice") == []

def test_relevant_cap_and_prompt_injection(store):
    for i in range(30):
        store.remember("u", "u", f"fact number {i} about topic{i} " + "x" * 80)
    store.remember("u", "u", "my favourite colour is green")
    rel = store.relevant("u", "u", "what colour should I pick", max_chars=300)
    assert sum(len(x) + 2 for x in rel) <= 300
    assert "green" in build_system_prompt(None, rel)

def test_registry_routing_and_confirmation():
    reg = ToolRegistry(groups=["safe", "knowledge", "memory"], core_only=True)
    names = {d.tool.name for d in reg.definitions}
    assert {"memory_remember", "memory_list", "memory_forget"} <= names
    assert reg.get("memory_forget").requires_confirmation
    picked = select_tool_names("what do you remember about me", names)
    assert "memory_list" in picked
    summary = summarize_confirmation("memory_forget", {"query": "favourite colour"})
    assert "long-term memory" in summary["action"]
