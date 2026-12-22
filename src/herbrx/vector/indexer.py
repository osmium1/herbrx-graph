"""Qdrant hybrid vector indexer for HerbRx literature chunks."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    PayloadSchemaType,
    PointStruct,
    SparseVector,
    SparseVectorParams,
    VectorParams,
)

from herbrx.common.settings import get_settings
from herbrx.ingest.documents import RawDocument, load_documents_jsonl
from herbrx.vector.chunking import ChildChunk, MentionTagger, ParentSection, chunk_document
from herbrx.vector.models import BgeM3Encoder, TextEncoder

COLLECTION_NAME = "herbrx_chunks"
DENSE_DIM = 1024
CORPUS_DIR_DEFAULT = Path("data/raw/corpus")
PARENTS_PATH_DEFAULT = Path("data/processed/parents.jsonl")
INDEX_STATS_DEFAULT = Path("docs/reports/index_stats.md")


class QdrantIndexer:
    """Create and idempotently populate the Qdrant hybrid chunk collection."""

    def __init__(
        self,
        client: QdrantClient,
        encoder: TextEncoder | None = None,
        collection_name: str = COLLECTION_NAME,
    ) -> None:
        self.client = client
        self.encoder = encoder or BgeM3Encoder(get_settings().EMBEDDING_MODEL)
        self.collection_name = collection_name

    @classmethod
    def from_settings(cls, encoder: TextEncoder | None = None) -> QdrantIndexer:
        settings = get_settings()
        client = QdrantClient(url=settings.QDRANT_URL, timeout=30)
        return cls(client=client, encoder=encoder or BgeM3Encoder(settings.EMBEDDING_MODEL))

    def ensure_collection(self) -> None:
        """Create collection with dense+sparse named vectors and payload indexes."""
        if not self.client.collection_exists(self.collection_name):
            self.client.create_collection(
                collection_name=self.collection_name,
                vectors_config={
                    "dense": VectorParams(size=DENSE_DIM, distance=Distance.COSINE),
                },
                sparse_vectors_config={
                    "sparse": SparseVectorParams(),
                },
            )
        self.client.create_payload_index(
            collection_name=self.collection_name,
            field_name="entity_ids",
            field_schema=PayloadSchemaType.KEYWORD,
        )
        self.client.create_payload_index(
            collection_name=self.collection_name,
            field_name="source",
            field_schema=PayloadSchemaType.KEYWORD,
        )
        self.client.create_payload_index(
            collection_name=self.collection_name,
            field_name="year",
            field_schema=PayloadSchemaType.INTEGER,
        )

    def index_chunks(self, chunks: list[ChildChunk], batch_size: int = 32) -> int:
        """Idempotently upsert ChildChunk records into Qdrant using deterministic point IDs."""
        if not chunks:
            return 0
        self.ensure_collection()
        for start in range(0, len(chunks), batch_size):
            batch = chunks[start : start + batch_size]
            encoded = self.encoder.encode_batch([c.text for c in batch])
            points: list[PointStruct] = []
            for chunk, vec in zip(batch, encoded, strict=True):
                payload: dict[str, Any] = {
                    "chunk_id": chunk.chunk_id,
                    "parent_id": chunk.parent_id,
                    "doc_id": chunk.doc_id,
                    "chunk_idx": chunk.chunk_idx,
                    "source": chunk.source,
                    "section": chunk.section,
                    "text": chunk.text,
                    "pmid": chunk.pmid,
                    "set_id": chunk.set_id,
                    "year": chunk.year,
                    "entity_ids": chunk.entity_ids,
                    "evidence_level_hint": chunk.evidence_level_hint,
                }
                points.append(
                    PointStruct(
                        id=chunk.chunk_id,
                        vector={
                            "dense": vec.dense,
                            "sparse": SparseVector(
                                indices=vec.sparse_indices,
                                values=vec.sparse_values,
                            ),
                        },
                        payload=payload,
                    )
                )
            self.client.upsert(collection_name=self.collection_name, points=points)
        return len(chunks)

    def build_from_documents(
        self,
        docs: list[RawDocument],
        *,
        tagger: MentionTagger | None = None,
        parents_path: Path = PARENTS_PATH_DEFAULT,
        stats_path: Path | None = INDEX_STATS_DEFAULT,
        max_tokens: int = 200,
    ) -> dict[str, Any]:
        """Chunk documents, save parents JSONL, upsert chunks, and write stats report."""
        all_parents: list[ParentSection] = []
        all_chunks: list[ChildChunk] = []
        doc_counts: Counter[str] = Counter()
        chunk_counts: Counter[str] = Counter()

        for doc in docs:
            parents, children = chunk_document(doc, tagger=tagger, max_tokens=max_tokens)
            all_parents.extend(parents)
            all_chunks.extend(children)
            doc_counts[doc.source] += 1
            chunk_counts[doc.source] += len(children)

        parents_path.parent.mkdir(parents=True, exist_ok=True)
        parents_lines = [p.model_dump_json() for p in all_parents]
        parents_path.write_text(
            "\n".join(parents_lines) + ("\n" if parents_lines else ""),
            encoding="utf-8",
        )

        self.ensure_collection()
        self.index_chunks(all_chunks)

        if stats_path is not None:
            write_index_stats(
                stats_path=stats_path,
                doc_counts=dict(doc_counts),
                chunk_counts=dict(chunk_counts),
                total_parents=len(all_parents),
            )
        return {
            "documents": dict(doc_counts),
            "chunks": dict(chunk_counts),
            "total_parents": len(all_parents),
            "total_chunks": len(all_chunks),
        }


def load_all_corpus_documents(corpus_dir: Path = CORPUS_DIR_DEFAULT) -> list[RawDocument]:
    """Load all *.jsonl corpus files under data/raw/corpus/."""
    if not corpus_dir.exists():
        return []
    docs: list[RawDocument] = []
    for path in sorted(corpus_dir.glob("*.jsonl")):
        docs.extend(load_documents_jsonl(path))
    return docs


def write_index_stats(
    *,
    stats_path: Path,
    doc_counts: dict[str, int],
    chunk_counts: dict[str, int],
    total_parents: int,
) -> None:
    """Write document/chunk counts per source to docs/reports/index_stats.md."""
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    sources = sorted(set(doc_counts) | set(chunk_counts))
    lines = [
        "# Vector Index Statistics",
        "",
        f"- **Total documents**: {sum(doc_counts.values())}",
        f"- **Total parent sections**: {total_parents}",
        f"- **Total child chunks**: {sum(chunk_counts.values())}",
        "",
        "## Counts by Source",
        "",
        "| Source | Documents | Chunks |",
        "| --- | ---: | ---: |",
    ]
    for src in sources:
        lines.append(f"| `{src}` | {doc_counts.get(src, 0)} | {chunk_counts.get(src, 0)} |")
    if not sources:
        lines.append("| *(none)* | 0 | 0 |")
    stats_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
