"""FastAPI application.  Run:  uvicorn app.main:app --reload   (from the backend folder)"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from qdrant_client import QdrantClient

from app.api.ratelimit import RateLimiter
from app.api.routes import router
from app.core.config import Settings, get_settings
from app.db.session import _factory
from app.llm.deepseek import build_llm
from app.rag.service import RagService
from app.retrieval.embedder import build_embedder
from app.retrieval.indexing import build_bm25_index
from app.retrieval.reranker import build_reranker
from app.retrieval.retriever import HybridRetriever
from app.retrieval.vector_store import QdrantStore, collection_name


def build_service(settings: Settings) -> RagService:
    """Wire the real pipeline. BM25 is built from the database at startup; restart (or an admin
    re-index, Phase 7) picks up newly ingested handbooks."""
    embedder = build_embedder(settings)
    store = None
    if embedder is not None:
        store = QdrantStore(
            QdrantClient(url=settings.qdrant_url),
            collection_name(settings.qdrant_collection, settings.embedding_model, embedder.dim),
        )
    with _factory()() as db:
        bm25 = build_bm25_index(db)
    retriever = HybridRetriever(store, embedder, bm25, build_reranker(settings), settings)
    return RagService(retriever, build_llm(settings), settings)


def create_app(service: RagService | None = None, settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(title="UniGuide AI", version="0.5.0", docs_url="/api/docs", openapi_url="/api/openapi.json")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )
    app.state.limiter = RateLimiter(settings.rate_limit_per_minute)
    cache: dict[str, RagService] = {}

    def get_service() -> RagService:  # built lazily so importing the module never touches the network
        if service is not None:
            return service
        if "svc" not in cache:
            cache["svc"] = build_service(settings)
        return cache["svc"]

    app.state.get_service = get_service
    app.include_router(router)
    return app


app = create_app()
