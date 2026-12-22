"""Offline unit tests for chunking, deterministic Qdrant indexing, filtering, and eval."""

from __future__ import annotations

import zlib
from collections.abc import Sequence
from pathlib import Path

from qdrant_client import QdrantClient

from eval.retrieval.run_eval import RetrievalQuery, compute_hit_at_k_and_mrr
from herbrx.ingest.documents import DocumentSection, RawDocument
from herbrx.vector.chunking import MentionTagger, chunk_document
from herbrx.vector.indexer import DENSE_DIM, QdrantIndexer
from herbrx.vector.models import EncodedVectors
from herbrx.vector.search import HybridSearcher


class _MockEncoder:
    """Deterministic lightweight dense + lexical sparse encoder for offline tests."""

    def encode_batch(self, texts: Sequence[str]) -> list[EncodedVectors]:
        out: list[EncodedVectors] = []
        for text in texts:
            dense = [0.0] * DENSE_DIM
            sparse: dict[int, float] = {}
            for tok in text.lower().split():
                clean = tok.strip(".,;:()[]{}\"'")
                if not clean:
                    continue
                h = zlib.crc32(clean.encode("utf-8"))
                dense[h % DENSE_DIM] += 1.0
                tid = h & 0x7FFFFFFF
                sparse[tid] = sparse.get(tid, 0.0) + 1.0
            norm = sum(v * v for v in dense) ** 0.5 or 1.0
            dense = [v / norm for v in dense]
            items = sorted(sparse.items())
            out.append(
                EncodedVectors(
                    dense=dense,
                    sparse_indices=[k for k, _ in items],
                    sparse_values=[v for _, v in items],
                )
            )
        return out


class _MockReranker:
    """Deterministic token-overlap reranker for offline tests."""

    def score_pairs(self, query: str, texts: Sequence[str]) -> list[float]:
        q_toks = set(query.lower().split())
        return [len(q_toks & set(t.lower().split())) / max(1, len(q_toks)) for t in texts]


def test_chunking_preserves_sections_token_limit_and_exact_substring() -> None:
    sec1 = " ".join(f"alpha{i}." if i % 15 == 0 else f"word{i}" for i in range(450))
    sec2 = "Second section mentions turmeric and warfarin interaction."
    doc = RawDocument(
        doc_id="pmc:PMC999",
        source="pmc_oa",
        pmid="999",
        year=2025,
        evidence_level_hint="CLINICAL_OR_MECHANISTIC_LITERATURE",
        sections=[
            DocumentSection(section="Introduction", text=sec1),
            DocumentSection(section="Discussion", text=sec2),
        ],
    )
    tagger = MentionTagger(
        {
            "turmeric": {"botanical:curcuma_longa"},
            "warfarin": {"drug:warfarin"},
        }
    )
    parents, children = chunk_document(doc, tagger=tagger, max_tokens=200)
    assert len(parents) == 2
    parent_by_id = {p.parent_id: p for p in parents}
    assert len(children) >= 3

    for ch in children:
        assert ch.token_count <= 200
        assert ch.parent_id in parent_by_id
        parent = parent_by_id[ch.parent_id]
        assert ch.section == parent.section
        assert ch.text in parent.text

    disc_chunks = [c for c in children if c.section == "Discussion"]
    assert len(disc_chunks) == 1
    assert set(disc_chunks[0].entity_ids) == {"botanical:curcuma_longa", "drug:warfarin"}


def test_qdrant_deterministic_ids_and_entity_filter_in_memory(tmp_path: Path) -> None:
    docs = [
        RawDocument(
            doc_id="pmc:PMC1",
            source="pmc_oa",
            year=2024,
            evidence_level_hint="CLINICAL_OR_MECHANISTIC_LITERATURE",
            entity_ids_hint=["botanical:hypericum_perforatum"],
            sections=[
                DocumentSection(
                    section="Abstract",
                    text="St. John's wort induces CYP3A4 and reduces midazolam exposure.",
                )
            ],
        ),
        RawDocument(
            doc_id="pmc:PMC2",
            source="pmc_oa",
            year=2023,
            evidence_level_hint="CLINICAL_OR_MECHANISTIC_LITERATURE",
            entity_ids_hint=["food:citrus_paradisi"],
            sections=[
                DocumentSection(
                    section="Abstract",
                    text="Grapefruit juice bergamottin inhibits intestinal CYP3A4.",
                )
            ],
        ),
    ]

    qclient = QdrantClient(":memory:")
    enc = _MockEncoder()
    indexer = QdrantIndexer(client=qclient, encoder=enc, collection_name="test_chunks")

    indexer.build_from_documents(
        docs,
        parents_path=tmp_path / "parents.jsonl",
        stats_path=tmp_path / "index_stats.md",
    )
    count_1 = qclient.count("test_chunks").count

    # Second run must keep the exact same point count (deterministic uuid5)
    indexer.build_from_documents(
        docs,
        parents_path=tmp_path / "parents.jsonl",
        stats_path=tmp_path / "index_stats.md",
    )
    count_2 = qclient.count("test_chunks").count
    assert count_1 == count_2 == 2
    assert (tmp_path / "index_stats.md").exists()

    searcher = HybridSearcher(
        client=qclient,
        encoder=enc,
        reranker=_MockReranker(),
        collection_name="test_chunks",
    )
    filtered = searcher.search("CYP3A4", entity_ids=["food:citrus_paradisi"], top_k=5)
    assert len(filtered) == 1
    assert filtered[0].doc_id == "pmc:PMC2"


def test_queries30_valid_and_eval_metrics() -> None:
    lines = Path("eval/retrieval/queries30.jsonl").read_text(encoding="utf-8").splitlines()
    queries = [RetrievalQuery.model_validate_json(line) for line in lines if line.strip()]
    assert len(queries) == 30
    assert all(q.expected_doc_ids == [] for q in queries)

    hit5, mrr = compute_hit_at_k_and_mrr(
        [
            (["d2", "d1", "d3"], ["d1"]),
            (["d4", "d5"], ["d4"]),
        ],
        k=5,
    )
    assert hit5 == 1.0
    assert mrr == 0.75
