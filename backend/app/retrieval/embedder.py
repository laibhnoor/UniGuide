"""Gemini Embedding API client (no local models, no PyTorch).

The API key is read from backend environment variables only and is never logged.
Model and output dimension are configurable (EMBEDDING_MODEL, EMBEDDING_DIM).
"""
from __future__ import annotations

import logging
import math
import time
from typing import Callable, Protocol

from google import genai
from google.genai import errors, types

logger = logging.getLogger(__name__)

_RETRYABLE = {429, 500, 502, 503, 504}
MAX_BATCH = 100  # the embedding endpoint accepts up to 100 texts per request


class EmbedderLike(Protocol):
    dim: int

    def embed_passages(self, texts: list[str]) -> list[list[float]]: ...
    def embed_query(self, query: str) -> list[float]: ...


def _normalize(v: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


class GeminiEmbedder:
    def __init__(
        self,
        api_key: str,
        model: str,
        dim: int,
        *,
        batch_size: int = MAX_BATCH,
        max_retries: int = 6,
        client: genai.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        if client is None:
            if not api_key:
                raise RuntimeError("GEMINI_API_KEY is not set. Add it to the backend .env file.")
            client = genai.Client(api_key=api_key)
        self._client = client
        self.model = model
        self.dim = dim
        self.batch_size = min(batch_size, MAX_BATCH)
        self.max_retries = max_retries
        self._sleep = sleep
        self._query_cache: dict[str, list[float]] = {}

    def _embed(self, texts: list[str], task_type: str) -> list[list[float]]:
        cfg = types.EmbedContentConfig(task_type=task_type, output_dimensionality=self.dim)
        for attempt in range(self.max_retries + 1):
            try:
                resp = self._client.models.embed_content(model=self.model, contents=texts, config=cfg)
                break
            except errors.APIError as exc:
                if exc.code not in _RETRYABLE or attempt == self.max_retries:
                    raise
                delay = min(2**attempt, 60)
                logger.warning("Embedding API returned %s; retrying in %ss", exc.code, delay)
                self._sleep(delay)
        vectors = [list(e.values) for e in resp.embeddings]
        if len(vectors) != len(texts):
            raise RuntimeError(f"Embedding API returned {len(vectors)} vectors for {len(texts)} texts")
        if any(len(v) != self.dim for v in vectors):
            raise RuntimeError(f"Embedding API returned dimension {len(vectors[0])}, expected {self.dim}")
        # Truncated (Matryoshka) embeddings are not unit length; normalise so cosine is well-behaved.
        return [_normalize(v) for v in vectors]

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), self.batch_size):
            out.extend(self._embed(texts[i : i + self.batch_size], "RETRIEVAL_DOCUMENT"))
        return out

    def embed_query(self, query: str) -> list[float]:
        if query not in self._query_cache:  # evaluation reuses each question across configurations
            self._query_cache[query] = self._embed([query], "RETRIEVAL_QUERY")[0]
        return self._query_cache[query]


# BGE v1.5 retrieval instruction: used on the QUERY side only, never on passages.
BGE_QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "


class HuggingFaceEmbedder:
    """Hugging Face embedding model (default BAAI/bge-small-en-v1.5) run locally via ONNX Runtime
    (fastembed), so no PyTorch is needed. Weights download from the HF hub on first use (~67 MB)."""

    def __init__(
        self,
        model: str = "BAAI/bge-small-en-v1.5",
        *,
        query_instruction: str = BGE_QUERY_INSTRUCTION,
        batch_size: int = 32,
        model_factory: Callable[[str], object] | None = None,
    ):
        self.model_name = model
        self.query_instruction = query_instruction
        self.batch_size = batch_size
        self._factory = model_factory
        self._model = None
        self._dim: int | None = None
        self._query_cache: dict[str, list[float]] = {}

    @property
    def model(self):
        if self._model is None:
            if self._factory is not None:
                self._model = self._factory(self.model_name)
            else:
                from fastembed import TextEmbedding

                self._model = TextEmbedding(model_name=self.model_name)
        return self._model

    @property
    def dim(self) -> int:
        if self._dim is None:
            self._dim = len(self.embed_query("dimension probe"))
        return self._dim

    def _embed(self, texts: list[str]) -> list[list[float]]:
        return [_normalize([float(x) for x in v]) for v in self.model.embed(texts, batch_size=self.batch_size)]

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        return self._embed(texts)

    def embed_query(self, query: str) -> list[float]:
        if query not in self._query_cache:
            self._query_cache[query] = self._embed([self.query_instruction + query])[0]
        return self._query_cache[query]


def build_embedder(settings) -> EmbedderLike | None:
    """None means dense retrieval is disabled and search is keyword-only."""
    provider = settings.embedding_provider.lower()
    if provider == "none":
        return None
    if provider in ("huggingface", "hf"):
        return HuggingFaceEmbedder(settings.embedding_model)
    if provider == "gemini":
        return GeminiEmbedder(settings.gemini_api_key, settings.embedding_model, settings.embedding_dim)
    if provider == "deepseek":
        raise ValueError(
            "DeepSeek has no embeddings API (its /embeddings endpoint returns 404). "
            "Use EMBEDDING_PROVIDER=huggingface, gemini, or none (keyword search only)."
        )
    raise ValueError(f"Unknown EMBEDDING_PROVIDER '{settings.embedding_provider}' (use 'huggingface', 'gemini' or 'none')")
