"""Deterministic session state model."""
try:
    from enum import StrEnum
except ImportError:
    from enum import Enum

    class StrEnum(str, Enum):
        pass

class SessionState(StrEnum):
    IDLE = "IDLE"
    CONNECTING = "CONNECTING"
    LISTENING = "LISTENING"
    USER_SPEAKING = "USER_SPEAKING"
    PROCESSING = "PROCESSING"
    TOOL_PENDING = "TOOL_PENDING"
    TOOL_RUNNING = "TOOL_RUNNING"
    SPEAKING = "SPEAKING"
    INTERRUPTING = "INTERRUPTING"
    ERROR = "ERROR"
    CLOSED = "CLOSED"

ALLOWED_TRANSITIONS = {
    SessionState.IDLE: {SessionState.CONNECTING, SessionState.CLOSED},
    SessionState.CONNECTING: {SessionState.LISTENING, SessionState.ERROR, SessionState.CLOSED},
    # LISTENING -> SPEAKING: confirmation/error speech after a turn ended.
    SessionState.LISTENING: {SessionState.USER_SPEAKING, SessionState.PROCESSING, SessionState.SPEAKING, SessionState.INTERRUPTING, SessionState.ERROR, SessionState.CLOSED},
    SessionState.USER_SPEAKING: {SessionState.LISTENING, SessionState.PROCESSING, SessionState.INTERRUPTING, SessionState.ERROR, SessionState.CLOSED},
    # PROCESSING -> LISTENING is the text-only completion path (no audio).
    SessionState.PROCESSING: {SessionState.TOOL_PENDING, SessionState.SPEAKING, SessionState.LISTENING, SessionState.INTERRUPTING, SessionState.ERROR, SessionState.CLOSED},
    SessionState.TOOL_PENDING: {SessionState.TOOL_RUNNING, SessionState.PROCESSING, SessionState.SPEAKING, SessionState.LISTENING, SessionState.INTERRUPTING, SessionState.ERROR, SessionState.CLOSED},
    SessionState.TOOL_RUNNING: {SessionState.PROCESSING, SessionState.SPEAKING, SessionState.INTERRUPTING, SessionState.ERROR, SessionState.CLOSED},
    SessionState.SPEAKING: {SessionState.LISTENING, SessionState.INTERRUPTING, SessionState.ERROR, SessionState.CLOSED},
    SessionState.INTERRUPTING: {SessionState.LISTENING, SessionState.ERROR, SessionState.CLOSED},
    SessionState.ERROR: {SessionState.LISTENING, SessionState.CLOSED},
    SessionState.CLOSED: set(),
}
