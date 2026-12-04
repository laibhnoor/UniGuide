"""Retrieval evaluation: hit@k and MRR for dense-only, BM25-only, hybrid (RRF) and
hybrid + cross-encoder rerank, on questions whose gold phrase is copied from the handbook."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from app.retrieval.retriever import HybridRetriever

KS = (1, 3, 5, 10)


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).lower()


@dataclass
class ConfigResult:
    name: str
    hit_at: dict[int, float]
    mrr: float
    misses: list[str]


CONFIGS = [
    ("dense only", {"mode": "dense", "rerank": False}),
    ("BM25 only", {"mode": "bm25", "rerank": False}),
    ("BM25 + rerank (base)", {"mode": "bm25", "rerank": True}),  # previous best, kept as the baseline
    ("hybrid (RRF)", {"mode": "hybrid", "rerank": False}),
    ("hybrid + rerank", {"mode": "hybrid", "rerank": True}),
]


def load_eval(path: Path) -> tuple[str, list[dict]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return data["university"], data["items"]


def evaluate(retriever: HybridRetriever, db: Session, path: Path, configs=CONFIGS) -> list[ConfigResult]:
    university, items = load_eval(path)
    if retriever.embedder is None:  # EMBEDDING_PROVIDER=none: only keyword retrieval exists
        configs = [
            ("BM25 only", {"mode": "bm25", "rerank": False}),
            ("BM25 + rerank", {"mode": "bm25", "rerank": True}),
        ]
    if retriever.reranker is None:  # RERANKER_BACKEND=none: the rerank row would just repeat hybrid
        configs = [c for c in configs if not c[1]["rerank"]]
    results = []
    for name, kwargs in configs:
        hits = {k: 0 for k in KS}
        rr_sum, misses = 0.0, []
        for it in items:
            got = retriever.search(
                db, it["question"], universities=[university], level=it["level"], top_k=max(KS), **kwargs
            )
            gold = _norm(it["gold"])
            rank = next((i for i, r in enumerate(got, 1) if gold in _norm(r.text)), None)
            if rank is None:
                misses.append(it["question"])
                continue
            rr_sum += 1 / rank
            for k in KS:
                hits[k] += rank <= k
        n = len(items)
        results.append(ConfigResult(name, {k: hits[k] / n for k in KS}, rr_sum / n, misses))
    return results


def format_table(results: list[ConfigResult]) -> str:
    head = f"{'config':<22}" + "".join(f"hit@{k:<4}" for k in KS) + "MRR"
    lines = [head, "-" * len(head)]
    for r in results:
        lines.append(f"{r.name:<22}" + "".join(f"{r.hit_at[k]:<8.2f}" for k in KS) + f"{r.mrr:.3f}")
    return "\n".join(lines)
