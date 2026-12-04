import json
import math
import pathlib
import re
from types import SimpleNamespace

import pytest
from google.genai import errors
from qdrant_client import QdrantClient

from app.core.config import Settings
from app.retrieval.embedder import MAX_BATCH, GeminiEmbedder
from app.retrieval.reranker import RerankError
from app.retrieval.vector_store import QdrantStore, collection_name


class FakeEmbedClient:
    """Mimics client.models.embed_content; records calls; can fail first N times."""

    def __init__(self, dim=8, fail_first=0, fail_code=429, wrong_count=False):
        self.calls, self.dim, self.fail_first, self.fail_code, self.wrong_count = [], dim, fail_first, fail_code, wrong_count
        self.models = SimpleNamespace(embed_content=self._embed)

    def _embed(self, *, model, contents, config):
        self.calls.append({"model": model, "n": len(contents), "task": config.task_type, "dim": config.output_dimensionality})
        if len(self.calls) <= self.fail_first:
            raise errors.APIError(self.fail_code, {"error": {"message": "x"}})
        n = len(contents) - (1 if self.wrong_count else 0)
        # Deliberately NOT unit length, like truncated Matryoshka embeddings.
        return SimpleNamespace(embeddings=[SimpleNamespace(values=[3.0] + [0.0] * (self.dim - 1)) for _ in range(n)])


def _embedder(client, **kw):
    return GeminiEmbedder("k", "gemini-embedding-001", client.dim, client=client, sleep=lambda s: None, **kw)


def test_passages_are_batched_with_document_task_type_and_normalised():
    c = FakeEmbedClient()
    vecs = _embedder(c).embed_passages([f"t{i}" for i in range(MAX_BATCH * 2 + 5)])
    assert len(vecs) == MAX_BATCH * 2 + 5
    assert [x["n"] for x in c.calls] == [MAX_BATCH, MAX_BATCH, 5]
    assert {x["task"] for x in c.calls} == {"RETRIEVAL_DOCUMENT"}
    assert all(x["dim"] == 8 and x["model"] == "gemini-embedding-001" for x in c.calls)
    assert math.sqrt(sum(v * v for v in vecs[0])) == pytest.approx(1.0)


def test_query_uses_query_task_type_and_is_cached():
    c = FakeEmbedClient()
    e = _embedder(c)
    e.embed_query("what is probation")
    e.embed_query("what is probation")
    assert len(c.calls) == 1 and c.calls[0]["task"] == "RETRIEVAL_QUERY"


def test_retries_on_rate_limit_then_succeeds():
    c = FakeEmbedClient(fail_first=2, fail_code=429)
    assert len(_embedder(c).embed_passages(["a"])) == 1
    assert len(c.calls) == 3


def test_non_retryable_error_is_raised_immediately():
    c = FakeEmbedClient(fail_first=5, fail_code=400)
    with pytest.raises(errors.APIError):
        _embedder(c).embed_passages(["a"])
    assert len(c.calls) == 1


def test_gives_up_after_max_retries():
    c = FakeEmbedClient(fail_first=99, fail_code=503)
    with pytest.raises(errors.APIError):
        _embedder(c, max_retries=2).embed_passages(["a"])
    assert len(c.calls) == 3


def test_wrong_vector_count_or_dimension_is_an_error():
    with pytest.raises(RuntimeError, match="vectors"):
        _embedder(FakeEmbedClient(wrong_count=True)).embed_passages(["a", "b"])
    c = FakeEmbedClient(dim=8)
    e = GeminiEmbedder("k", "m", 16, client=c, sleep=lambda s: None)  # configured 16, API returns 8
    with pytest.raises(RuntimeError, match="dimension"):
        e.embed_passages(["a"])


def test_missing_api_key_gives_clear_error_without_network():
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        GeminiEmbedder("", "gemini-embedding-001", 768)


# ---------------------------------------------------------------- retriever fallback


def test_retriever_falls_back_to_rrf_order_when_reranker_fails(db, tmp_path):
    from tests.test_retrieval import FakeEmbedder, UG_TOPICS, _register
    from app.retrieval.indexing import build_bm25_index, index_document
    from app.retrieval.retriever import HybridRetriever

    class Broken:
        def score(self, q, p):
            raise RerankError("boom")

    store, emb = QdrantStore(QdrantClient(":memory:"), "t"), FakeEmbedder()
    d = _register(db, tmp_path, "nust", "ug", "v1", UG_TOPICS)
    index_document(db, store, emb, d.id)
    r = HybridRetriever(store, emb, build_bm25_index(db), Broken(), Settings(final_top_k=3))
    res = r.search(db, "probation CGPA", universities=["nust"], level="ug")
    assert res and "probation" in res[0].text
    assert all("rerank" not in x.scores for x in res)  # caller can tell reranking did not happen


# ---------------------------------------------------------------- config / hygiene


def test_collection_name_separates_models_and_dimensions():
    a = collection_name("h", "gemini-embedding-001", 768)
    assert a == "h__gemini_embedding_001__768"
    assert a != collection_name("h", "gemini-embedding-001", 1536) != collection_name("h", "other-model", 768)


def test_embedding_model_and_dim_are_env_configurable(monkeypatch):
    monkeypatch.setenv("EMBEDDING_MODEL", "some-future-embedding-model")
    monkeypatch.setenv("EMBEDDING_DIM", "1536")
    monkeypatch.setenv("RERANKER_BACKEND", "deepseek")
    s = Settings()
    assert (s.embedding_model, s.embedding_dim, s.reranker_backend) == ("some-future-embedding-model", 1536, "deepseek")


def test_no_pytorch_or_local_model_imports_in_the_app():
    root = pathlib.Path(__file__).resolve().parents[1]
    banned = re.compile(r"^\s*(import|from)\s+(torch|sentence_transformers|transformers)\b", re.M)
    offenders = [str(p) for p in (root / "app").rglob("*.py") if banned.search(p.read_text(encoding="utf-8"))]
    assert not offenders, offenders
    reqs = (root / "requirements.txt").read_text()
    assert not re.search(r"torch|sentence-transformers", reqs, re.I)


def test_api_key_is_not_in_any_tracked_source_or_example():
    root = pathlib.Path(__file__).resolve().parents[2]
    for name in (".env.example", "docker-compose.yml"):
        text = (root / name).read_text(encoding="utf-8")
        assert not re.search(r"AIza[0-9A-Za-z_-]{20,}", text), name  # Google API key shape
    assert "GEMINI_API_KEY=" in (root / ".env.example").read_text(encoding="utf-8")
    assert ".env" in (root / ".gitignore").read_text(encoding="utf-8").splitlines()
