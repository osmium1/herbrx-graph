"""exclude_pmids keeps gold-cited PubMed records out of retrieval."""

from __future__ import annotations

from pathlib import Path

from qdrant_client import QdrantClient

from herbrx.ingest.documents import DocumentSection, RawDocument
from herbrx.vector.indexer import QdrantIndexer
from herbrx.vector.search import HybridSearcher
from tests.unit.test_vector_chunking import _MockEncoder, _MockReranker


def _doc(doc_id: str, pmid: str) -> RawDocument:
    return RawDocument(
        doc_id=doc_id,
        source="pmc_oa",
        pmid=pmid,
        year=2020,
        evidence_level_hint="CLINICAL_OR_MECHANISTIC_LITERATURE",
        entity_ids_hint=["food:citrus_paradisi"],
        sections=[DocumentSection(section="Abstract", text="Grapefruit inhibits CYP3A4.")],
    )


def test_exclude_pmids_filters_results(tmp_path: Path) -> None:
    client = QdrantClient(":memory:")
    enc = _MockEncoder()
    QdrantIndexer(client=client, encoder=enc, collection_name="ex").build_from_documents(
        [_doc("pmc:A", "111"), _doc("pmc:B", "222")],
        parents_path=tmp_path / "p.jsonl",
        stats_path=tmp_path / "s.md",
    )
    searcher = HybridSearcher(
        client=client, encoder=enc, reranker=_MockReranker(), collection_name="ex"
    )
    assert {h.doc_id for h in searcher.search("CYP3A4", top_k=5)} == {"pmc:A", "pmc:B"}
    only_b = searcher.search("CYP3A4", top_k=5, exclude_pmids={111})
    assert {h.doc_id for h in only_b} == {"pmc:B"}
    with_entities = searcher.search(
        "CYP3A4", entity_ids=["food:citrus_paradisi"], exclude_pmids=["111", 222]
    )
    assert with_entities == []
