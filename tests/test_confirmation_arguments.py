"""Confirmation prompts must show/hear the exact arguments before approval."""
import asyncio
from pathlib import Path

from backend.protocol.messages import ToolConfirmationEvent
from backend.tools.confirmation_summary import summarize_confirmation
from backend.tools.executor import ToolExecutor
from backend.tools.registry import ToolDefinition, ToolRegistry
from backend.tools.schemas import ToolCallRequest, ToolContext
from langchain_core.tools import tool


def details(summary):
    return {d["label"]: d["value"] for d in summary["details"]}


def test_email_summary_shows_recipient_subject_body():
    s = summarize_confirmation("google_gmail_send", {"to": "a@example.com (yourself)", "subject": "Hello", "body": "hi there"})
    assert s["action"] == "Send an email via Gmail"
    assert details(s) == {"To": "a@example.com (yourself)", "Subject": "Hello", "Body": "hi there"}
    assert "a@example.com" in s["spoken_prompt"] and "Hello" in s["prompt"]


def test_calendar_create_shows_title_times_attendees():
    s = summarize_confirmation("google_calendar_create", {
        "summary": "Meeting", "start": "2026-12-24T10:00:00+05:30",
        "end": "2026-12-24T11:00:00+05:30", "attendees": ["x@example.com"],
        "calendar_id": "primary", "add_google_meet": True})
    d = details(s)
    assert d["Title"] == "Meeting" and "+05:30" in d["Starts"] and d["Attendees"] == "x@example.com"
    assert "Calendar" not in d  # primary default carries no decision value


def test_calendar_cancel_and_update():
    assert details(summarize_confirmation("google_calendar_cancel", {"event_id": "ev1"})) == {"Event ID": "ev1"}
    d = details(summarize_confirmation("google_calendar_update", {"event_id": "ev1", "start": "2026-12-24T09:30:00+05:30"}))
    assert d["New start"].startswith("2026-12-24T09:30")


def test_workspace_vs_kb_delete_named_by_system():
    w = summarize_confirmation("workspace_delete_file", {"relative_path": "hello.txt"})
    k = summarize_confirmation("knowledge_base_delete", {"filename_or_source_id": "kb-test-document.md"})
    assert "workspace" in w["action"] and "demo_workspace" in w["action"]
    assert "knowledge base" in k["action"] and "not workspace" in k["action"]
    assert details(w)["File"] == "hello.txt"
    assert details(k)["Document"] == "kb-test-document.md"


def test_workspace_create_patch_sms_call():
    assert details(summarize_confirmation("workspace_create_file", {"relative_path": "a.txt", "content": "x"}))["Content"] == "x"
    p = details(summarize_confirmation("workspace_apply_patch", {"relative_path": "a.txt", "old_text": "old", "new_text": "new"}))
    assert p == {"File": "a.txt", "Replace": "old", "With": "new"}
    assert details(summarize_confirmation("sms_send", {"to": "+91...", "body": "hi"}))["Message"] == "hi"
    assert details(summarize_confirmation("call_place", {"to": "+91...", "purpose": "check"}))["Purpose"] == "check"


def test_truncation_and_secret_redaction():
    s = summarize_confirmation("google_gmail_send", {"to": "a@example.com", "subject": "s", "body": "x" * 5000})
    assert len(details(s)["Body"]) <= 400 and details(s)["Body"].endswith("…")
    g = summarize_confirmation("some_tool", {"api_key": "sekret", "name": "n"})
    assert "sekret" not in g["prompt"] and "[REDACTED]" in g["prompt"]


@tool
def demo_send(to: str, subject: str) -> str:
    """Demo gated tool."""
    return "sent"


def test_executor_confirmation_payload_contains_arguments():
    events = []

    async def on_status(payload):
        events.append(payload)

    registry = ToolRegistry((ToolDefinition(demo_send, risk_level="high", requires_confirmation=True),))
    executor = ToolExecutor(registry, on_status=on_status)
    ctx = ToolContext(session_id="s", user_id="u", turn_id="t", generation_id="g")
    result = asyncio.run(executor.execute(
        ToolCallRequest(tool_name="demo_send", call_id="c1", arguments={"to": "a@example.com", "subject": "Hi"}), ctx))
    assert result.status == "confirmation_required"
    assert {d["label"]: d["value"] for d in result.confirmation_details} == {"To": "a@example.com", "Subject": "Hi"}
    assert "a@example.com" in result.confirmation_spoken_prompt
    emitted = [e for e in events if e["status"] == "confirmation_required"][0]
    assert emitted["details"] == result.confirmation_details
    assert emitted["spoken_prompt"] == result.confirmation_spoken_prompt
    # Reject path unchanged: nothing executes.
    rejected = asyncio.run(executor.reject_confirmation(result.confirmation_id, ctx))
    assert rejected.status == "cancelled"


def test_protocol_event_carries_details():
    ev = ToolConfirmationEvent(session_id="s", turn_id="t", tool_name="google_gmail_send",
                               confirmation_id="c", prompt="p", action="Send an email via Gmail",
                               details=[{"label": "To", "value": "a@example.com"}],
                               spoken_prompt="Please confirm.")
    dumped = ev.model_dump()
    assert dumped["details"][0]["value"] == "a@example.com"
    assert dumped["spoken_prompt"] == "Please confirm."


def test_frontend_renders_details_and_spoken_wiring():
    root = Path(__file__).resolve().parents[1]
    html = (root / "frontend/index.html").read_text()
    js = (root / "frontend/static/app_modular.js").read_text()
    orch = (root / "backend/services/pipeline_orchestrator.py").read_text()
    assert 'id="confirmation-details"' in html
    assert "data.details" in js and "confirmationDetails" in js
    assert "spoken_prompt" in orch and "_confirmation_prompt_tasks" in orch
