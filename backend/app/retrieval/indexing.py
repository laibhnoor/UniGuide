"""Build the derived indexes (vectors, BM25) from the chunks stored in PostgreSQL."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ChunkRow, Document
from app.ingestion.schemas import build_context_text
from app.retrieval.bm25 import BM25Doc, BM25Index
from app.retrieval.embedder import EmbedderLike
from app.retrieval.vector_store import QdrantStore


def chunk_context_text(row: ChunkRow, doc: Document) -> str:
    return build_context_text(
        doc.title, row.chapter_number, row.chapter_title, row.annex, row.section_label, row.text
    )


def index_document(db: Session, store: QdrantStore, embedder: EmbedderLike, document_id: int) -> int:
    """(Re)index one document's chunks into Qdrant. Idempotent. Returns chunks indexed."""
    doc = db.get(Document, document_id)
    if doc is None:
        raise LookupError(f"document {document_id} not found")
    rows = list(doc.chunks)
    store.ensure_collection(embedder.dim)
    store.delete_document(document_id)  # drop vectors for chunks that no longer exist
    vectors = embedder.embed_passages([chunk_context_text(r, doc) for r in rows])
    store.upsert([(r.chunk_id, document_id, v) for r, v in zip(rows, vectors)])
    return len(rows)


def build_bm25_index(db: Session) -> BM25Index:
    rows = db.execute(select(ChunkRow, Document).join(Document, ChunkRow.document_id == Document.id)).all()
    return BM25Index([BM25Doc(r.chunk_id, r.document_id, chunk_context_text(r, d)) for r, d in rows])
