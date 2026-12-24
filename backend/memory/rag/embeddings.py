"""Pluggable embedding providers for semantic document retrieval.

Selection (RAG_EMBEDDING_PROVIDER=auto, the default):
  1. Gemini hosted embeddings, if GEMINI_API_KEY is configured.
  2. NVIDIA NIM hosted embeddings, if NVIDIA_NIM_API_KEY is configured.
  3. Local sentence-transformers, only if the optional package is installed.
  4. Improved lexical fallback (stemmed word + character n-gram hashing):
     works offline with no key, better than the old raw-token hash, but it
     is NOT semantic — paraphrases with no shared words will not match.

Every provider has a stable identity (name:model) used to version the
stored index; changing provider triggers a reindex of existing chunks.
"""

from __future__ import annotations

import hashlib
import math
import re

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
        self.model = model or "text-embedding-004"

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


def select_embedding_provider(provider=None):
    """Return the configured provider; never raises for missing keys/deps."""
    if provider is not None:
        return provider
    choice = str(getattr(settings, "RAG_EMBEDDING_PROVIDER", "auto") or "auto").lower()
    model = str(getattr(settings, "RAG_EMBEDDING_MODEL", "") or "")
    gemini_key = str(getattr(settings, "GEMINI_API_KEY", "") or "")
    nvidia_key = str(getattr(settings, "NVIDIA_NIM_API_KEY", "") or "")
    if choice == "gemini" and gemini_key:
        return GeminiEmbeddingProvider(gemini_key, model)
    if choice in {"nvidia", "nvidia_nim"} and nvidia_key:
        return NvidiaEmbeddingProvider(nvidia_key, model)
    if choice == "local" and _sentence_transformers_available():
        return LocalSentenceTransformerProvider(model)
    if choice == "lexical":
        return LexicalEmbeddingProvider()
    if choice == "auto":
        if gemini_key:
            return GeminiEmbeddingProvider(gemini_key, model)
        if nvidia_key:
            return NvidiaEmbeddingProvider(nvidia_key, model)
        if _sentence_transformers_available():
            return LocalSentenceTransformerProvider(model)
    # Explicit choice unavailable or auto with nothing configured: honest
    # offline fallback instead of breaking startup.
    return LexicalEmbeddingProvider()


def provider_identity(provider) -> str:
    return f"{provider.name}:{provider.model}"
