"""DailyMed SPL ingestor extracting Drug Interactions & Contraindications sections."""

from __future__ import annotations

import time
import xml.etree.ElementTree as ET
from pathlib import Path

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from herbrx.common.manifests import sha256_file, write_manifest
from herbrx.ingest.documents import (
    EVIDENCE_LEVEL_BY_SOURCE,
    DocumentSection,
    RawDocument,
    save_documents_jsonl,
)

DAILYMED_BASE_URL = "https://dailymed.nlm.nih.gov/dailymed/services/v2"
DAILYMED_LICENSE_NOTE = "DailyMed FDA SPL drug labeling (US Government public domain)."

# Standard HL7 LOINC section codes for FDA SPL labels
LOINC_DRUG_INTERACTIONS = "34073-7"
LOINC_CONTRAINDICATIONS = "34070-3"
TARGET_LOINC_NAMES = {
    LOINC_DRUG_INTERACTIONS: "Drug Interactions",
    LOINC_CONTRAINDICATIONS: "Contraindications",
}


def parse_spl_sections(
    xml_text: str,
    *,
    set_id: str,
    drug_name: str,
    entity_ids_hint: list[str] | None = None,
) -> RawDocument | None:
    """Extract Drug Interactions (34073-7) and Contraindications (34070-3) from SPL XML."""
    root = ET.fromstring(xml_text)
    sections: list[DocumentSection] = []

    for sec in root.iter():
        if not sec.tag.endswith("section"):
            continue
        code_el = next((ch for ch in sec if ch.tag.endswith("code")), None)
        if code_el is None:
            continue
        code = code_el.attrib.get("code", "")
        if code not in TARGET_LOINC_NAMES:
            continue

        text_el = next((ch for ch in sec if ch.tag.endswith("text")), None)
        if text_el is None:
            continue
        text = " ".join(text_el.itertext()).strip()
        if text:
            sections.append(DocumentSection(section=TARGET_LOINC_NAMES[code], text=text))

    if not sections:
        return None

    return RawDocument(
        doc_id=f"dailymed:{set_id}",
        source="dailymed",
        title=drug_name,
        set_id=set_id,
        url=f"https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid={set_id}",
        license="US Government public domain",
        evidence_level_hint=EVIDENCE_LEVEL_BY_SOURCE["dailymed"],
        entity_ids_hint=list(entity_ids_hint or []),
        sections=sections,
    )


class DailyMedIngestor:
    """Fetch FDA SPL drug label sections via DailyMed v2 REST API."""

    def __init__(
        self,
        output_path: Path = Path("data/raw/corpus/dailymed.jsonl"),
        manifest_path: Path = Path("data/manifests/dailymed.json"),
        http_client: httpx.Client | None = None,
        min_interval_seconds: float = 0.3,
    ) -> None:
        self.output_path = output_path
        self.manifest_path = manifest_path
        self.min_interval_seconds = min_interval_seconds
        self._last_request_ts = 0.0
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(timeout=20.0)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> DailyMedIngestor:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _throttle(self) -> None:
        elapsed = time.monotonic() - self._last_request_ts
        if elapsed < self.min_interval_seconds:
            time.sleep(self.min_interval_seconds - elapsed)
        self._last_request_ts = time.monotonic()

    @retry(
        retry=retry_if_exception_type((httpx.HTTPError, httpx.TimeoutException)),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=8),
        reraise=True,
    )
    def _find_set_id(self, drug_name: str) -> str | None:
        self._throttle()
        resp = self._client.get(
            f"{DAILYMED_BASE_URL}/spls.json",
            params={"drug_name": drug_name, "pagesize": 1},
        )
        resp.raise_for_status()
        data = resp.json().get("data") or []
        if not data:
            return None
        return str(data[0].get("setid", "")).strip() or None

    @retry(
        retry=retry_if_exception_type((httpx.HTTPError, httpx.TimeoutException)),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=8),
        reraise=True,
    )
    def _fetch_spl_xml(self, set_id: str) -> str:
        self._throttle()
        resp = self._client.get(f"{DAILYMED_BASE_URL}/spls/{set_id}.xml")
        resp.raise_for_status()
        return resp.text

    def ingest_drugs(
        self,
        drugs: list[dict[str, str]],
        limit: int | None = None,
    ) -> list[RawDocument]:
        """Fetch DailyMed SPL sections for [{entity_id, name}] and save JSONL."""
        docs_by_id: dict[str, RawDocument] = {}
        subset = drugs[:limit] if limit is not None else drugs
        for item in subset:
            try:
                set_id = self._find_set_id(item["name"])
                if not set_id:
                    continue
                xml_text = self._fetch_spl_xml(set_id)
                doc = parse_spl_sections(
                    xml_text,
                    set_id=set_id,
                    drug_name=item["name"],
                    entity_ids_hint=[item["entity_id"]],
                )
                if doc is not None:
                    docs_by_id[doc.doc_id] = doc
            except Exception:
                continue

        docs = list(docs_by_id.values())
        save_documents_jsonl(docs, self.output_path)
        write_manifest(
            self.manifest_path,
            source="dailymed",
            url=DAILYMED_BASE_URL,
            sha256=sha256_file(self.output_path),
            license_note=DAILYMED_LICENSE_NOTE,
            extra={"document_count": len(docs)},
        )
        return docs
