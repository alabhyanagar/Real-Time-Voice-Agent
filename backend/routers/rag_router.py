"""Authenticated document ingestion and retrieval endpoints."""

from __future__ import annotations

import base64
import binascii

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from backend.core.security import authenticate_http
from backend.memory.rag import DocumentIngestor, IngestionError, get_default_retriever

router = APIRouter(prefix="/rag", tags=["rag"])


class DocumentUpload(BaseModel):
    filename: str = Field(min_length=1, max_length=240)
    text: str = Field(default="", max_length=20_000_000)
    # Binary documents (PDF) travel base64-encoded; text stays plain.
    content_base64: str | None = Field(default=None, max_length=30_000_000)
    content_type: str | None = None
    source_id: str | None = Field(default=None, max_length=128)
    access_policy: str = "private"


class RetrievalQuery(BaseModel):
    query: str = Field(min_length=1, max_length=2_000)
    top_k: int = Field(default=5, ge=1, le=20)


def _claims(request: Request) -> dict:
    claims = authenticate_http(request)
    if not claims or not claims.get("sub"):
        raise HTTPException(status_code=401, detail="Authentication required")
    return claims


def _tenant(claims: dict) -> str:
    return str(claims.get("tenant_id", claims.get("tid", claims["sub"])))


@router.post("/documents")
async def upload_document(request: Request, document: DocumentUpload):
    claims = _claims(request)
    retriever = get_default_retriever()
    if document.content_base64:
        try:
            raw = base64.b64decode(document.content_base64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Uploaded file data is not valid base64") from exc
    elif document.text:
        raw = document.text.encode("utf-8")
    else:
        raise HTTPException(status_code=400, detail="Document is empty")
    try:
        result = await DocumentIngestor(store=retriever.store).ingest(
            raw,
            filename=document.filename,
            content_type=document.content_type,
            source_id=document.source_id,
            user_id=str(claims["sub"]),
            tenant_id=_tenant(claims),
            access_policy=document.access_policy,
        )
        return result
    except IngestionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/documents")
async def list_documents(request: Request):
    claims = _claims(request)
    documents = await get_default_retriever().store.list_sources(
        user_id=str(claims["sub"]), tenant_id=_tenant(claims),
    )
    return {"documents": documents, "count": len(documents)}


@router.post("/query")
async def query_documents(request: Request, query: RetrievalQuery):
    claims = _claims(request)
    try:
        return await get_default_retriever().retrieve(
            query.query,
            user_id=str(claims["sub"]),
            tenant_id=_tenant(claims),
            top_k=query.top_k,
        )
    except (ValueError, IngestionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/documents/{source_id}")
async def delete_document(request: Request, source_id: str):
    claims = _claims(request)
    if not source_id or len(source_id) > 128:
        raise HTTPException(status_code=400, detail="Invalid source ID")
    removed = await get_default_retriever().store.delete_source(
        user_id=str(claims["sub"]), tenant_id=_tenant(claims), source_id=source_id,
    )
    if not removed:
        raise HTTPException(status_code=404, detail="Document not found")
    return {"deleted": True, "source_id": source_id, "chunks_removed": removed}
