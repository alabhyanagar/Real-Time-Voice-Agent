"""Knowledge-base (RAG) document management tools.

The knowledge base is NOT read-only: documents uploaded in the UI can be
listed and deleted here, by filename or source_id.
"""

from __future__ import annotations

import json

from langchain_core.tools import tool

from backend.memory.rag import get_default_retriever
from backend.tools.context import current_tool_context
from backend.tools.workspace_tools import fuzzy_filename_match, normalize_spoken_filename


def _identity() -> tuple[str, str]:
    context = current_tool_context.get()
    user_id = context.user_id if context else "anonymous:local"
    tenant_id = (getattr(context, "tenant_id", "") or user_id) if context else user_id
    return user_id, tenant_id


@tool
async def knowledge_base_list() -> str:
    """List documents uploaded to the knowledge base (filename, chunks, source_id)."""
    user_id, tenant_id = _identity()
    documents = await get_default_retriever().store.list_sources(user_id=user_id, tenant_id=tenant_id)
    return json.dumps({"documents": documents, "count": len(documents)}, separators=(",", ":"))


@tool
async def knowledge_base_delete(filename_or_source_id: str) -> str:
    """Delete a document uploaded through the Knowledge Base panel, by filename or source_id. Confirmation-gated; not read-only. Not for workspace/codebase files on disk—use workspace_delete_file for those."""
    user_id, tenant_id = _identity()
    store = get_default_retriever().store
    documents = await store.list_sources(user_id=user_id, tenant_id=tenant_id)
    target = filename_or_source_id.strip().lower()
    normalized = normalize_spoken_filename(filename_or_source_id).lower()
    matches = [
        doc for doc in documents
        if str(doc["source_id"]).lower() == target or str(doc["filename"]).lower() in {target, normalized}
    ]
    if not matches:
        fuzzy = fuzzy_filename_match(
            filename_or_source_id, [str(doc["filename"]) for doc in documents]
        )
        if fuzzy:
            matches = [doc for doc in documents if str(doc["filename"]) == fuzzy]
    if not matches:
        names = ", ".join(str(doc["filename"]) for doc in documents) or "none uploaded"
        return f"Error: no knowledge-base document matches '{filename_or_source_id}'. Uploaded documents: {names}."
    removed_total = 0
    deleted = []
    for doc in matches:
        removed = await store.delete_source(user_id=user_id, tenant_id=tenant_id, source_id=str(doc["source_id"]))
        removed_total += removed
        deleted.append(str(doc["filename"]))
    return json.dumps(
        {"deleted": deleted, "chunks_removed": removed_total,
         "message": f"Removed {', '.join(deleted)} from the knowledge base ({removed_total} chunks)."},
        separators=(",", ":"),
    )
