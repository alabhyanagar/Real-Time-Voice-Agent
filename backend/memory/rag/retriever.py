"""ChromaDB adapter with a persistent local fallback for unsupported runtimes."""

from __future__ import annotations

import json
import math
import threading
from pathlib import Path
from typing import Any

from backend.core.config import settings
from backend.core.lifecycle import runtime_resources

from .citations import build_cited_context
from .query_rewriter import QueryRewriter


class RetrievalError(ValueError):
    """Raised when retrieval cannot safely be completed."""


def _embedding(text: str, dimensions: int = 64) -> list[float]:
    values = [0.0] * dimensions
    for token in text.lower().split():
        index = int.from_bytes(__import__("hashlib").sha256(token.encode()).digest()[:4], "big") % dimensions
        values[index] += 1.0
    norm = math.sqrt(sum(value * value for value in values)) or 1.0
    return [value / norm for value in values]


def _cosine(left: list[float], right: list[float]) -> float:
    return sum(a * b for a, b in zip(left, right))


class RAGStore:
    def __init__(self, *, path: str | None = None, collection_name: str = "voice_agent_documents", max_document_bytes: int | None = None, client: Any | None = None):
        self.path = Path(path or settings.CHROMA_PATH)
        self.collection_name = collection_name
        self.max_document_bytes = max_document_bytes or settings.RAG_MAX_DOCUMENT_BYTES
        self._lock = threading.RLock()
        self._chroma = client or getattr(runtime_resources, "chroma", None)
        self._fallback_path = self.path / "rag_fallback.json"
        try:
            if self._chroma is None:
                import chromadb
                self.path.mkdir(parents=True, exist_ok=True)
                self._chroma = chromadb.PersistentClient(path=str(self.path))
            self.collection = self._chroma.get_or_create_collection(name=collection_name, metadata={"hnsw:space": "cosine"})
        except Exception:
            self.collection = None
            self.path.mkdir(parents=True, exist_ok=True)

    def _fallback_records(self) -> list[dict[str, object]]:
        if not self._fallback_path.exists():
            return []
        try:
            value = json.loads(self._fallback_path.read_text(encoding="utf-8"))
            return value if isinstance(value, list) else []
        except (OSError, ValueError):
            return []

    def _write_fallback(self, records: list[dict[str, object]]) -> None:
        temporary = self._fallback_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(records, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        temporary.replace(self._fallback_path)

    async def upsert(self, records: list[dict[str, object]]) -> None:
        if not records:
            return
        if self.collection is not None:
            self.collection.upsert(
                ids=[str(record["id"]) for record in records],
                documents=[str(record["text"]) for record in records],
                metadatas=[record["metadata"] for record in records],
                embeddings=[_embedding(str(record["text"])) for record in records],
            )
            return
        with self._lock:
            existing = [record for record in self._fallback_records() if record.get("id") not in {item["id"] for item in records}]
            self._write_fallback(existing + [{**record, "embedding": _embedding(str(record["text"]))} for record in records])

    async def delete_source(self, *, user_id: str, tenant_id: str, source_id: str) -> int:
        """Delete a source; return how many chunks were removed."""
        where = {"$and": [{"user_id": user_id}, {"tenant_id": tenant_id}, {"source_id": source_id}]}
        if self.collection is not None:
            existing = self.collection.get(where=where)
            count = len(existing.get("ids") or [])
            if count:
                self.collection.delete(where=where)
            return count
        with self._lock:
            records = self._fallback_records()
            keep = [record for record in records if not (record.get("metadata", {}).get("user_id") == user_id and record.get("metadata", {}).get("tenant_id") == tenant_id and record.get("metadata", {}).get("source_id") == source_id)]
            removed = len(records) - len(keep)
            if removed:
                self._write_fallback(keep)
            return removed

    async def list_sources(self, *, user_id: str, tenant_id: str) -> list[dict[str, object]]:
        """List the caller's uploaded documents (one row per source)."""
        where = {"$and": [{"user_id": user_id}, {"tenant_id": tenant_id}]}
        if self.collection is not None:
            existing = self.collection.get(where=where, include=["metadatas"])
            metadatas = existing.get("metadatas") or []
        else:
            with self._lock:
                metadatas = [
                    record.get("metadata", {})
                    for record in self._fallback_records()
                    if record.get("metadata", {}).get("user_id") == user_id
                    and record.get("metadata", {}).get("tenant_id") == tenant_id
                ]
        sources: dict[str, dict[str, object]] = {}
        for metadata in metadatas:
            source_id = str(metadata.get("source_id") or "")
            if not source_id:
                continue
            row = sources.setdefault(source_id, {
                "source_id": source_id,
                "filename": str(metadata.get("filename") or source_id),
                "document_type": str(metadata.get("document_type") or ""),
                "uploaded_at": str(metadata.get("uploaded_at") or ""),
                "chunks": 0,
            })
            row["chunks"] = int(row["chunks"]) + 1
        return sorted(sources.values(), key=lambda r: (str(r["uploaded_at"]), str(r["filename"])))

    async def query(self, *, user_id: str, tenant_id: str, query: str, top_k: int = 5) -> list[dict[str, object]]:
        if not query.strip() or top_k <= 0:
            return []
        top_k = min(top_k, 20)
        if self.collection is not None:
            result = self.collection.query(
                query_embeddings=[_embedding(query)],
                n_results=top_k,
                where={"$and": [{"tenant_id": tenant_id}, {"$or": [{"user_id": user_id}, {"access_policy": "tenant"}]}]},
            )
            documents = (result.get("documents") or [[]])[0]
            metadatas = (result.get("metadatas") or [[]])[0]
            distances = (result.get("distances") or [[]])[0]
            return [{"text": text, "metadata": metadata or {}, "score": 1.0 - float(distance)} for text, metadata, distance in zip(documents, metadatas, distances)]
        with self._lock:
            records = [
                record for record in self._fallback_records()
                if record.get("metadata", {}).get("tenant_id") == tenant_id
                and (
                    record.get("metadata", {}).get("user_id") == user_id
                    or record.get("metadata", {}).get("access_policy") == "tenant"
                )
            ]
        query_vector = _embedding(query)
        ranked = sorted((({**record, "score": _cosine(query_vector, record.get("embedding", _embedding(str(record.get("text", "")))))} for record in records)), key=lambda item: float(item["score"]), reverse=True)
        return [{"text": record.get("text", ""), "metadata": record.get("metadata", {}), "score": record.get("score", 0.0)} for record in ranked[:top_k]]


class RAGRetriever:
    def __init__(self, store: RAGStore | None = None, rewriter: QueryRewriter | None = None):
        self.store = store or RAGStore()
        self.rewriter = rewriter or QueryRewriter()

    async def retrieve(self, query: str, *, user_id: str, tenant_id: str, conversation: list[dict[str, str]] | None = None, top_k: int | None = None) -> dict[str, object]:
        if top_k is None:
            top_k = int(getattr(settings, "RAG_TOP_K", 3) or 3)
        rewritten = await self.rewriter.rewrite(query, conversation)
        results = await self.store.query(user_id=user_id, tenant_id=tenant_id, query=rewritten, top_k=top_k)
        # Relevance threshold: hashed-embedding scores for unrelated
        # documents sit near 0.08 while relevant hits score ~0.3-0.6.
        # Below-threshold chunks must not be cited or fed to the model.
        min_score = float(getattr(settings, "RAG_MIN_SCORE", 0.2))
        results = [r for r in results if float(r.get("score", 0.0)) >= min_score]
        # Deterministic order + dedupe identical chunks so repeated asks
        # see the same evidence (consistency) and context stays small.
        results.sort(key=lambda r: float(r.get("score", 0.0)), reverse=True)
        seen_text: set[str] = set()
        deduped = []
        for result in results:
            key = " ".join(str(result.get("text", "")).lower().split())[:300]
            if key and key not in seen_text:
                seen_text.add(key)
                deduped.append(result)
        results = deduped[: max(1, int(getattr(settings, "RAG_TOP_K", 3) or 3))]
        context, citations = build_cited_context(results)
        return {"query": query, "rewritten_query": rewritten, "results": results, "context": context, "citations": citations}


_default_retriever: RAGRetriever | None = None


def get_default_retriever() -> RAGRetriever:
    global _default_retriever
    if _default_retriever is None:
        _default_retriever = RAGRetriever()
    return _default_retriever
