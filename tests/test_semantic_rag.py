import asyncio
import json

from backend.memory.rag import DocumentIngestor, RAGRetriever, RAGStore
from backend.memory.rag.embeddings import LexicalEmbeddingProvider, select_embedding_provider


class FakeSemanticProvider:
    """Concept-vector stand-in for a hosted embedding model."""

    name = "fake_semantic"
    model = "concept-v1"
    semantic = True
    default_min_score = 0.5
    CONCEPTS = {
        0: {"launch", "release", "ship", "debut", "go-live", "rollout", "date", "when", "schedule"},
        1: {"budget", "cost", "spend", "money", "price"},
        2: {"dog", "puppy", "pet", "biscuit"},
    }

    def embed(self, texts, *, kind="document"):
        vectors = []
        for text in texts:
            words = set(text.lower().replace("?", " ").split())
            vector = [0.0] * 8
            for index, concept in self.CONCEPTS.items():
                if words & concept:
                    vector[index] = 1.0
            if not any(vector):
                vector[7] = 1.0
            norm = sum(v * v for v in vector) ** 0.5
            vectors.append([v / norm for v in vector])
        return vectors


def test_paraphrase_query_with_no_shared_words_retrieves(tmp_path):
    async def run():
        store = RAGStore(path=str(tmp_path / "chroma"), embedding_provider=FakeSemanticProvider())
        ingestor = DocumentIngestor(store=store)
        await ingestor.ingest(
            b"The rollout is scheduled for 14 March 2027.",
            filename="plan.md", user_id="u", tenant_id="t",
        )
        await ingestor.ingest(
            b"The office puppy is called Biscuit.",
            filename="office.md", user_id="u", tenant_id="t",
        )
        retriever = RAGRetriever(store=store)
        # "when does it ship" shares no content words with the rollout chunk.
        result = await retriever.retrieve("When does it ship?", user_id="u", tenant_id="t")
        assert result["results"], result
        assert "14 March 2027" in result["results"][0]["text"]
        assert result["citations"][0]["filename"] == "plan.md"
        assert "source: plan.md" in result["context"][0]["text"]
        # Unrelated concept stays below the semantic threshold.
        unrelated = await retriever.retrieve("What is the budget?", user_id="u", tenant_id="t")
        assert unrelated["results"] == []

    asyncio.run(run())


def test_legacy_fallback_records_reindexed_on_provider_change(tmp_path):
    async def run():
        path = tmp_path / "chroma"
        path.mkdir()
        legacy = [{
            "id": "s1:0",
            "text": "The rollout is scheduled for 14 March 2027.",
            "metadata": {"user_id": "u", "tenant_id": "t", "source_id": "s1", "filename": "plan.md"},
            "embedding": [1.0] + [0.0] * 63,
        }]
        (path / "rag_fallback.json").write_text(json.dumps(legacy), encoding="utf-8")
        store = RAGStore(path=str(path), embedding_provider=FakeSemanticProvider())
        store.collection = None  # force JSON fallback path
        results = await store.query(user_id="u", tenant_id="t", query="When does it ship?")
        assert results and results[0]["score"] > 0.5
        saved = json.loads((path / "rag_fallback.json").read_text(encoding="utf-8"))
        assert saved[0]["metadata"]["embedding_provider"] == "fake_semantic:concept-v1"

    asyncio.run(run())


def test_provider_selection_falls_back_without_keys(monkeypatch):
    from backend.core.config import settings

    monkeypatch.setattr(settings, "RAG_EMBEDDING_PROVIDER", "auto")
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")
    monkeypatch.setattr(settings, "NVIDIA_NIM_API_KEY", "")
    provider = select_embedding_provider()
    # sentence-transformers may or may not be installed; either is honest.
    assert provider.name in {"lexical", "sentence_transformers"}
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test-key")
    assert select_embedding_provider().name == "gemini"


def test_lexical_fallback_stems_and_ignores_stopwords():
    provider = LexicalEmbeddingProvider()
    a, b = provider.embed(["deploying the release", "deployment release"])
    score = sum(x * y for x, y in zip(a, b))
    assert score > 0.5
    assert provider.semantic is False
