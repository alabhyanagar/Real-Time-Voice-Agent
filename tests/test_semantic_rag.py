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


class Gone410Provider:
    name = "nvidia_nim"
    model = "nvidia/nv-embedqa-e5-v5"
    semantic = True
    default_min_score = 0.32

    def embed(self, texts, *, kind="document"):
        from backend.memory.rag.embeddings import EmbeddingProviderError

        raise EmbeddingProviderError(
            "nvidia_nim embeddings HTTP 410: model has reached end of life"
        )


def test_provider_410_upload_succeeds_lexical_and_status_degraded(tmp_path):
    async def run():
        store = RAGStore(path=str(tmp_path / "chroma"), embedding_provider=Gone410Provider())
        result = await DocumentIngestor(store=store).ingest(
            b"The project codename is Zephyr-9 and launch is 14 March 2027.",
            filename="plan.md", user_id="u", tenant_id="t",
        )
        assert result["chunks"] >= 1
        assert "embedding_warning" in result
        status = store.status()
        assert status["degraded"] is True
        assert status["provider"] == "lexical"
        assert status["semantic"] is False
        assert "410" in status["degraded_reason"]
        # Retrieval still works via lexical fallback.
        retriever = RAGRetriever(store=store)
        found = await retriever.retrieve("What is the project codename?", user_id="u", tenant_id="t")
        assert found["results"] and "Zephyr-9" in found["results"][0]["text"]

    asyncio.run(run())


def test_nvidia_default_model_current_and_retired_mapped():
    from backend.memory.rag.embeddings import NvidiaEmbeddingProvider

    assert NvidiaEmbeddingProvider("k").model == "nvidia/nemotron-3.5-embed-1b"
    assert NvidiaEmbeddingProvider("k", "nvidia/nv-embedqa-e5-v5").model == "nvidia/nemotron-3.5-embed-1b"
    assert NvidiaEmbeddingProvider("k", "nvidia/nemotron-3-embed-1b").model == "nvidia/nemotron-3.5-embed-1b"
    assert NvidiaEmbeddingProvider("k", "nemotron-3-embed-1b").model == "nvidia/nemotron-3.5-embed-1b"
    assert NvidiaEmbeddingProvider("k", "custom/model").model == "custom/model"


def test_nvidia_http_error_body_truncated_without_key(monkeypatch):
    import httpx

    from backend.memory.rag.embeddings import EmbeddingProviderError, NvidiaEmbeddingProvider

    def fake_post(url, **kwargs):
        return httpx.Response(410, text="gone " * 500, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    try:
        NvidiaEmbeddingProvider("secret-key-value").embed(["hello"])
        raise AssertionError("expected EmbeddingProviderError")
    except EmbeddingProviderError as exc:
        assert "410" in str(exc)
        assert "secret-key-value" not in str(exc)
        assert len(str(exc)) < 600


def test_ollama_provider_prefixes_and_parses(monkeypatch):
    import httpx

    from backend.memory.rag.embeddings import OllamaEmbeddingProvider

    captured = {}

    def fake_post(url, json=None, timeout=None):
        captured["url"] = url
        captured["json"] = json
        return httpx.Response(200, json={"embeddings": [[3.0, 4.0], [0.0, 2.0]]},
                              request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    provider = OllamaEmbeddingProvider()
    vectors = provider.embed(["hello", "world"], kind="query")
    assert captured["url"].endswith("/api/embed")
    assert captured["json"]["model"] == "nomic-embed-text"
    assert captured["json"]["input"] == ["search_query: hello", "search_query: world"]
    assert vectors[0] == [0.6, 0.8]
    assert provider.semantic is True


def test_auto_prefers_ollama_over_nvidia_when_pulled(monkeypatch):
    from backend.core.config import settings
    from backend.memory.rag import embeddings

    monkeypatch.setattr(settings, "RAG_EMBEDDING_PROVIDER", "auto")
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")
    monkeypatch.setattr(settings, "NVIDIA_NIM_API_KEY", "nim-key")
    monkeypatch.setattr(embeddings, "_ollama_available", lambda model: True)
    provider = select_embedding_provider()
    assert provider.name == "ollama"
    assert provider.model == "nomic-embed-text"
    # Explicit ollama choice works even before the probe succeeds;
    # failure at embed time degrades to lexical in the store.
    monkeypatch.setattr(settings, "RAG_EMBEDDING_PROVIDER", "ollama")
    assert select_embedding_provider().name == "ollama"


def test_llamacpp_provider_posts_openai_embeddings(monkeypatch):
    import httpx

    from backend.memory.rag.embeddings import OpenAICompatibleEmbeddingProvider

    captured = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        captured.update(url=url, headers=headers, json=json)
        return httpx.Response(
            200,
            json={"data": [
                {"index": 1, "embedding": [0.0, 2.0]},
                {"index": 0, "embedding": [3.0, 4.0]},
            ]},
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(httpx, "post", fake_post)
    provider = OpenAICompatibleEmbeddingProvider(
        model="qwen3.5-4b", base_url="http://127.0.0.1:8080", api_key="local-key"
    )
    vectors = provider.embed(["hello", "world"], kind="query")
    assert captured["url"] == "http://127.0.0.1:8080/v1/embeddings"
    assert captured["headers"] == {"Authorization": "Bearer local-key"}
    assert captured["json"]["model"] == "qwen3.5-4b"
    assert captured["json"]["input"] == ["hello", "world"]
    assert vectors == [[0.6, 0.8], [0.0, 1.0]]
    assert provider.semantic is True


def test_llamacpp_selection_explicit_alias_and_auto_gating(monkeypatch):
    from backend.core.config import settings
    from backend.memory.rag import embeddings

    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")
    monkeypatch.setattr(settings, "NVIDIA_NIM_API_KEY", "")
    monkeypatch.setattr(settings, "LLAMACPP_BASE_URL", "")
    monkeypatch.setattr(settings, "LLAMACPP_EMBED_MODEL", "")
    monkeypatch.setattr(embeddings, "_ollama_available", lambda model: False)
    # Unconfigured: auto must not probe/select llama.cpp.
    monkeypatch.setattr(settings, "RAG_EMBEDDING_PROVIDER", "auto")
    assert select_embedding_provider().name != "llamacpp"
    # Configured + reachable: auto selects it (after Ollama).
    monkeypatch.setattr(settings, "LLAMACPP_EMBED_MODEL", "qwen3.5-4b")
    monkeypatch.setattr(embeddings, "_llamacpp_available", lambda: True)
    provider = select_embedding_provider()
    assert provider.name == "llamacpp"
    assert provider.model == "qwen3.5-4b"
    assert provider.base_url == "http://127.0.0.1:8080/v1"
    # Ollama still wins when both are available.
    monkeypatch.setattr(embeddings, "_ollama_available", lambda model: True)
    assert select_embedding_provider().name == "ollama"
    # Explicit aliases work even before a probe succeeds.
    for alias in ("llamacpp", "openai_compatible", "litellm"):
        monkeypatch.setattr(settings, "RAG_EMBEDDING_PROVIDER", alias)
        assert select_embedding_provider().name == "llamacpp"


def test_gemini_failure_falls_back_to_llamacpp_not_lexical(tmp_path, monkeypatch):
    import httpx

    from backend.core.config import settings
    from backend.memory.rag import embeddings

    monkeypatch.setattr(settings, "RAG_EMBEDDING_PROVIDER", "auto")
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "gemini-test-key")
    monkeypatch.setattr(settings, "NVIDIA_NIM_API_KEY", "")
    monkeypatch.setattr(settings, "RAG_EMBEDDING_MODEL", "")
    monkeypatch.setattr(settings, "LLAMACPP_BASE_URL", "http://127.0.0.1:8080/v1")
    monkeypatch.setattr(settings, "LLAMACPP_EMBED_MODEL", "Qwen3-Embedding-0.6B")
    monkeypatch.setattr(embeddings, "_ollama_available", lambda model: False)

    def fake_post(url, headers=None, json=None, timeout=None):
        if "generativelanguage.googleapis.com" in url:
            assert "gemini-embedding-001" in url
            return httpx.Response(429, text="quota exceeded",
                                  request=httpx.Request("POST", url))
        assert url == "http://127.0.0.1:8080/v1/embeddings"
        assert json["model"] == "Qwen3-Embedding-0.6B"
        # Concept vectors: launch-ish texts -> [1,0], else [0,1].
        data = []
        for i, text in enumerate(json["input"]):
            vector = [1.0, 0.0] if any(w in text.lower() for w in ("launch", "ship", "rollout")) else [0.0, 1.0]
            data.append({"index": i, "embedding": vector})
        return httpx.Response(200, json={"data": data},
                              request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)

    async def run():
        store = RAGStore(path=str(tmp_path / "chroma"))
        assert store.status()["primary_provider"] == "gemini:gemini-embedding-001"
        result = await DocumentIngestor(store=store).ingest(
            b"The rollout launch is scheduled for 14 March 2027.",
            filename="plan.md", user_id="u", tenant_id="t",
        )
        assert result["chunks"] >= 1
        status = store.status()
        assert status["provider"] == "llamacpp"
        assert status["semantic"] is True
        assert status["effective_provider"] == "llamacpp:Qwen3-Embedding-0.6B"
        assert status["primary_provider"] == "gemini:gemini-embedding-001"
        assert "429" in status["fallback_reason"]
        assert "fallback llamacpp" in result["embedding_warning"]
        found = await RAGRetriever(store=store).retrieve(
            "When does it ship?", user_id="u", tenant_id="t"
        )
        assert found["results"] and "14 March 2027" in found["results"][0]["text"]

    asyncio.run(run())


def test_gemini_default_model_current_and_retired_mapped():
    from backend.memory.rag.embeddings import GeminiEmbeddingProvider

    assert GeminiEmbeddingProvider("k").model == "gemini-embedding-001"
    assert GeminiEmbeddingProvider("k", "text-embedding-004").model == "gemini-embedding-001"
    assert GeminiEmbeddingProvider("k", "models/gemini-embedding-001").model == "gemini-embedding-001"
