"""Pluggable embedding providers for semantic document retrieval.

Selection (RAG_EMBEDDING_PROVIDER=auto, the default):
  1. Gemini hosted embeddings, if GEMINI_API_KEY is configured (free tier).
  2. Local Ollama embeddings, if Ollama is reachable and the embed model
     is pulled (default nomic-embed-text, ~274MB, CPU-friendly, offline).
     This is the recommended path when NVIDIA's hosted model has no free
     endpoint: no key, no cost, fits 4GB VRAM (runs on CPU).
  3. llama.cpp / LiteLLM OpenAI-compatible embeddings, only if
     LLAMACPP_BASE_URL or LLAMACPP_EMBED_MODEL is set and the endpoint
     answers (never shadows Ollama).
  4. NVIDIA NIM hosted embeddings, if NVIDIA_NIM_API_KEY is configured
     (note: nemotron-3.5-embed-1b had no free endpoint / DEGRADED hosted
     function as of 2026-12-24; failure degrades to lexical).
  5. Local sentence-transformers, only if the optional package is installed.
  6. Improved lexical fallback (stemmed word + character n-gram hashing):
     works offline with no key, better than the old raw-token hash, but it
     is NOT semantic — paraphrases with no shared words will not match.

Runtime failure of the primary (e.g. Gemini quota/retired model) walks
this chain in order -- Gemini -> local llama.cpp Qwen3-Embedding ->
lexical -- instead of dropping straight to lexical; the store migrates
stored chunks to the effective provider.

Every provider has a stable identity (name:model) used to version the
stored index; changing provider triggers a reindex of existing chunks.
"""

from __future__ import annotations

import hashlib
import math
import re
import time

from backend.core.config import settings

class EmbeddingProviderError(RuntimeError):
    """Hosted embedding call failed; message is safe to log (no key)."""


def _raise_for_status(provider: str, response) -> None:
    if response.status_code < 400:
        return
    body = (getattr(response, "text", "") or "")[:500]
    raise EmbeddingProviderError(
        f"{provider} embeddings HTTP {response.status_code}: {body}"
    )


_STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "is",
    "are", "was", "were", "what", "when", "where", "who", "how", "my",
    "me", "i", "do", "does", "did", "it", "that", "this", "with", "from",
}


def _normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [v / norm for v in vector]


def _stem(token: str) -> str:
    for suffix in ("ing", "edly", "edly", "ed", "es", "s"):
        if len(token) > len(suffix) + 3 and token.endswith(suffix):
            return token[: -len(suffix)]
    return token


class LexicalEmbeddingProvider:
    name = "lexical"
    model = "stem-ngram-hash-512"
    semantic = False
    default_min_score = 0.18

    def embed(self, texts: list[str], *, kind: str = "document") -> list[list[float]]:
        return [self._one(text) for text in texts]

    def _one(self, text: str) -> list[float]:
        dims = 512
        values = [0.0] * dims
        tokens = [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in _STOPWORDS]
        features: list[tuple[str, float]] = []
        for token in tokens:
            features.append((_stem(token), 1.0))
            padded = f"#{token}#"
            for i in range(len(padded) - 2):
                features.append((padded[i : i + 3], 0.35))
        for feature, weight in features:
            index = int.from_bytes(hashlib.sha256(feature.encode()).digest()[:4], "big") % dims
            values[index] += weight
        return _normalize(values)


class GeminiEmbeddingProvider:
    name = "gemini"
    semantic = True
    default_min_score = 0.5

    def __init__(self, api_key: str, model: str = ""):
        self.api_key = api_key
        # text-embedding-004 was retired 2026-01-14; gemini-embedding-001
        # is the stable text model and still accepts taskType (the newer
        # gemini-embedding-2 needs task prefixes instead, so it is not
        # the default here). Stale configured names map to the default.
        if model in {"text-embedding-004", "embedding-001", "models/text-embedding-004"}:
            model = ""
        self.model = model.removeprefix("models/") if model else "gemini-embedding-001"

    def embed(self, texts: list[str], *, kind: str = "document") -> list[list[float]]:
        import httpx

        task = "RETRIEVAL_QUERY" if kind == "query" else "RETRIEVAL_DOCUMENT"
        response = httpx.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:batchEmbedContents",
            headers={"x-goog-api-key": self.api_key},
            json={"requests": [
                {"model": f"models/{self.model}", "content": {"parts": [{"text": t}]}, "taskType": task}
                for t in texts
            ]},
            timeout=30.0,
        )
        _raise_for_status("gemini", response)
        return [_normalize(list(item["values"])) for item in response.json()["embeddings"]]


class NvidiaEmbeddingProvider:
    name = "nvidia_nim"
    semantic = True
    default_min_score = 0.32

    def __init__(self, api_key: str, model: str = ""):
        self.api_key = api_key
        # nv-embedqa-e5-v5 and nemotron-3-embed-1b were both retired by
        # NVIDIA (HTTP 410 Gone, live 2026-12-24; the latter reached end
        # of life 2026-11-23). nemotron-3.5-embed-1b is the current
        # hosted model (verified against NVIDIA's API reference).
        # A stale RAG_EMBEDDING_MODEL naming a retired model is mapped
        # to the current default instead of failing every upload.
        if model in {
            "nvidia/nv-embedqa-e5-v5",
            "nv-embedqa-e5-v5",
            "nvidia/nemotron-3-embed-1b",
            "nemotron-3-embed-1b",
        }:
            model = ""
        self.model = model or "nvidia/nemotron-3.5-embed-1b"

    def embed(self, texts: list[str], *, kind: str = "document") -> list[list[float]]:
        import httpx

        response = httpx.post(
            "https://integrate.api.nvidia.com/v1/embeddings",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json={
                "model": self.model,
                "input": texts,
                "input_type": "query" if kind == "query" else "passage",
                "encoding_format": "float",
            },
            timeout=30.0,
        )
        _raise_for_status("nvidia_nim", response)
        data = sorted(response.json()["data"], key=lambda item: item["index"])
        return [_normalize(list(item["embedding"])) for item in data]


_OLLAMA_PROBE_CACHE: dict = {}


def _ollama_base_url() -> str:
    configured = str(getattr(settings, "OLLAMA_BASE_URL", "") or "").rstrip("/")
    if configured:
        return configured[:-3] if configured.endswith("/v1") else configured
    llm_base = str(getattr(settings, "LLM_BASE_URL", "") or "").rstrip("/")
    if llm_base and "11434" in llm_base:
        return llm_base[:-3] if llm_base.endswith("/v1") else llm_base
    return "http://localhost:11434"


def _ollama_model() -> str:
    return str(getattr(settings, "OLLAMA_EMBED_MODEL", "") or "") or "nomic-embed-text"


def _ollama_available(model: str) -> bool:
    """True only if Ollama answers and the embed model is pulled.

    Cached for 60s; a refused localhost connection fails fast, so auto
    selection never stalls startup when Ollama is not installed.
    """
    base = _ollama_base_url()
    key = (base, model)
    now = time.monotonic()
    cached = _OLLAMA_PROBE_CACHE.get(key)
    if cached and now - cached[0] < 60:
        return cached[1]
    available = False
    try:
        import httpx

        response = httpx.get(f"{base}/api/tags", timeout=1.0)
        if response.status_code < 400:
            names = [str(m.get("name", "")) for m in response.json().get("models", [])]
            available = any(n == model or n.startswith(f"{model}:") for n in names)
    except Exception:
        available = False
    _OLLAMA_PROBE_CACHE[key] = (now, available)
    return available


class OllamaEmbeddingProvider:
    """Local embeddings via Ollama (default nomic-embed-text).

    Setup: install Ollama, then `ollama pull nomic-embed-text`.
    """

    name = "ollama"
    semantic = True
    default_min_score = 0.45

    def __init__(self, model: str = "", base_url: str = ""):
        self.model = model or _ollama_model()
        self.base_url = (base_url or _ollama_base_url()).rstrip("/")

    def embed(self, texts: list[str], *, kind: str = "document") -> list[list[float]]:
        import httpx

        # nomic-embed-text is trained with task prefixes.
        prefix = "search_query: " if kind == "query" else "search_document: "
        prefixed = [prefix + text for text in texts]
        try:
            response = httpx.post(
                f"{self.base_url}/api/embed",
                json={"model": self.model, "input": prefixed},
                timeout=60.0,
            )
        except Exception as exc:
            raise EmbeddingProviderError(
                f"ollama embeddings unreachable at {self.base_url} "
                f"(is Ollama running? `ollama pull {self.model}`): {exc}"
            ) from exc
        _raise_for_status("ollama", response)
        embeddings = response.json().get("embeddings") or []
        if len(embeddings) != len(texts):
            raise EmbeddingProviderError(
                f"ollama embeddings returned {len(embeddings)} vectors for {len(texts)} texts"
            )
        return [_normalize(list(vector)) for vector in embeddings]


_LLAMACPP_PROBE_CACHE: dict = {}


def _llamacpp_configured() -> bool:
    return bool(
        str(getattr(settings, "LLAMACPP_BASE_URL", "") or "")
        or str(getattr(settings, "LLAMACPP_EMBED_MODEL", "") or "")
    )


def _llamacpp_base_url() -> str:
    configured = str(getattr(settings, "LLAMACPP_BASE_URL", "") or "").rstrip("/")
    base = configured or "http://127.0.0.1:8080/v1"
    return base if base.endswith("/v1") else f"{base}/v1"


def _llamacpp_model() -> str:
    return (
        str(getattr(settings, "LLAMACPP_EMBED_MODEL", "") or "")
        or str(getattr(settings, "RAG_EMBEDDING_MODEL", "") or "")
        or "local-model"
    )


def _llamacpp_available() -> bool:
    """Probe only when explicitly configured; cached 60s, 1s timeout."""
    if not _llamacpp_configured():
        return False
    base = _llamacpp_base_url()
    now = time.monotonic()
    cached = _LLAMACPP_PROBE_CACHE.get(base)
    if cached and now - cached[0] < 60:
        return cached[1]
    available = False
    try:
        import httpx

        headers = {}
        key = str(getattr(settings, "LLAMACPP_API_KEY", "") or "")
        if key:
            headers["Authorization"] = f"Bearer {key}"
        response = httpx.get(f"{base}/models", headers=headers, timeout=1.0)
        available = response.status_code < 400
    except Exception:
        available = False
    _LLAMACPP_PROBE_CACHE[base] = (now, available)
    return available


class OpenAICompatibleEmbeddingProvider:
    """Embeddings via llama.cpp server or a LiteLLM proxy.

    llama.cpp:  llama-server -m model.gguf --embeddings --pooling last \
                    --host 127.0.0.1 --port 8080
    LiteLLM: point LLAMACPP_BASE_URL at the proxy (e.g.
    http://127.0.0.1:4000/v1) and LLAMACPP_EMBED_MODEL at an embedding
    model alias from the LiteLLM config (a chat alias will not embed).
    """

    name = "llamacpp"
    semantic = True
    default_min_score = 0.35

    def __init__(self, model: str = "", base_url: str = "", api_key: str = ""):
        self.model = model or _llamacpp_model()
        base = (base_url or _llamacpp_base_url()).rstrip("/")
        self.base_url = base if base.endswith("/v1") else f"{base}/v1"
        self.api_key = api_key or str(getattr(settings, "LLAMACPP_API_KEY", "") or "")

    def embed(self, texts: list[str], *, kind: str = "document") -> list[list[float]]:
        import httpx

        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        try:
            response = httpx.post(
                f"{self.base_url}/embeddings",
                headers=headers,
                json={"model": self.model, "input": texts, "encoding_format": "float"},
                timeout=60.0,
            )
        except Exception as exc:
            raise EmbeddingProviderError(
                f"llamacpp embeddings unreachable at {self.base_url} "
                f"(start llama-server with --embeddings, or check the "
                f"LiteLLM proxy): {exc}"
            ) from exc
        _raise_for_status("llamacpp", response)
        data = sorted(response.json().get("data") or [], key=lambda item: item.get("index", 0))
        if len(data) != len(texts):
            raise EmbeddingProviderError(
                f"llamacpp embeddings returned {len(data)} vectors for {len(texts)} texts"
            )
        return [_normalize(list(item["embedding"])) for item in data]



class LocalSentenceTransformerProvider:
    name = "sentence_transformers"
    semantic = True
    default_min_score = 0.35

    def __init__(self, model: str = ""):
        self.model = model or "all-MiniLM-L6-v2"
        self._encoder = None

    def embed(self, texts: list[str], *, kind: str = "document") -> list[list[float]]:
        if self._encoder is None:
            from sentence_transformers import SentenceTransformer

            self._encoder = SentenceTransformer(self.model)
        vectors = self._encoder.encode(texts, normalize_embeddings=True)
        return [[float(v) for v in vector] for vector in vectors]


def _sentence_transformers_available() -> bool:
    import importlib.util

    return importlib.util.find_spec("sentence_transformers") is not None


def embedding_provider_chain(provider=None):
    """Ordered providers to try: primary first, lexical always last.

    Gemini (when a key is set) is primary; a configured llama.cpp local
    model (LLAMACPP_BASE_URL/LLAMACPP_EMBED_MODEL set) is in the chain
    even if its probe has not succeeded yet, so a Gemini runtime failure
    falls back to the local model instead of straight to lexical.
    """
    if provider is not None:
        chain = [provider]
        if not isinstance(provider, LexicalEmbeddingProvider):
            chain.append(LexicalEmbeddingProvider())
        return chain
    choice = str(getattr(settings, "RAG_EMBEDDING_PROVIDER", "auto") or "auto").lower()
    model = str(getattr(settings, "RAG_EMBEDDING_MODEL", "") or "")
    gemini_key = str(getattr(settings, "GEMINI_API_KEY", "") or "")
    nvidia_key = str(getattr(settings, "NVIDIA_NIM_API_KEY", "") or "")

    def auto_chain():
        chain = []
        if gemini_key:
            chain.append(GeminiEmbeddingProvider(gemini_key, model))
        if _ollama_available(_ollama_model()):
            chain.append(OllamaEmbeddingProvider(_ollama_model()))
        if _llamacpp_configured():
            chain.append(OpenAICompatibleEmbeddingProvider())
        if nvidia_key:
            chain.append(NvidiaEmbeddingProvider(nvidia_key, model))
        if _sentence_transformers_available():
            chain.append(LocalSentenceTransformerProvider(model))
        return chain

    if choice == "lexical":
        return [LexicalEmbeddingProvider()]
    explicit = None
    if choice == "gemini" and gemini_key:
        explicit = GeminiEmbeddingProvider(gemini_key, model)
    elif choice in {"nvidia", "nvidia_nim"} and nvidia_key:
        explicit = NvidiaEmbeddingProvider(nvidia_key, model)
    elif choice in {"llamacpp", "openai_compatible", "openai-compatible", "litellm"}:
        explicit = OpenAICompatibleEmbeddingProvider()
    elif choice == "ollama":
        explicit = OllamaEmbeddingProvider(model if model and "/" not in model else _ollama_model())
    elif choice == "local" and _sentence_transformers_available():
        explicit = LocalSentenceTransformerProvider(model)
    chain = auto_chain()
    if explicit is not None:
        # Explicit primary, then the other configured providers as
        # runtime fallbacks (e.g. forced Gemini -> local llama.cpp).
        chain = [explicit] + [p for p in chain if provider_identity(p) != provider_identity(explicit)]
    chain.append(LexicalEmbeddingProvider())
    # Dedupe by identity, preserving order.
    seen, unique = set(), []
    for item in chain:
        identity = provider_identity(item)
        if identity not in seen:
            seen.add(identity)
            unique.append(item)
    return unique


def select_embedding_provider(provider=None):
    """Return the primary configured provider; never raises for missing keys/deps."""
    return embedding_provider_chain(provider)[0]


def provider_identity(provider) -> str:
    return f"{provider.name}:{provider.model}"
