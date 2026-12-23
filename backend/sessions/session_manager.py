"""In-process session registry used by the WebSocket gateway."""
from .session_controller import SessionController
from .session_state import SessionState


class SessionManager:
    def __init__(self):
        self._sessions: dict[str, SessionController] = {}

    def claim(
        self,
        session_id: str,
        user_id: str,
        granted_scopes: frozenset[str] = frozenset(),
        tenant_id: str | None = None,
    ) -> SessionController | None:
        """Claim a session id for a live connection.

        Returns None when another live connection already holds the id,
        so a second connection cannot hijack or race an active session.
        Reconnecting after the previous connection closed works because
        teardown removes the claim.
        """
        existing = self._sessions.get(session_id)
        if existing is not None and existing.state != SessionState.CLOSED:
            return None
        session = SessionController(session_id, user_id, granted_scopes, tenant_id)
        self._sessions[session_id] = session
        return session

    def create(self, session_id: str, user_id: str, granted_scopes: frozenset[str] = frozenset(), tenant_id: str | None = None) -> SessionController:
        session = SessionController(session_id, user_id, granted_scopes, tenant_id)
        self._sessions[session_id] = session
        return session

    def get(self, session_id: str) -> SessionController | None:
        return self._sessions.get(session_id)

    def remove(self, session_id: str, session: SessionController | None = None) -> None:
        """Remove a claim; with ``session`` given, only if it still owns it."""
        current = self._sessions.get(session_id)
        if current is None:
            return
        if session is not None and current is not session:
            return
        self._sessions.pop(session_id, None)
        current.close()

    def close_all(self) -> None:
        for session in list(self._sessions.values()):
            session.close()
        self._sessions.clear()


session_manager = SessionManager()
