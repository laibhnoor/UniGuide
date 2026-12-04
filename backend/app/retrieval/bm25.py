"""BM25 keyword retrieval over chunk text.

Keyword search complements dense retrieval on exact terms the embedding may blur:
"CGPA 2.00", "Annex A", "Grade W", acronyms like "SGC", "S3C".
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from rank_bm25 import BM25Okapi

_STOP = frozenset(
    "a an and are as at be by for from has have how in is it its of on or that the their this to was were "
    "what when where which who will with s do does can i my me if shall may".split()
)


def tokenize(text: str) -> list[str]:
    """Lowercase, split on non-alphanumerics (keeping "2.00" style numbers whole), light stemming."""
    out = []
    for tok in re.findall(r"[a-z0-9]+(?:\.[0-9]+)?", text.lower()):
        if tok in _STOP:
            continue
        if len(tok) > 4 and tok.endswith("ies"):
            tok = tok[:-3] + "y"
        elif len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
            tok = tok[:-1]
        out.append(tok)
    return out


@dataclass(frozen=True)
class BM25Doc:
    chunk_id: str
    document_id: int
    text: str  # the location-prefixed passage text


class BM25Index:
    def __init__(self, docs: list[BM25Doc]):
        self.docs = docs
        self._bm25 = BM25Okapi([tokenize(d.text) for d in docs]) if docs else None

    def search(self, query: str, document_ids: set[int], limit: int) -> list[tuple[str, float]]:
        """Top chunks (chunk_id, score) restricted to the given documents; zero-score hits dropped."""
        if self._bm25 is None:
            return []
        q = tokenize(query)
        if not q:
            return []
        scores = self._bm25.get_scores(q)
        ranked = sorted(
            ((s, d) for s, d in zip(scores, self.docs) if s > 0 and d.document_id in document_ids),
            key=lambda x: -x[0],
        )
        return [(d.chunk_id, float(s)) for s, d in ranked[:limit]]
