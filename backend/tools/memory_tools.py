"""Long-term memory tools: remember / list / forget durable user facts.

Distinct from conversation history, knowledge-base documents, workspace
files, and Google Drive. Forget is confirmation-gated in the registry.
"""
from __future__ import annotations

import json

from langchain_core.tools import tool

from backend.memory.long_term import get_long_term_memory
from backend.tools.context import current_tool_context


def _identity() -> tuple[str, str]:
    context = current_tool_context.get()
    user_id = context.user_id if context else "anonymous:local"
    tenant_id = (getattr(context, "tenant_id", "") or user_id) if context else user_id
    return user_id, tenant_id


@tool
async def memory_remember(fact: str) -> str:
    """Store a durable fact/preference the user explicitly stated about themselves ('remember that...'). Never store passwords/secrets or invented facts."""
    user_id, tenant_id = _identity()
    return json.dumps(get_long_term_memory().remember(user_id, tenant_id, fact), separators=(",", ":"))


@tool
async def memory_list() -> str:
    """List long-term memories saved about the user ('what do you remember about me')."""
    user_id, tenant_id = _identity()
    memories = get_long_term_memory().list_memories(user_id, tenant_id)
    return json.dumps(
        {"memories": [m["text"] for m in memories], "count": len(memories),
         "message": ("You have no long-term memories saved yet." if not memories else
                     "Long-term memories: " + "; ".join(m["text"] for m in memories))},
        separators=(",", ":"))


@tool
async def memory_forget(query: str) -> str:
    """Forget/delete a long-term memory matching query ('forget that', 'forget my favourite colour'). Confirmation-gated. Not for files/documents/history."""
    user_id, tenant_id = _identity()
    return json.dumps(get_long_term_memory().forget(user_id, tenant_id, query), separators=(",", ":"))
