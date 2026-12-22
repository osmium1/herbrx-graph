"""Integration tests against live Qdrant Docker service."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest
from qdrant_client import QdrantClient

from herbrx.common.settings import get_settings
from herbrx.ingest.documents import DocumentSection, RawDocument
from herbrx.vector.indexer import DENSE_DIM, QdrantIndexer
from herbrx.vector.models import EncodedVectors
from herbrx.vector.search import HybridSearcher

pytestmark = pytest.mark.integration

TEST_COLLECTION = "herbrx_chunks_test_integ"


class _LexicalSensitiveEncoder:
    """Encoder where dense is constant-ish on topic while sparse captures exact tokens."""

    def encode_batch(self, texts: Sequence[str]) -> list[EncodedVectors]:
        out: list[EncodedVectors] = []
        for text in texts:
            dense = [0.0] * DENSE_DIM
            # Dense vector intentionally gives similar scores across all CYP3A4 docs,
            # slightly favoring the decoy doc ("grapefruit_decoy")
            dense[0] = 1.0
            if "decoy" in text.lower() or text.strip() == "6',7'-dihydroxybergamottin":
                dense[1] = 0.5
            sparse: dict[int, float] = {}
            for idx, tok in enumerate(text.lower().split(), start=1):
                clean = tok.strip(".,;:()")
                if clean:
                    tid = abs(hash(clean)) % 100000 + 1
                    sparse[tid] = sparse.get(tid, 0.0) + (2.0 if "bergamottin" in clean else 1.0)
                _ = idx
            items = sorted(sparse.items())
            out.append(
                EncodedVectors(
                    dense=dense,
                    sparse_indices=[k for k, _ in items],
                    sparse_values=[v for _, v in items],
                )
            )
        return out


@pytest.fixture(scope="module")
def qdrant_client() -> Iterator[QdrantClient]:
    settings = get_settings()
    client = QdrantClient(url=settings.QDRANT_URL, timeout=5.0)
    try:
        client.get_collections()
    except Exception as exc:
        pytest.skip(f"Qdrant not reachable at {settings.QDRANT_URL}: {exc}")
    yield client
    if client.collection_exists(TEST_COLLECTION):
        client.delete_collection(TEST_COLLECTION)


def test_qdrant_idempotent_filter_and_hybrid_vs_dense(
    qdrant_client: QdrantClient,
    tmp_path: Path,
) -> None:
    if qdrant_client.collection_exists(TEST_COLLECTION):
        qdrant_client.delete_collection(TEST_COLLECTION)

    docs = [
        RawDocument(
            doc_id="pmc:DECOY",
            source="pmc_oa",
            year=2024,
            evidence_level_hint="CLINICAL_OR_MECHANISTIC_LITERATURE",
            entity_ids_hint=["botanical:hypericum_perforatum"],
            sections=[
                DocumentSection(
                    section="Abstract",
                    text="Simvastatin CYP3A4 decoy study without furanocoumarin.",
                )
            ],
        ),
        RawDocument(
            doc_id="pmc:EXACT_COMPOUND",
            source="pmc_oa",
            year=2024,
            evidence_level_hint="CLINICAL_OR_MECHANISTIC_LITERATURE",
            entity_ids_hint=["food:citrus_paradisi"],
            sections=[
                DocumentSection(
                    section="Abstract",
                    text="6',7'-dihydroxybergamottin causes mechanism-based CYP3A4 inactivation.",
                )
            ],
        ),
    ]

    enc = _LexicalSensitiveEncoder()
    indexer = QdrantIndexer(client=qdrant_client, encoder=enc, collection_name=TEST_COLLECTION)
    indexer.build_from_documents(docs, parents_path=tmp_path / "parents.jsonl", stats_path=None)
    c1 = qdrant_client.count(TEST_COLLECTION).count
    indexer.build_from_documents(docs, parents_path=tmp_path / "parents.jsonl", stats_path=None)
    c2 = qdrant_client.count(TEST_COLLECTION).count
    assert c1 == c2 == 2

    searcher = HybridSearcher(
        client=qdrant_client,
        encoder=enc,
        collection_name=TEST_COLLECTION,
    )

    # Filter test
    filtered = searcher.search("CYP3A4", entity_ids=["food:citrus_paradisi"], rerank=False)
    assert len(filtered) == 1
    assert filtered[0].doc_id == "pmc:EXACT_COMPOUND"

    # Hybrid beats dense-only on exact compound query
    query = "6',7'-dihydroxybergamottin"
    dense_hits = searcher.search(query, top_k=2, rerank=False, dense_only=True)
    hybrid_hits = searcher.search(query, top_k=2, rerank=False, dense_only=False)
    assert dense_hits[0].doc_id == "pmc:DECOY"
    assert hybrid_hits[0].doc_id == "pmc:EXACT_COMPOUND"
