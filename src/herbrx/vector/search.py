"""Hybrid Qdrant search (dense + sparse + RRF) with entity filtering and BGE reranking."""

from __future__ import annotations

from collections.abc import Collection
from typing import Any

from pydantic import BaseModel, Field
from qdrant_client import QdrantClient
from qdrant_client.models import (
    Condition,
    FieldCondition,
    Filter,
    Fusion,
    FusionQuery,
    MatchAny,
    Prefetch,
    SparseVector,
)

from herbrx.common.settings import get_settings
from herbrx.vector.indexer import COLLECTION_NAME
from herbrx.vector.models import BgeM3Encoder, BgeReranker, PairReranker, TextEncoder


class SearchHit(BaseModel):
    """A single retrieved literature chunk with provenance and scores."""

    chunk_id: str
    parent_id: str
    doc_id: str
    source: str
    section: str
    text: str
    score: float
    rerank_score: float | None = None
    pmid: str | None = None
    set_id: str | None = None
    year: int | None = None
    entity_ids: list[str] = Field(default_factory=list)
    evidence_level_hint: str = ""


def _build_filter(
    entity_ids: list[str] | None, exclude_pmids: Collection[str | int] | None
) -> Filter | None:
    """Combine an entity_ids match with a must-not on cited PMIDs."""
    must: list[Condition] | None = (
        [FieldCondition(key="entity_ids", match=MatchAny(any=entity_ids))] if entity_ids else None
    )
    must_not: list[Condition] | None = (
        [FieldCondition(key="pmid", match=MatchAny(any=sorted({str(p) for p in exclude_pmids})))]
        if exclude_pmids
        else None
    )
    if must is None and must_not is None:
        return None
    return Filter(must=must, must_not=must_not)


class HybridSearcher:
    """Hybrid dense+sparse Qdrant retriever with optional BGE cross-encoder reranking."""

    def __init__(
        self,
        client: QdrantClient,
        encoder: TextEncoder | None = None,
        reranker: PairReranker | None = None,
        collection_name: str = COLLECTION_NAME,
    ) -> None:
        self.client = client
        settings = get_settings()
        self.encoder = encoder or BgeM3Encoder(settings.EMBEDDING_MODEL)
        self.reranker = reranker or BgeReranker(settings.RERANKER_MODEL)
        self.collection_name = collection_name

    @classmethod
    def from_settings(
        cls,
        encoder: TextEncoder | None = None,
        reranker: PairReranker | None = None,
    ) -> HybridSearcher:
        settings = get_settings()
        client = QdrantClient(url=settings.QDRANT_URL, timeout=30)
        return cls(client=client, encoder=encoder, reranker=reranker)

    def search(
        self,
        query: str,
        *,
        entity_ids: list[str] | None = None,
        top_k: int = 5,
        prefetch_limit: int = 30,
        rerank: bool = True,
        dense_only: bool = False,
        exclude_pmids: Collection[str | int] | None = None,
    ) -> list[SearchHit]:
        """Run hybrid RRF search (or dense-only), filter by entity_ids, and rerank top 30.

        ``exclude_pmids`` removes chunks of those PubMed records (used so that PMIDs cited by
        the gold set are never retrieved during evaluation runs).
        """
        vec = self.encoder.encode_batch([query])[0]
        query_filter = _build_filter(entity_ids, exclude_pmids)
        excluded = {str(p) for p in exclude_pmids or ()}

        if dense_only:
            response = self.client.query_points(
                collection_name=self.collection_name,
                query=vec.dense,
                using="dense",
                query_filter=query_filter,
                limit=prefetch_limit,
                with_payload=True,
            )
        else:
            response = self.client.query_points(
                collection_name=self.collection_name,
                prefetch=[
                    Prefetch(
                        query=vec.dense,
                        using="dense",
                        filter=query_filter,
                        limit=prefetch_limit,
                    ),
                    Prefetch(
                        query=SparseVector(
                            indices=vec.sparse_indices,
                            values=vec.sparse_values,
                        ),
                        using="sparse",
                        filter=query_filter,
                        limit=prefetch_limit,
                    ),
                ],
                query=FusionQuery(fusion=Fusion.RRF),
                limit=prefetch_limit,
                with_payload=True,
            )

        points = [
            pt
            for pt in (response.points or [])
            if str((pt.payload or {}).get("pmid")) not in excluded
        ]
        if not points:
            return []

        hits: list[SearchHit] = []
        for pt in points:
            payload: dict[str, Any] = pt.payload or {}
            hits.append(
                SearchHit(
                    chunk_id=str(payload.get("chunk_id", pt.id)),
                    parent_id=str(payload.get("parent_id", "")),
                    doc_id=str(payload.get("doc_id", "")),
                    source=str(payload.get("source", "")),
                    section=str(payload.get("section", "")),
                    text=str(payload.get("text", "")),
                    score=float(pt.score),
                    pmid=payload.get("pmid"),
                    set_id=payload.get("set_id"),
                    year=payload.get("year"),
                    entity_ids=[str(e) for e in (payload.get("entity_ids") or [])],
                    evidence_level_hint=str(payload.get("evidence_level_hint", "")),
                )
            )

        if rerank and hits:
            try:
                rerank_scores = self.reranker.score_pairs(query, [h.text for h in hits])
                hits = [
                    h.model_copy(update={"rerank_score": sc})
                    for h, sc in zip(hits, rerank_scores, strict=True)
                ]
                hits.sort(key=lambda h: h.rerank_score or 0.0, reverse=True)
            except Exception:
                # Fall back to RRF score if reranker model cannot load
                pass

        return hits[:top_k]
