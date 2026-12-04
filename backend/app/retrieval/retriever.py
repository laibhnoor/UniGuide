"""Hybrid retrieval: dense (Qdrant) + BM25 -> RRF -> cross-encoder rerank.

Version safety: only chunks from ACTIVE documents are ever searched. The active set is
resolved from PostgreSQL on every query, so activating a new handbook version takes effect
immediately and superseded text is never served as current.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.models import ChunkRow, Document, DocumentStatus, University
from app.retrieval.bm25 import BM25Index
from app.retrieval.embedder import EmbedderLike
from app.retrieval.fusion import rrf
from app.retrieval.indexing import chunk_context_text
from app.retrieval.reranker import RerankError, RerankerLike
from app.retrieval.vector_store import QdrantStore

logger = logging.getLogger(__name__)


@dataclass
class RetrievedChunk:
    chunk_id: str
    document_id: int
    university: str
    level: str
    doc_title: str
    version_label: str
    effective_date: str | None
    chapter_number: int | None
    chapter_title: str | None
    annex: str | None
    section_label: str
    printed_page_start: str | None
    printed_page_end: str | None
    pdf_page_start: int
    pdf_page_end: int
    text: str
    scores: dict[str, float] = field(default_factory=dict)  # dense / bm25 / rrf / rerank
    ranks: dict[str, int] = field(default_factory=dict)  # per-stage rank (1-based)
    ordinal: int = 0  # position of the chunk within its document

    @property
    def final_score(self) -> float:
        return self.scores.get("rerank", self.scores.get("rrf", 0.0))


class HybridRetriever:
    def __init__(
        self,
        store: QdrantStore | None,
        embedder: EmbedderLike | None,
        bm25: BM25Index,
        reranker: RerankerLike | None,
        settings: Settings | None = None,
    ):
        self.store, self.embedder, self.bm25, self.reranker = store, embedder, bm25, reranker
        self.s = settings or get_settings()

    def _active_documents(
        self, db: Session, university: str | None, level: str | None, status: str = DocumentStatus.ACTIVE.value
    ) -> list[Document]:
        q = (
            select(Document)
            .join(University)
            .where(Document.status == status)
            .order_by(Document.id)
        )
        if university:
            q = q.where(University.code == university)
        if level:
            q = q.where(Document.level == level)
        return list(db.scalars(q))

    def search(
        self,
        db: Session,
        query: str,
        *,
        universities: list[str] | None = None,
        level: str | None = None,
        top_k: int | None = None,
        mode: str = "hybrid",  # "dense" | "bm25" | "hybrid"  (modes other than hybrid are for evaluation)
        rerank: bool = True,
        status: str = DocumentStatus.ACTIVE.value,  # SUPERSEDED only for version-conflict checks
    ) -> list[RetrievedChunk]:
        """Retrieve for one or several universities. With several (comparison questions) each
        university is searched separately so one cannot crowd the other out of the results."""
        unis: list[str | None] = list(universities) if universities else [None]
        out: list[RetrievedChunk] = []
        for u in unis:
            out.extend(self._search_scope(db, query, u, level, top_k, mode, rerank, status))
        return out

    def _search_scope(self, db, query, university, level, top_k, mode, rerank, status) -> list[RetrievedChunk]:
        docs = self._active_documents(db, university, level, status)
        if not docs:
            return []
        doc_ids = [d.id for d in docs]
        top_k = top_k or self.s.final_top_k

        dense_enabled = self.embedder is not None and self.store is not None
        if mode == "dense" and not dense_enabled:
            raise RuntimeError("dense retrieval is disabled (EMBEDDING_PROVIDER=none)")
        dense: list[tuple[str, float]] = []
        kw: list[tuple[str, float]] = []
        if dense_enabled and mode in ("dense", "hybrid"):
            dense = self.store.search(self.embedder.embed_query(query), doc_ids, self.s.dense_top_n)
        if mode in ("bm25", "hybrid"):
            kw = self.bm25.search(query, set(doc_ids), self.s.bm25_top_n)

        dense_rank = {cid: i for i, (cid, _) in enumerate(dense, 1)}
        bm25_rank = {cid: i for i, (cid, _) in enumerate(kw, 1)}
        fused = rrf([[c for c, _ in dense], [c for c, _ in kw]], k=self.s.rrf_k)
        candidates = fused[: self.s.rerank_top_n if rerank and self.reranker else top_k]
        if not candidates:
            return []

        ids = [c for c, _ in candidates]
        rows = {
            r.chunk_id: r
            for r in db.scalars(select(ChunkRow).where(ChunkRow.chunk_id.in_(ids)))
        }
        doc_by_id = {d.id: d for d in docs}
        uni_code = {d.id: d.university.code for d in docs}
        dense_score, bm25_score = dict(dense), dict(kw)

        results: list[RetrievedChunk] = []
        for cid, rrf_score in candidates:
            row = rows.get(cid)
            if row is None or row.document_id not in doc_by_id:
                continue  # index out of sync with the database: never serve it
            d = doc_by_id[row.document_id]
            scores = {"rrf": rrf_score}
            ranks: dict[str, int] = {}
            if cid in dense_score:
                scores["dense"], ranks["dense"] = dense_score[cid], dense_rank[cid]
            if cid in bm25_score:
                scores["bm25"], ranks["bm25"] = bm25_score[cid], bm25_rank[cid]
            results.append(
                RetrievedChunk(
                    chunk_id=cid,
                    document_id=d.id,
                    university=uni_code[d.id],
                    level=d.level,
                    doc_title=d.title,
                    version_label=d.version_label,
                    effective_date=d.effective_date.isoformat() if d.effective_date else None,
                    chapter_number=row.chapter_number,
                    chapter_title=row.chapter_title,
                    annex=row.annex,
                    section_label=row.section_label,
                    printed_page_start=row.printed_page_start,
                    printed_page_end=row.printed_page_end,
                    pdf_page_start=row.pdf_page_start,
                    pdf_page_end=row.pdf_page_end,
                    text=row.text,
                    ordinal=row.ordinal,
                    scores=scores,
                    ranks=ranks,
                )
            )

        if rerank and self.reranker and results:
            try:
                rr = self.reranker.score(
                    query, [chunk_context_text(rows[r.chunk_id], doc_by_id[r.document_id]) for r in results]
                )
            except RerankError as exc:
                # Degrade gracefully to the hybrid RRF order; results simply carry no "rerank" score.
                logger.warning("Reranking failed, keeping RRF order: %s", exc)
            else:
                for r, s in zip(results, rr):
                    r.scores["rerank"] = s
                results.sort(key=lambda r: (-r.scores["rerank"], r.ranks.get("dense", 99)))
        return results[:top_k]

    def expand_neighbors(self, db: Session, results: list[RetrievedChunk], max_extra: int = 3) -> list[RetrievedChunk]:
        """Small-to-big retrieval. A long paragraph is split into several chunks that share a section
        label, so a retrieved chunk can start or end mid-list (e.g. "(1) Head ..." in one chunk and
        "(2) Faculty ..." in the next). Add the adjacent chunk(s) of the SAME paragraph next to each
        retrieved chunk so the model sees the whole list. Neighbours keep the parent's document, are
        placed right beside it, and are only ever same-paragraph continuations of relevant chunks."""
        have = {r.chunk_id for r in results}
        extra_budget = max_extra
        out: list[RetrievedChunk] = []
        for r in results:
            before, after = [], []
            if extra_budget > 0:
                rows = db.scalars(
                    select(ChunkRow).where(
                        ChunkRow.document_id == r.document_id,
                        ChunkRow.ordinal.in_([r.ordinal - 1, r.ordinal + 1]),
                        ChunkRow.section_label == r.section_label,
                    )
                ).all()
                for row in sorted(rows, key=lambda x: x.ordinal):
                    if row.chunk_id in have or extra_budget <= 0:
                        continue
                    have.add(row.chunk_id)
                    extra_budget -= 1
                    n = RetrievedChunk(
                        chunk_id=row.chunk_id, document_id=r.document_id, university=r.university, level=r.level,
                        doc_title=r.doc_title, version_label=r.version_label, effective_date=r.effective_date,
                        chapter_number=row.chapter_number, chapter_title=row.chapter_title, annex=row.annex,
                        section_label=row.section_label, printed_page_start=row.printed_page_start,
                        printed_page_end=row.printed_page_end, pdf_page_start=row.pdf_page_start,
                        pdf_page_end=row.pdf_page_end, text=row.text, ordinal=row.ordinal,
                        scores={"neighbor": 1.0},
                    )
                    (before if row.ordinal < r.ordinal else after).append(n)
            out.extend(before)
            out.append(r)
            out.extend(after)
        return out
