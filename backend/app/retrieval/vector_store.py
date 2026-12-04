"""Qdrant wrapper. Payload holds only ids/filters; the text and citation metadata stay in
PostgreSQL (single source of truth), so a stale vector can never show stale text."""
from __future__ import annotations

import uuid

from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    FilterSelector,
    MatchAny,
    MatchValue,
    PointStruct,
    VectorParams,
)

_NS = uuid.UUID("6f1b6a54-2f55-4a39-9a64-0c3f6a8f5d11")


def point_id(chunk_id: str) -> str:
    """Deterministic UUID so re-indexing a chunk overwrites instead of duplicating."""
    return str(uuid.uuid5(_NS, chunk_id))


def collection_name(base: str, model: str, dim: int) -> str:
    """Vectors from different models/dimensions must never share a collection: two models can
    have the same dimension yet incompatible vector spaces, which a size check would not catch."""
    slug = "".join(ch if ch.isalnum() else "_" for ch in model.lower()).strip("_")
    return f"{base}__{slug}__{dim}"


class QdrantStore:
    def __init__(self, client: QdrantClient, collection: str):
        self.client = client
        self.collection = collection

    def ensure_collection(self, dim: int) -> None:
        if not self.client.collection_exists(self.collection):
            self.client.create_collection(
                self.collection, vectors_config=VectorParams(size=dim, distance=Distance.COSINE)
            )
            return
        existing = self.client.get_collection(self.collection).config.params.vectors.size
        if existing != dim:
            raise RuntimeError(
                f"Collection '{self.collection}' has dimension {existing} but the embedding model "
                f"produces {dim}. Recreate the collection after changing the embedding model."
            )

    def upsert(self, items: list[tuple[str, int, list[float]]]) -> None:
        """items: (chunk_id, document_id, vector)"""
        for i in range(0, len(items), 128):
            self.client.upsert(
                self.collection,
                points=[
                    PointStruct(id=point_id(cid), vector=vec, payload={"chunk_id": cid, "document_id": did})
                    for cid, did, vec in items[i : i + 128]
                ],
            )

    def delete_document(self, document_id: int) -> None:
        self.client.delete(
            self.collection,
            points_selector=FilterSelector(
                filter=Filter(must=[FieldCondition(key="document_id", match=MatchValue(value=document_id))])
            ),
        )

    def count(self) -> int:
        return self.client.count(self.collection, exact=True).count

    def search(self, vector: list[float], document_ids: list[int], limit: int) -> list[tuple[str, float]]:
        if not document_ids:
            return []
        res = self.client.query_points(
            self.collection,
            query=vector,
            query_filter=Filter(must=[FieldCondition(key="document_id", match=MatchAny(any=document_ids))]),
            limit=limit,
            with_payload=True,
        )
        return [(p.payload["chunk_id"], float(p.score)) for p in res.points]
