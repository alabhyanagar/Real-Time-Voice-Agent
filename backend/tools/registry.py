"""Tool registration and policy metadata."""

from dataclasses import dataclass
from typing import Sequence

from langchain_core.tools import BaseTool

from .safe_tools import calculate, get_current_time, time_difference
from .knowledge_tools import knowledge_base_delete, knowledge_base_list
from .memory_tools import memory_forget, memory_list, memory_remember
from .reminder_tools import daily_briefing, reminder_cancel, reminder_create, reminder_list
from .schemas import ToolRisk
from .web_tools import get_weather, web_extract_facts, web_fetch, web_search, web_summarize
from .google_tools import (
    CALENDAR_FREEBUSY_SCOPE,
    CALENDAR_EVENTS_SCOPE,
    CALENDAR_READ_SCOPE,
    DRIVE_FILE_SCOPE,
    DRIVE_METADATA_SCOPE,
    DRIVE_READ_SCOPE,
    DRIVE_SCOPE,
    GMAIL_COMPOSE_SCOPE,
    GMAIL_READ_SCOPE,
    GMAIL_SEND_SCOPE,
    google_account_profile,
    google_calendar_cancel,
    google_calendar_create,
    google_calendar_draft,
    google_calendar_freebusy,
    google_calendar_list,
    google_calendar_update,
    google_contacts_search,
    google_drive_create,
    google_drive_delete,
    google_drive_download,
    google_drive_read,
    google_drive_search,
    google_drive_update,
    google_gmail_draft,
    google_gmail_inbox_summary,
    google_gmail_read_aloud,
    google_gmail_reply,
    google_gmail_read,
    google_gmail_summarize,
    google_gmail_send,
    google_gmail_search,
)
from .graph_tools import (
    GRAPH_CALENDAR_READ, GRAPH_CALENDAR_WRITE, GRAPH_FILES_READ, GRAPH_FILES_WRITE,
    GRAPH_MAIL_READ, GRAPH_MAIL_SEND, GRAPH_MAIL_WRITE,
    graph_calendar_cancel, graph_calendar_create, graph_calendar_find_time,
    graph_calendar_list, graph_calendar_update, graph_files_read, graph_files_search,
    graph_files_update, graph_mail_draft, graph_mail_read, graph_mail_search,
    graph_mail_send,
)
from .workspace_tools import (
    workspace_apply_patch,
    workspace_create_file,
    workspace_delete_file,
    workspace_git_commit,
    workspace_git_diff,
    workspace_git_revert_commit,
    workspace_git_status,
    workspace_list_files,
    workspace_preview_patch,
    workspace_read_file,
    workspace_rename_file,
    workspace_search,
)
from .integration_tools import (
    ESP32_CONTROL_SCOPE, ESP32_READ_SCOPE, MERN_READ_SCOPE, MERN_WRITE_SCOPE,
    device_command_execute, device_command_preview, device_status, mern_create,
    mern_delete, mern_search, mern_update, sensor_history, sensor_read,
)
from .telephony_tools import call_draft, call_hangup, call_place, call_status, call_transcript, sms_draft, sms_send


@dataclass(frozen=True)
class ToolDefinition:
    """A LangChain tool plus execution policy used by the agent graph."""

    tool: BaseTool
    risk_level: ToolRisk = "low"
    requires_confirmation: bool = False
    timeout_seconds: float = 15.0
    required_scopes: tuple[str, ...] = ()
    allowed_clients: tuple[str, ...] = ()
    rate_limit: int | None = None
    audit_required: bool = True
    idempotent: bool = False
    group: str = "general"

    def __post_init__(self):
        if self.timeout_seconds <= 0:
            raise ValueError("Tool timeout must be positive")
        if self.rate_limit is not None and self.rate_limit <= 0:
            raise ValueError("Tool rate limit must be positive")


class ToolRegistry:
    """Explicit allow-list of tools exposed to the model."""

    CORE_TOOL_NAMES = frozenset({
        "calculate",
        "get_current_time",
        "time_difference",
        "knowledge_base_list",
        "knowledge_base_delete",
        "memory_remember",
        "memory_list",
        "memory_forget",
        "reminder_create",
        "reminder_list",
        "reminder_cancel",
        "daily_briefing",
        "web_search",
        "web_fetch",
        "get_weather",
        "workspace_list_files",
        "workspace_search",
        "workspace_read_file",
        "workspace_create_file",
        "workspace_apply_patch",
        "workspace_delete_file",
        "google_gmail_search",
        "google_gmail_read",
        "google_gmail_inbox_summary",
        "google_gmail_read_aloud",
        "google_gmail_draft",
        "google_gmail_reply",
        "google_gmail_send",
        "google_calendar_list",
        "google_calendar_create",
        "google_calendar_update",
        "google_calendar_cancel",
        "google_contacts_search",
        "google_account_profile",
        "google_drive_search",
        "google_drive_read",
        "google_drive_create",
        "google_drive_update",
        "google_drive_delete",
        "google_drive_download",
        "sms_send",
        "call_place",
    })

    def __init__(
        self,
        definitions: Sequence[ToolDefinition] | None = None,
        groups: Sequence[str] | None = None,
        core_only: bool = False,
    ):
        all_definitions = tuple(definitions or (
            ToolDefinition(calculate, group="safe"),
            ToolDefinition(get_current_time, group="safe"),
            ToolDefinition(time_difference, group="safe"),
            ToolDefinition(knowledge_base_list, group="knowledge"),
            ToolDefinition(knowledge_base_delete, risk_level="high", requires_confirmation=True, group="knowledge"),
            ToolDefinition(memory_remember, group="memory"),
            ToolDefinition(memory_list, group="memory"),
            ToolDefinition(memory_forget, risk_level="high", requires_confirmation=True, group="memory"),
            ToolDefinition(reminder_create, group="reminders"),
            ToolDefinition(reminder_list, group="reminders"),
            ToolDefinition(reminder_cancel, risk_level="medium", requires_confirmation=True, group="reminders"),
            ToolDefinition(daily_briefing, timeout_seconds=30.0, rate_limit=10, group="reminders"),
            ToolDefinition(workspace_list_files, timeout_seconds=10.0, group="workspace"),
            ToolDefinition(workspace_search, timeout_seconds=15.0, group="workspace"),
            ToolDefinition(workspace_read_file, timeout_seconds=10.0, group="workspace"),
            ToolDefinition(workspace_preview_patch, timeout_seconds=10.0, group="workspace"),
            ToolDefinition(workspace_create_file, risk_level="medium", requires_confirmation=True, timeout_seconds=10.0, group="workspace"),
            ToolDefinition(workspace_apply_patch, risk_level="medium", requires_confirmation=True, timeout_seconds=10.0, group="workspace"),
            ToolDefinition(workspace_rename_file, risk_level="medium", requires_confirmation=True, timeout_seconds=10.0, group="workspace"),
            ToolDefinition(workspace_delete_file, risk_level="high", requires_confirmation=True, timeout_seconds=10.0, group="workspace"),
            ToolDefinition(workspace_git_status, timeout_seconds=10.0, rate_limit=30, group="workspace"),
            ToolDefinition(workspace_git_diff, timeout_seconds=10.0, rate_limit=30, group="workspace"),
            ToolDefinition(workspace_git_commit, risk_level="medium", requires_confirmation=True, timeout_seconds=20.0, rate_limit=5, group="workspace"),
            ToolDefinition(workspace_git_revert_commit, risk_level="high", requires_confirmation=True, timeout_seconds=20.0, rate_limit=5, group="workspace"),
            ToolDefinition(web_search, timeout_seconds=15.0, rate_limit=30, group="web"),
            ToolDefinition(web_fetch, timeout_seconds=15.0, rate_limit=60, group="web"),
            ToolDefinition(get_weather, timeout_seconds=15.0, rate_limit=30, group="web"),
            ToolDefinition(web_summarize, timeout_seconds=10.0, rate_limit=30, group="web"),
            ToolDefinition(web_extract_facts, timeout_seconds=10.0, rate_limit=30, group="web"),
            ToolDefinition(google_gmail_search, required_scopes=(GMAIL_READ_SCOPE,), timeout_seconds=15.0, rate_limit=30, group="google"),
            ToolDefinition(google_gmail_read, required_scopes=(GMAIL_READ_SCOPE,), timeout_seconds=15.0, rate_limit=30, group="google"),
            ToolDefinition(google_gmail_inbox_summary, required_scopes=(GMAIL_READ_SCOPE,), timeout_seconds=20.0, rate_limit=20, group="google"),
            ToolDefinition(google_gmail_read_aloud, required_scopes=(GMAIL_READ_SCOPE,), timeout_seconds=15.0, rate_limit=30, group="google"),
            ToolDefinition(google_gmail_reply, risk_level="high", requires_confirmation=True, required_scopes=(GMAIL_SEND_SCOPE,), timeout_seconds=15.0, rate_limit=15, group="google"),
            ToolDefinition(google_gmail_summarize, required_scopes=(GMAIL_READ_SCOPE,), timeout_seconds=15.0, rate_limit=20, group="google"),
            ToolDefinition(google_calendar_list, required_scopes=(CALENDAR_READ_SCOPE,), timeout_seconds=15.0, rate_limit=30, group="google"),
            ToolDefinition(google_account_profile, timeout_seconds=15.0, rate_limit=30, group="google"),
            ToolDefinition(google_contacts_search, timeout_seconds=15.0, rate_limit=30, group="google"),
            ToolDefinition(google_calendar_freebusy, required_scopes=(CALENDAR_FREEBUSY_SCOPE,), timeout_seconds=15.0, rate_limit=30, group="google"),
            ToolDefinition(google_calendar_draft, risk_level="medium", requires_confirmation=True, required_scopes=(CALENDAR_EVENTS_SCOPE,), timeout_seconds=10.0, rate_limit=20, group="google"),
            ToolDefinition(google_gmail_draft, risk_level="medium", requires_confirmation=True, required_scopes=(GMAIL_COMPOSE_SCOPE,), timeout_seconds=15.0, rate_limit=10, group="google"),
            ToolDefinition(google_gmail_send, risk_level="high", requires_confirmation=True, required_scopes=(GMAIL_SEND_SCOPE,), timeout_seconds=15.0, rate_limit=15, group="google"),
            ToolDefinition(google_calendar_create, risk_level="medium", requires_confirmation=True, required_scopes=(CALENDAR_EVENTS_SCOPE,), timeout_seconds=15.0, rate_limit=10, group="google"),
            ToolDefinition(google_calendar_update, risk_level="medium", requires_confirmation=True, required_scopes=(CALENDAR_EVENTS_SCOPE,), timeout_seconds=15.0, rate_limit=10, group="google"),
            ToolDefinition(google_calendar_cancel, risk_level="high", requires_confirmation=True, required_scopes=(CALENDAR_EVENTS_SCOPE,), timeout_seconds=15.0, rate_limit=5, group="google"),
            ToolDefinition(google_drive_search, required_scopes=(DRIVE_METADATA_SCOPE,), timeout_seconds=15.0, rate_limit=30, group="google"),
            ToolDefinition(google_drive_read, required_scopes=(DRIVE_READ_SCOPE,), timeout_seconds=15.0, rate_limit=30, group="google"),
            ToolDefinition(google_drive_create, risk_level="medium", requires_confirmation=True, required_scopes=(DRIVE_SCOPE,), timeout_seconds=15.0, rate_limit=10, group="google"),
            ToolDefinition(google_drive_update, risk_level="medium", requires_confirmation=True, required_scopes=(DRIVE_SCOPE,), timeout_seconds=15.0, rate_limit=10, group="google"),
            ToolDefinition(google_drive_delete, risk_level="high", requires_confirmation=True, required_scopes=(DRIVE_SCOPE,), timeout_seconds=15.0, rate_limit=5, group="google"),
            ToolDefinition(google_drive_download, risk_level="medium", requires_confirmation=True, required_scopes=(DRIVE_READ_SCOPE,), timeout_seconds=30.0, rate_limit=10, group="google"),
            ToolDefinition(graph_mail_search, required_scopes=(GRAPH_MAIL_READ,), timeout_seconds=15.0, rate_limit=30, group="microsoft"),
            ToolDefinition(graph_mail_read, required_scopes=(GRAPH_MAIL_READ,), timeout_seconds=15.0, rate_limit=30, group="microsoft"),
            ToolDefinition(graph_mail_draft, risk_level="medium", requires_confirmation=True, required_scopes=(GRAPH_MAIL_WRITE,), timeout_seconds=15.0, rate_limit=10, group="microsoft"),
            ToolDefinition(graph_mail_send, risk_level="high", requires_confirmation=True, required_scopes=(GRAPH_MAIL_SEND,), timeout_seconds=15.0, rate_limit=5, group="microsoft"),
            ToolDefinition(graph_calendar_list, required_scopes=(GRAPH_CALENDAR_READ,), timeout_seconds=15.0, rate_limit=30, group="microsoft"),
            ToolDefinition(graph_calendar_find_time, required_scopes=(GRAPH_CALENDAR_READ,), timeout_seconds=15.0, rate_limit=20, group="microsoft"),
            ToolDefinition(graph_calendar_create, risk_level="medium", requires_confirmation=True, required_scopes=(GRAPH_CALENDAR_WRITE,), timeout_seconds=15.0, rate_limit=10, group="microsoft"),
            ToolDefinition(graph_calendar_update, risk_level="medium", requires_confirmation=True, required_scopes=(GRAPH_CALENDAR_WRITE,), timeout_seconds=15.0, rate_limit=10, group="microsoft"),
            ToolDefinition(graph_calendar_cancel, risk_level="high", requires_confirmation=True, required_scopes=(GRAPH_CALENDAR_WRITE,), timeout_seconds=15.0, rate_limit=5, group="microsoft"),
            ToolDefinition(graph_files_search, required_scopes=(GRAPH_FILES_READ,), timeout_seconds=15.0, rate_limit=30, group="microsoft"),
            ToolDefinition(graph_files_read, required_scopes=(GRAPH_FILES_READ,), timeout_seconds=15.0, rate_limit=30, group="microsoft"),
            ToolDefinition(graph_files_update, risk_level="medium", requires_confirmation=True, required_scopes=(GRAPH_FILES_WRITE,), timeout_seconds=15.0, rate_limit=10, group="microsoft"),
            ToolDefinition(sensor_read, required_scopes=(ESP32_READ_SCOPE,), timeout_seconds=15.0, rate_limit=30, group="integration"),
            ToolDefinition(sensor_history, required_scopes=(ESP32_READ_SCOPE,), timeout_seconds=15.0, rate_limit=30, group="integration"),
            ToolDefinition(device_status, required_scopes=(ESP32_READ_SCOPE,), timeout_seconds=15.0, rate_limit=30, group="integration"),
            ToolDefinition(device_command_preview, risk_level="medium", requires_confirmation=True, required_scopes=(ESP32_CONTROL_SCOPE,), timeout_seconds=15.0, rate_limit=20, group="integration"),
            ToolDefinition(device_command_execute, risk_level="high", requires_confirmation=True, required_scopes=(ESP32_CONTROL_SCOPE,), timeout_seconds=15.0, rate_limit=5, group="integration"),
            ToolDefinition(mern_search, required_scopes=(MERN_READ_SCOPE,), timeout_seconds=15.0, rate_limit=30, group="integration"),
            ToolDefinition(mern_create, risk_level="medium", requires_confirmation=True, required_scopes=(MERN_WRITE_SCOPE,), timeout_seconds=15.0, rate_limit=10, group="integration"),
            ToolDefinition(mern_update, risk_level="medium", requires_confirmation=True, required_scopes=(MERN_WRITE_SCOPE,), timeout_seconds=15.0, rate_limit=10, group="integration"),
            ToolDefinition(mern_delete, risk_level="high", requires_confirmation=True, required_scopes=(MERN_WRITE_SCOPE,), timeout_seconds=15.0, rate_limit=5, group="integration"),
            ToolDefinition(sms_draft, risk_level="medium", requires_confirmation=True, timeout_seconds=15.0, rate_limit=10, group="telephony"),
            ToolDefinition(sms_send, risk_level="high", requires_confirmation=True, timeout_seconds=15.0, rate_limit=5, idempotent=True, group="telephony"),
            ToolDefinition(call_draft, risk_level="medium", requires_confirmation=True, timeout_seconds=15.0, rate_limit=10, group="telephony"),
            ToolDefinition(call_place, risk_level="high", requires_confirmation=True, timeout_seconds=20.0, rate_limit=3, idempotent=True, group="telephony"),
            ToolDefinition(call_status, timeout_seconds=15.0, rate_limit=30, group="telephony"),
            ToolDefinition(call_hangup, risk_level="high", requires_confirmation=True, timeout_seconds=15.0, rate_limit=10, group="telephony"),
            ToolDefinition(call_transcript, risk_level="high", requires_confirmation=True, timeout_seconds=15.0, rate_limit=10, group="telephony"),
        ))
        if groups is not None and "all" not in groups:
            allowed_groups = {str(g).strip().lower() for g in groups if str(g).strip()}
            filtered = tuple(d for d in all_definitions if d.group in allowed_groups)
        else:
            filtered = all_definitions
        if core_only and definitions is None:
            filtered = tuple(d for d in filtered if d.tool.name in self.CORE_TOOL_NAMES)
        self.definitions = filtered
        names = [definition.tool.name for definition in self.definitions]
        if len(names) != len(set(names)):
            raise ValueError("Tool names must be unique")

    @property
    def tools(self) -> list[BaseTool]:
        return [definition.tool for definition in self.definitions]

    def get(self, name: str) -> ToolDefinition:
        for definition in self.definitions:
            if definition.tool.name == name:
                return definition
        raise KeyError(f"Tool is not registered: {name}")


# --- Intent-based tool subsetting (rate-limit footprint) -------------------
# Binding all core tools every turn costs ~2.2k schema tokens per LLM call;
# on Groq's 8k TPM tier a couple of tool turns exhaust the minute. Bind only
# the groups the recent conversation actually mentions. Safe + knowledge-base
# tools are always present; ambiguous follow-ups keep groups named by recent
# tool calls/messages. Executor still enforces policy for every definition.
_ALWAYS = {"calculate", "get_current_time", "time_difference",
           "knowledge_base_list", "knowledge_base_delete"}
_INTENT_GROUPS = (
    (("remind", "reminder", "reminders", "daily briefing", "my briefing", "briefing", "what does my day"), {"reminder_create", "reminder_list", "reminder_cancel", "daily_briefing"}),
    (("remember", "forget", "what do you remember", "memory", "memories", "my favourite", "my favorite", "i prefer"), {"memory_remember", "memory_list", "memory_forget"}),
    (("knowledge base", "knowledge-base", "document", "uploaded", "upload", "file"), {"knowledge_base_list", "knowledge_base_delete"}),
    (("email", "gmail", "inbox", "mail", "send it", "reply", "unread", "draft"), {"google_gmail_search", "google_gmail_read", "google_gmail_inbox_summary", "google_gmail_read_aloud", "google_gmail_draft", "google_gmail_reply", "google_gmail_send", "google_contacts_search", "google_account_profile"}),
    (("calendar", "event", "meeting", "schedule", "appointment", "tomorrow", "reschedule", "cancel"), {"google_calendar_list", "google_calendar_create", "google_calendar_update", "google_calendar_cancel", "google_contacts_search"}),
    (("contact", "phone number", "address of"), {"google_contacts_search", "google_account_profile"}),
    (("drive", "google drive", "document in drive", "in my drive", "resume", "spreadsheet", "google doc", "download"), {"google_drive_search", "google_drive_read", "google_drive_create", "google_drive_update", "google_drive_delete", "google_drive_download"}),
    (("workspace", "codebase", "demo_workspace", "demo workspace", "file", "folder", "document in my", "notes.txt", ".md", ".txt", "delete", "remove"), {"workspace_list_files", "workspace_search", "workspace_read_file", "workspace_create_file", "workspace_apply_patch", "workspace_delete_file"}),
    (("weather", "temperature", "rain"), {"get_weather", "web_search"}),
    (("search", "news", "latest", "who is", "what is the", "look up", "website", "url", "http"), {"web_search", "web_fetch"}),
    (("call", "sms", "text message", "phone"), {"call_place", "sms_send", "google_contacts_search"}),
    (("my gmail", "my email address", "connected account"), {"google_account_profile"}),
)


def select_tool_names(recent_text: str, available: set[str]) -> set[str]:
    """Tool names to bind for a turn, from recent conversation text."""
    text = f" {recent_text.lower()} "
    selected = set(_ALWAYS)
    for keywords, names in _INTENT_GROUPS:
        if any(keyword in text for keyword in keywords):
            selected |= names
    # Tool names already used this conversation keep their group available
    # for follow-ups like "list them" / "send it to him".
    for name in available:
        if name in text:
            selected.add(name)
    return selected & available
