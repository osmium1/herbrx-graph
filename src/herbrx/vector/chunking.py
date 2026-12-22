"""Parent-child section chunking and Phase 1A entity tagging for corpus documents."""

from __future__ import annotations

import re
import uuid
from pathlib import Path

import pandas as pd
from pydantic import BaseModel, Field

from herbrx.ingest.documents import EVIDENCE_LEVEL_BY_SOURCE, RawDocument
from herbrx.normalize.synonyms import normalize_text

_WORD_SPAN_RE = re.compile(r"\S+")


class ParentSection(BaseModel):
    """Full section parent record."""

    parent_id: str
    doc_id: str
    source: str
    section: str
    text: str
    pmid: str | None = None
    set_id: str | None = None
    year: int | None = None
    entity_ids: list[str] = Field(default_factory=list)
    evidence_level_hint: str


class ChildChunk(BaseModel):
    """Token-bounded child chunk (~200 tokens) preserving exact substring of parent."""

    chunk_id: str
    parent_id: str
    doc_id: str
    chunk_idx: int
    source: str
    section: str
    text: str
    token_count: int
    pmid: str | None = None
    set_id: str | None = None
    year: int | None = None
    entity_ids: list[str] = Field(default_factory=list)
    evidence_level_hint: str


class MentionTagger:
    """Fast deterministic entity tagger backed by Phase 1A synonyms.parquet."""

    def __init__(self, synonym_to_entities: dict[str, set[str]]) -> None:
        self._syn_map = synonym_to_entities
        self._max_ngram = max((len(k.split()) for k in synonym_to_entities), default=1)

    @classmethod
    def from_parquet(
        cls,
        synonyms_path: Path = Path("data/processed/synonyms.parquet"),
    ) -> MentionTagger:
        if not synonyms_path.exists():
            return cls({})
        df = pd.read_parquet(synonyms_path)
        syn_map: dict[str, set[str]] = {}
        for _, row in df.iterrows():
            syn = str(row["synonym_norm"]).strip()
            eid = str(row["entity_id"]).strip()
            if syn and eid:
                syn_map.setdefault(syn, set()).add(eid)
        return cls(syn_map)

    def extract_entity_ids(self, text: str) -> list[str]:
        """Return sorted unique entity_ids whose normalized synonym appears in text."""
        if not self._syn_map or not text:
            return []
        tokens = normalize_text(text).split()
        found: set[str] = set()
        n_toks = len(tokens)
        max_n = min(self._max_ngram, n_toks)
        for i in range(n_toks):
            for n in range(1, max_n + 1):
                if i + n > n_toks:
                    break
                gram = " ".join(tokens[i : i + n])
                if gram in self._syn_map:
                    found.update(self._syn_map[gram])
        return sorted(found)


def _split_section_exact_substrings(text: str, max_tokens: int = 200) -> list[tuple[str, int]]:
    """Split text into chunks of <= max_tokens using exact character spans."""
    spans = [(m.start(), m.end()) for m in _WORD_SPAN_RE.finditer(text)]
    if not spans:
        return []

    chunks: list[tuple[str, int]] = []
    idx = 0
    total = len(spans)
    while idx < total:
        end_idx = min(idx + max_tokens, total)
        # Prefer breaking at a sentence boundary within the second half of the window
        if end_idx < total:
            min_break = idx + max(1, max_tokens // 2)
            for probe in range(end_idx - 1, min_break - 1, -1):
                tok_str = text[spans[probe][0] : spans[probe][1]]
                if tok_str.endswith((".", "!", "?")):
                    end_idx = probe + 1
                    break

        char_start = spans[idx][0]
        char_end = spans[end_idx - 1][1]
        sub = text[char_start:char_end]
        chunks.append((sub, end_idx - idx))
        idx = end_idx
    return chunks


def chunk_document(
    doc: RawDocument,
    *,
    tagger: MentionTagger | None = None,
    max_tokens: int = 200,
) -> tuple[list[ParentSection], list[ChildChunk]]:
    """Split a RawDocument into ParentSection and ChildChunk records."""
    parents: list[ParentSection] = []
    children: list[ChildChunk] = []
    ev_hint = EVIDENCE_LEVEL_BY_SOURCE.get(doc.source, doc.evidence_level_hint)
    chunk_idx = 0

    for sec_idx, sec in enumerate(doc.sections):
        if not sec.text.strip():
            continue
        parent_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{doc.doc_id}::parent::{sec_idx}"))
        sec_entities = set(doc.entity_ids_hint)
        if tagger is not None:
            sec_entities.update(tagger.extract_entity_ids(sec.text))
        sorted_entities = sorted(sec_entities)

        parents.append(
            ParentSection(
                parent_id=parent_id,
                doc_id=doc.doc_id,
                source=doc.source,
                section=sec.section,
                text=sec.text,
                pmid=doc.pmid,
                set_id=doc.set_id,
                year=doc.year,
                entity_ids=sorted_entities,
                evidence_level_hint=ev_hint,
            )
        )

        for sub_text, tok_count in _split_section_exact_substrings(sec.text, max_tokens=max_tokens):
            chunk_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{doc.doc_id}::{chunk_idx}"))
            chunk_entities = set(doc.entity_ids_hint)
            if tagger is not None:
                chunk_entities.update(tagger.extract_entity_ids(sub_text))
            children.append(
                ChildChunk(
                    chunk_id=chunk_id,
                    parent_id=parent_id,
                    doc_id=doc.doc_id,
                    chunk_idx=chunk_idx,
                    source=doc.source,
                    section=sec.section,
                    text=sub_text,
                    token_count=tok_count,
                    pmid=doc.pmid,
                    set_id=doc.set_id,
                    year=doc.year,
                    entity_ids=sorted(chunk_entities) or sorted_entities,
                    evidence_level_hint=ev_hint,
                )
            )
            chunk_idx += 1

    return parents, children
