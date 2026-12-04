"""Retrieval CLI.

    python -m app.retrieval.cli index                       # embed active documents into Qdrant
    python -m app.retrieval.cli search "question" --university nust --level ug
    python -m app.retrieval.cli eval                        # hit@k / MRR on data/eval/retrieval_eval.json
"""
from __future__ import annotations

import argparse
from pathlib import Path

from qdrant_client import QdrantClient
from sqlalchemy import select

from app.core.config import get_settings
from app.db.models import Document, DocumentStatus
from app.db.session import _factory
from app.retrieval.bm25 import BM25Index
from app.retrieval.embedder import build_embedder
from app.retrieval.evaluate import evaluate, format_table
from app.retrieval.indexing import build_bm25_index, index_document
from app.retrieval.reranker import build_reranker
from app.retrieval.retriever import HybridRetriever
from app.retrieval.vector_store import QdrantStore, collection_name


def build_store(embedder) -> QdrantStore:
    s = get_settings()
    name = collection_name(s.qdrant_collection, s.embedding_model, embedder.dim)
    return QdrantStore(QdrantClient(url=s.qdrant_url), name)


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("index")
    sp = sub.add_parser("search")
    sp.add_argument("query")
    sp.add_argument("--university", action="append")
    sp.add_argument("--level")
    sp.add_argument("--top-k", type=int, default=5)
    sp.add_argument("--no-rerank", action="store_true")
    ev = sub.add_parser("eval")
    ev.add_argument("--file", type=Path, default=Path("data/eval/retrieval_eval.json"))
    args = ap.parse_args()

    s = get_settings()
    embedder = build_embedder(s)
    store = build_store(embedder) if embedder else None

    with _factory()() as db:
        if args.cmd == "index":
            if embedder is None:
                raise SystemExit("Nothing to index: EMBEDDING_PROVIDER=none (keyword search needs no index).")
            docs = list(db.scalars(select(Document).where(Document.status == DocumentStatus.ACTIVE.value)))
            for d in docs:
                n = index_document(db, store, embedder, d.id)
                print(f"indexed document {d.id} ({d.title}, {d.version_label}): {n} chunks")
            print(f"collection '{store.collection}': {store.count()} vectors")
            return

        retriever = HybridRetriever(store, embedder, build_bm25_index(db), build_reranker(s), s)
        if args.cmd == "search":
            res = retriever.search(
                db, args.query, universities=args.university, level=args.level,
                top_k=args.top_k, rerank=not args.no_rerank,
            )
            for i, r in enumerate(res, 1):
                pages = r.printed_page_start if r.printed_page_start == r.printed_page_end else f"{r.printed_page_start}-{r.printed_page_end}"
                print(f"{i}. [{r.university.upper()} {r.level.upper()} | {r.version_label}] "
                      f"{('Chapter ' + str(r.chapter_number)) if r.chapter_number else r.annex}, {r.section_label}, p.{pages} "
                      f"scores={ {k: round(v, 3) for k, v in r.scores.items()} }")
                print("   ", r.text[:200].replace("\n", " "), "...")
        elif args.cmd == "eval":
            results = evaluate(retriever, db, args.file)
            print(format_table(results))
            for r in results:
                if r.misses:
                    print(f"\nmisses for '{r.name}' (not in top 10):")
                    for q in r.misses:
                        print("  -", q)


if __name__ == "__main__":
    main()
