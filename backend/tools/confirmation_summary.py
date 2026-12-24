"""Human-readable confirmation summaries: exactly what a gated tool will do.

The confirmation modal and the spoken prompt are built from this summary, so
the user approves the real arguments (recipient, event time, filename and
which system it belongs to) instead of a bare tool name. Values are
truncated and secret-looking keys redacted; display arguments may already
have been resolved (e.g. "myself" -> the connected address) by the caller.
"""
from __future__ import annotations

import re
from typing import Any

from .audit import redact_arguments

_MAX_VALUE = 240
_MAX_BODY = 400

# tool -> (plain action, [(label, arg_key), ...]) ; missing/empty args skipped.
_SPECS: dict[str, tuple[str, list[tuple[str, str]]]] = {
    "google_gmail_send": ("Send an email via Gmail", [("To", "to"), ("Cc", "cc"), ("Bcc", "bcc"), ("Subject", "subject"), ("Body", "body")]),
    "google_gmail_reply": ("Reply to an email via Gmail (draft only if Draft only: yes)", [("To", "to"), ("Subject", "subject"), ("Draft only", "draft_only"), ("Body", "body")]),
    "google_gmail_draft": ("Create a Gmail draft", [("To", "to"), ("Cc", "cc"), ("Subject", "subject"), ("Body", "body")]),
    "graph_mail_send": ("Send an email via Outlook", [("To", "to"), ("Cc", "cc"), ("Subject", "subject"), ("Body", "body")]),
    "graph_mail_draft": ("Create an Outlook draft", [("To", "to"), ("Subject", "subject"), ("Body", "body")]),
    "google_calendar_create": ("Create a Google Calendar event", [("Title", "summary"), ("Starts", "start"), ("Ends", "end"), ("Attendees", "attendees"), ("Description", "description"), ("Google Meet", "add_google_meet"), ("Calendar", "calendar_id")]),
    "google_calendar_update": ("Update a Google Calendar event", [("Event ID", "event_id"), ("New title", "summary"), ("New start", "start"), ("New end", "end"), ("Calendar", "calendar_id")]),
    "google_calendar_cancel": ("Cancel a Google Calendar event", [("Event ID", "event_id"), ("Calendar", "calendar_id")]),
    "google_calendar_draft": ("Prepare a Google Calendar event preview", [("Title", "summary"), ("Starts", "start"), ("Ends", "end"), ("Attendees", "attendees")]),
    "graph_calendar_create": ("Create an Outlook calendar event", [("Title", "summary"), ("Starts", "start"), ("Ends", "end"), ("Attendees", "attendees")]),
    "graph_calendar_update": ("Update an Outlook calendar event", [("Event ID", "event_id"), ("New title", "summary"), ("New start", "start"), ("New end", "end")]),
    "graph_calendar_cancel": ("Cancel an Outlook calendar event", [("Event ID", "event_id")]),
    "workspace_create_file": ("Create a file in your workspace (demo_workspace folder)", [("File", "relative_path"), ("Overwrite existing", "overwrite"), ("Content", "content")]),
    "workspace_apply_patch": ("Edit a file in your workspace (demo_workspace folder)", [("File", "relative_path"), ("Replace", "old_text"), ("With", "new_text"), ("Replace all occurrences", "replace_all")]),
    "workspace_rename_file": ("Rename a file in your workspace (demo_workspace folder)", [("From", "source_path"), ("To", "destination_path")]),
    "workspace_delete_file": ("Delete a file from your workspace (demo_workspace folder, moved to trash)", [("File", "relative_path")]),
    "workspace_git_commit": ("Commit workspace files to git", [("Files", "relative_paths"), ("Message", "message")]),
    "workspace_git_revert_commit": ("Revert a git commit in your workspace", [("Commit", "commit_sha")]),
    "reminder_cancel": ("Cancel a reminder (not a calendar event)", [("Reminder matching", "query")]),
    "memory_forget": ("Forget a long-term memory about you (not a file or document)", [("Memory matching", "query")]),
    "knowledge_base_delete": ("Delete a document from your knowledge base (uploaded documents, not workspace files)", [("Document", "filename_or_source_id")]),
    "google_drive_create": ("Create a document in Google Drive (not workspace or knowledge base)", [("Name", "name"), ("Content", "content")]),
    "google_drive_update": ("Update a document in Google Drive (not workspace or knowledge base)", [("Document", "name_or_id"), ("Append", "append_text"), ("New content", "content"), ("New name", "name")]),
    "google_drive_delete": ("Move a file to Google Drive trash (not workspace or knowledge base)", [("Document", "name_or_id")]),
    "google_drive_download": ("Download a file from Google Drive to this computer", [("File", "name_or_id"), ("Format", "format"), ("Size", "size"), ("Destination", "destination")]),
    "graph_files_update": ("Update a file in OneDrive", [("File ID", "file_id"), ("Content", "content")]),
    "sms_send": ("Send an SMS", [("To", "to"), ("Message", "body")]),
    "sms_draft": ("Draft an SMS", [("To", "to"), ("Message", "body")]),
    "call_place": ("Place a phone call", [("To", "to"), ("Purpose", "purpose"), ("Message", "message")]),
    "call_draft": ("Draft a phone call", [("To", "to"), ("Purpose", "purpose"), ("Message", "message")]),
    "call_hangup": ("Hang up a phone call", [("Call ID", "call_id")]),
    "call_transcript": ("Fetch a call transcript", [("Call ID", "call_id")]),
    "device_command_execute": ("Run a command on a connected device", [("Device", "device_id"), ("Command", "command")]),
    "device_command_preview": ("Preview a device command", [("Device", "device_id"), ("Command", "command")]),
    "mern_create": ("Create a record in the connected app", [("Collection", "collection"), ("Data", "data")]),
    "mern_update": ("Update a record in the connected app", [("Collection", "collection"), ("Record ID", "record_id"), ("Data", "data")]),
    "mern_delete": ("Delete a record from the connected app", [("Collection", "collection"), ("Record ID", "record_id")]),
}

_SKIP_KEYS = {"workspace_root", "include_hidden", "idempotency_key", "expected_sha256"}


def _clean(value: Any, limit: int = _MAX_VALUE) -> str:
    if isinstance(value, bool):
        text = "yes" if value else "no"
    elif isinstance(value, (list, tuple)):
        text = ", ".join(_clean(item, 120) for item in value)
    elif isinstance(value, dict):
        text = ", ".join(f"{k}: {_clean(v, 80)}" for k, v in value.items())
    else:
        text = str(value)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def _present(value: Any) -> bool:
    return value is not None and value != "" and value != [] and value != {}


def summarize_confirmation(tool_name: str, arguments: dict[str, Any] | None) -> dict[str, Any]:
    """Return {action, details:[{label,value}], prompt, spoken_prompt}."""
    args = redact_arguments(dict(arguments or {}))
    spec = _SPECS.get(tool_name)
    if spec:
        action, fields = spec
        details = []
        for label, key in fields:
            value = args.get(key)
            if not _present(value):
                continue
            # Defaults that carry no decision value.
            if key == "calendar_id" and value == "primary":
                continue
            if key in {"overwrite", "replace_all"} and value is False:
                continue
            limit = _MAX_BODY if key in {"body", "content", "message", "description"} else _MAX_VALUE
            details.append({"label": label, "value": _clean(value, limit)})
    else:
        action = f"Run '{tool_name}'"
        details = [
            {"label": key.replace("_", " ").title(), "value": _clean(value)}
            for key, value in args.items()
            if key not in _SKIP_KEYS and _present(value)
        ][:8]
    detail_text = "; ".join(f"{d['label']}: {d['value']}" for d in details)
    prompt = f"{action}?" + (f" {detail_text}" if detail_text else "")
    spoken = f"Please confirm. {action}."
    if detail_text:
        spoken += f" {detail_text}."
    spoken += " Approve or reject in the confirmation prompt."
    return {"action": action, "details": details, "prompt": prompt, "spoken_prompt": spoken}
