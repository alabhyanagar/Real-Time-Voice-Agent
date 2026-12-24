"""ChromaDB adapter with a persistent local fallback for unsupported runtimes."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import threading
from pathlib import Path
from typing import Any

from backend.core.config import settings
from backend.core.lifecycle import runtime_resources

from .citations import build_cited_context
from .embeddings import LexicalEmbeddingProvider, provider_identity, select_embedding_provider
from .query_rewriter import QueryRewriter

logger = logging.getLogger(__name__)


class RetrievalError(ValueError):
    """Raised when retrieval cannot safely be completed."""


def _cosine(left: list[float], right: list[float]) -> float:
    return sum(a * b for a, b in zip(left, right))


class RAGStore:
    def __init__(self, *, path: str | None = None, collection_name: str = "voice_agent_documents", max_document_bytes: int | None = None, client: Any | None = None, embedding_provider: Any | None = None):
        self.path = Path(path or settings.CHROMA_PATH)
        self.provider = select_embedding_provider(embedding_provider)
        self.provider_id = provider_identity(self.provider)
        # Versioned collection: vectors from different providers/models are
        # never mixed. Legacy unversioned chunks are migrated on first use.
        suffix = hashlib.sha256(self.provider_id.encode()).hexdigest()[:8]
        self.base_collection_name = collection_name
        self.collection_name = f"{collection_name}_{suffix}"
        self._reindexed = False
        self.configured_provider_id = self.provider_id
        self.degraded_reason = ""
        self.max_document_bytes = max_document_bytes or settings.RAG_MAX_DOCUMENT_BYTES
        self._lock = threading.RLock()
        self._chroma = client or getattr(runtime_resources, "chroma", None)
        self._fallback_path = self.path / "rag_fallback.json"
        try:
            if self._chroma is None:
                import chromadb
                self.path.mkdir(parents=True, exist_ok=True)
                self._chroma = chromadb.PersistentClient(path=str(self.path))
            self.collection = self._chroma.get_or_create_collection(name=self.collection_name, metadata={"hnsw:space": "cosine", "embedding_provider": self.provider_id})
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


    async def _embed(self, texts: list[str], *, kind: str = "document") -> list[list[float]]:
        return await asyncio.to_thread(self.provider.embed, texts, kind=kind)

    def status(self) -> dict[str, object]:
        return {
            "provider": self.provider.name,
            "model": self.provider.model,
            "semantic": bool(getattr(self.provider, "semantic", False)),
            "degraded": bool(self.degraded_reason),
            "degraded_reason": self.degraded_reason,
            "configured_provider": self.configured_provider_id,
        }

    def _collection_name_for(self, provider_id: str) -> str:
        suffix = hashlib.sha256(provider_id.encode()).hexdigest()[:8]
        return f"{self.base_collection_name}_{suffix}"

    async def _degrade_to_lexical(self, reason: str) -> None:
        """Switch this store to lexical embeddings, migrating stored texts.

        A hosted provider failure (e.g. NVIDIA retiring a model -> HTTP
        410) must never fail an upload or a query. Existing chunk texts
        are re-embedded lexically into the lexical collection so nothing
        already uploaded becomes invisible; a later restart retries the
        configured provider and migrates lexical chunks back.
        """
        if isinstance(self.provider, LexicalEmbeddingProvider):
            self.degraded_reason = self.degraded_reason or reason
            return
        lexical = LexicalEmbeddingProvider()
        lexical_id = provider_identity(lexical)
        logger.warning(
            "Embedding provider %s failed (%s); degrading to lexical fallback",
            self.provider_id, reason[:500],
        )
        try:
            if self.collection is not None and self._chroma is not None:
                data = self.collection.get(include=["documents", "metadatas"])
                ids = data.get("ids") or []
                docs = data.get("documents") or []
                metas = data.get("metadatas") or []
                target = self._chroma.get_or_create_collection(
                    name=self._collection_name_for(lexical_id),
                    metadata={"hnsw:space": "cosine", "embedding_provider": lexical_id},
                )
                if ids:
                    target.upsert(
                        ids=[str(i) for i in ids],
                        documents=[str(d) for d in docs],
                        metadatas=[{**(m or {}), "embedding_provider": lexical_id} for m in metas],
                        embeddings=lexical.embed([str(d) for d in docs]),
                    )
                self.collection = target
                self.collection_name = self._collection_name_for(lexical_id)
            else:
                with self._lock:
                    records = self._fallback_records()
                    for record, vector in zip(records, lexical.embed([str(r.get("text", "")) for r in records])):
                        record["embedding"] = vector
                        record.setdefault("metadata", {})["embedding_provider"] = lexical_id
                    if records:
                        self._write_fallback(records)
        except Exception:
            logger.exception("Lexical degradation migration failed; continuing lexically")
        self.provider = lexical
        self.provider_id = lexical_id
        self.degraded_reason = reason[:500]
        self._reindexed = True

    async def _embed_or_degrade(self, texts: list[str], *, kind: str = "document") -> list[list[float]]:
        try:
            return await self._embed(texts, kind=kind)
        except Exception as exc:
            if isinstance(self.provider, LexicalEmbeddingProvider):
                raise
            await self._degrade_to_lexical(str(exc) or exc.__class__.__name__)
            return await self._embed(texts, kind=kind)

    async def _ensure_reindexed(self) -> None:
        """Re-embed chunks stored under a different/legacy provider once."""
        if self._reindexed:
            return
        self._reindexed = True
        try:
            if self.collection is not None:
                if self._chroma is not None:
                    # Migrate legacy unversioned chunks and any chunks
                    # uploaded while degraded to lexical fallback.
                    lexical_id = provider_identity(LexicalEmbeddingProvider())
                    sources = [self.base_collection_name]
                    if self.provider_id != lexical_id:
                        sources.append(self._collection_name_for(lexical_id))
                    existing_ids = set(self.collection.get(include=[]).get("ids") or []) if self.collection.count() else set()
                    records = []
                    for source_name in sources:
                        if source_name == self.collection_name:
                            continue
                        try:
                            legacy = self._chroma.get_collection(name=source_name)
                        except Exception:
                            continue
                        if not legacy.count():
                            continue
                        data = legacy.get(include=["documents", "metadatas"])
                        records.extend(
                            {"id": i, "text": t, "metadata": {**(m or {}), "embedding_provider": self.provider_id}}
                            for i, t, m in zip(data.get("ids") or [], data.get("documents") or [], data.get("metadatas") or [])
                            if i not in existing_ids
                        )
                    if records:
                        vectors = await self._embed_or_degrade([str(r["text"]) for r in records])
                        for r in records:
                            r["metadata"]["embedding_provider"] = self.provider_id
                        self.collection.upsert(
                            ids=[str(r["id"]) for r in records],
                            documents=[str(r["text"]) for r in records],
                            metadatas=[r["metadata"] for r in records],
                            embeddings=vectors,
                        )
                        logger.info("Reindexed %d legacy RAG chunks with %s", len(records), self.provider_id)
                return
            with self._lock:
                records = self._fallback_records()
            stale = [r for r in records if r.get("metadata", {}).get("embedding_provider") != self.provider_id]
            if stale:
                vectors = await self._embed_or_degrade([str(r.get("text", "")) for r in stale])
                for record, vector in zip(stale, vectors):
                    record["embedding"] = vector
                    record.setdefault("metadata", {})["embedding_provider"] = self.provider_id
                with self._lock:
                    self._write_fallback(records)
                logger.info("Reindexed %d fallback RAG chunks with %s", len(stale), self.provider_id)
        except Exception:
            # Provider unreachable at startup/first use: keep old chunks;
            # query falls back to lexical scoring over stored text.
            logger.exception("RAG reindex with %s failed; lexical fallback will be used", self.provider_id)
            self._reindexed = False

    async def upsert(self, records: list[dict[str, object]]) -> None:
        if not records:
            return
        await self._ensure_reindexed()
        vectors = await self._embed_or_degrade([str(record["text"]) for record in records])
        for record in records:
            record.setdefault("metadata", {})["embedding_provider"] = self.provider_id
        if self.collection is not None:
            self.collection.upsert(
                ids=[str(record["id"]) for record in records],
                documents=[str(record["text"]) for record in records],
                metadatas=[record["metadata"] for record in records],
                embeddings=vectors,
            )
            return
        with self._lock:
            existing = [record for record in self._fallback_records() if record.get("id") not in {item["id"] for item in records}]
            self._write_fallback(existing + [{**record, "embedding": vector} for record, vector in zip(records, vectors)])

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
        await self._ensure_reindexed()
        where = {"$and": [{"tenant_id": tenant_id}, {"$or": [{"user_id": user_id}, {"access_policy": "tenant"}]}]}
        try:
            query_vector = (await self._embed_or_degrade([query], kind="query"))[0]
        except Exception:
            logger.exception("Embedding query failed (%s); lexical fallback", self.provider_id)
            return self._lexical_query(user_id=user_id, tenant_id=tenant_id, query=query, top_k=top_k, where=where)
        if self.collection is not None:
            result = self.collection.query(query_embeddings=[query_vector], n_results=top_k, where=where)
            documents = (result.get("documents") or [[]])[0]
            metadatas = (result.get("metadatas") or [[]])[0]
            distances = (result.get("distances") or [[]])[0]
            return [{"text": text, "metadata": metadata or {}, "score": 1.0 - float(distance)} for text, metadata, distance in zip(documents, metadatas, distances)]
        with self._lock:
            records = self._scoped_fallback(user_id, tenant_id)
        ranked = sorted(
            ({**record, "score": _cosine(query_vector, record["embedding"]) if record.get("embedding") and len(record["embedding"]) == len(query_vector) else 0.0} for record in records),
            key=lambda item: float(item["score"]), reverse=True,
        )
        return [{"text": record.get("text", ""), "metadata": record.get("metadata", {}), "score": record.get("score", 0.0)} for record in ranked[:top_k]]

    def _scoped_fallback(self, user_id: str, tenant_id: str) -> list[dict[str, object]]:
        return [
            record for record in self._fallback_records()
            if record.get("metadata", {}).get("tenant_id") == tenant_id
            and (record.get("metadata", {}).get("user_id") == user_id or record.get("metadata", {}).get("access_policy") == "tenant")
        ]

    def _lexical_query(self, *, user_id: str, tenant_id: str, query: str, top_k: int, where: dict) -> list[dict[str, object]]:
        lexical = LexicalEmbeddingProvider()
        query_vector = lexical.embed([query], kind="query")[0]
        if self.collection is not None:
            data = self.collection.get(where=where, include=["documents", "metadatas"])
            records = [{"text": t, "metadata": m or {}} for t, m in zip(data.get("documents") or [], data.get("metadatas") or [])]
        else:
            with self._lock:
                records = self._scoped_fallback(user_id, tenant_id)
        ranked = sorted(
            ({**record, "score": _cosine(query_vector, lexical.embed([str(record.get("text", ""))])[0])} for record in records),
            key=lambda item: float(item["score"]), reverse=True,
        )
        return [{"text": r.get("text", ""), "metadata": r.get("metadata", {}), "score": r.get("score", 0.0)} for r in ranked[:top_k]]


class RAGRetriever:
    def __init__(self, store: RAGStore | None = None, rewriter: QueryRewriter | None = None):
        self.store = store or RAGStore()
        self.rewriter = rewriter or QueryRewriter()

    async def retrieve(self, query: str, *, user_id: str, tenant_id: str, conversation: list[dict[str, str]] | None = None, top_k: int | None = None) -> dict[str, object]:
        if top_k is None:
            top_k = int(getattr(settings, "RAG_TOP_K", 3) or 3)
        rewritten = await self.rewriter.rewrite(query, conversation)
        results = await self.store.query(user_id=user_id, tenant_id=tenant_id, query=rewritten, top_k=top_k)
        # Relevance threshold is provider-specific (semantic cosine scores
        # sit far higher than lexical ones); RAG_MIN_SCORE overrides.
        configured = getattr(settings, "RAG_MIN_SCORE", None)
        min_score = float(configured) if configured is not None else float(getattr(getattr(self.store, "provider", None), "default_min_score", 0.2))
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
