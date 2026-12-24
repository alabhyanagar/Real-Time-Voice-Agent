"""Authenticated short-term conversation-memory controls."""

from fastapi import APIRouter, HTTPException, Request
import re

from backend.core.config import settings
from backend.core.security import authenticate_http
from backend.memory import get_default_memory
from backend.memory.long_term import get_long_term_memory

router = APIRouter(prefix="/memory", tags=["conversation-memory"])


def _user_id(request: Request) -> str:
    claims = authenticate_http(request)
    if not claims or not claims.get("sub"):
        raise HTTPException(status_code=401, detail="Authentication required")
    return str(claims["sub"])


def _tenant_id(request: Request, user_id: str) -> str:
    claims = authenticate_http(request) or {}
    return str(claims.get("tenant_id", claims.get("tid", user_id)))


def _is_anonymous(user_id: str) -> bool:
    """Dev-mode shared identity (no JWT configured) is not a real user."""
    return not settings.JWT_SECRET or user_id.startswith("anonymous")


def _session_id(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", value):
        raise HTTPException(status_code=400, detail="Invalid session identifier")
    return value


async def _require_session(user_id: str, session_id: str) -> None:
    if not await get_default_memory().session_exists(user_id, session_id):
        raise HTTPException(status_code=404, detail="Memory session not found")


@router.get("")
async def export_memory(request: Request, session_id: str | None = None):
    """Export retained sessions for the authenticated user.

    In anonymous dev mode every visitor shares one identity, so listing
    all sessions would expose everyone's messages. Anonymous callers
    must name their own session and only ever see that one.
    """
    user_id = _user_id(request)
    if _is_anonymous(user_id):
        if not session_id:
            raise HTTPException(
                status_code=400,
                detail="session_id is required in anonymous mode; listing all sessions is not available",
            )
        session_id = _session_id(session_id)
        await _require_session(user_id, session_id)
        exported = await get_default_memory().export_session(user_id, session_id)
        return {"user_id": user_id, "sessions": [exported],
                "long_term_memories": get_long_term_memory().list_memories(user_id, _tenant_id(request, user_id))}
    exported = await get_default_memory().export_user(user_id)
    exported["long_term_memories"] = get_long_term_memory().list_memories(user_id, _tenant_id(request, user_id))
    return exported


@router.get("/long-term")
async def export_long_term_memory(request: Request):
    """Export durable long-term memories (separate from session history)."""
    user_id = _user_id(request)
    memories = get_long_term_memory().list_memories(user_id, _tenant_id(request, user_id))
    return {"user_id": user_id, "long_term_memories": memories, "count": len(memories),
            "note": "Clearing a conversation session does not delete long-term memories; use DELETE /memory/long-term or say 'forget ...'."}


@router.delete("/long-term")
async def delete_long_term_memory(request: Request):
    user_id = _user_id(request)
    return {"deleted": get_long_term_memory().clear(user_id, _tenant_id(request, user_id))}


@router.get("/{session_id}")
async def export_session_memory(request: Request, session_id: str):
    user_id = _user_id(request)
    session_id = _session_id(session_id)
    await _require_session(user_id, session_id)
    return await get_default_memory().export_session(user_id, session_id)


@router.delete("/{session_id}")
async def delete_session_memory(request: Request, session_id: str):
    user_id = _user_id(request)
    session_id = _session_id(session_id)
    if not await get_default_memory().delete_session(user_id, session_id):
        raise HTTPException(status_code=404, detail="Memory session not found")
    return {"deleted": True, "session_id": session_id}


@router.post("/{session_id}/forget")
async def forget_session_memory(request: Request, session_id: str):
    user_id = _user_id(request)
    session_id = _session_id(session_id)
    if not await get_default_memory().delete_session(user_id, session_id):
        raise HTTPException(status_code=404, detail="Memory session not found")
    return {"forgotten": True, "session_id": session_id}
