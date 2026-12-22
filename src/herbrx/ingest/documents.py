"""Shared raw corpus document schema and JSONL I/O for literature ingestion."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

SourceName = Literal["nccih", "pmc_oa", "caers", "dailymed"]

EVIDENCE_LEVEL_BY_SOURCE: dict[str, str] = {
    "dailymed": "CURATED_AUTHORITATIVE",
    "pmc_oa": "CLINICAL_OR_MECHANISTIC_LITERATURE",
    "nccih": "CLINICAL_SUMMARY",
    "caers": "CASE_REPORT_ADVERSE_EVENT",
}


class DocumentSection(BaseModel):
    """A single named section of a corpus document."""

    section: str
    text: str


class RawDocument(BaseModel):
    """Normalized raw corpus document stored in gitignored data/raw/corpus/*.jsonl."""

    doc_id: str
    source: SourceName
    title: str = ""
    pmid: str | None = None
    set_id: str | None = None
    year: int | None = None
    url: str | None = None
    license: str | None = None
    evidence_level_hint: str
    entity_ids_hint: list[str] = Field(default_factory=list)
    sections: list[DocumentSection] = Field(default_factory=list)


def save_documents_jsonl(docs: list[RawDocument], path: Path) -> Path:
    """Write RawDocument records to JSONL."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [doc.model_dump_json() for doc in docs]
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return path


def load_documents_jsonl(path: Path) -> list[RawDocument]:
    """Load RawDocument records from JSONL."""
    if not path.exists():
        return []
    docs: list[RawDocument] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            docs.append(RawDocument.model_validate_json(line))
    return docs
