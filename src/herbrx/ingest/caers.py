"""openFDA food/CAERS adverse event ingestor for supplement & botanical products."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from herbrx.common.manifests import sha256_file, write_manifest
from herbrx.ingest.documents import (
    EVIDENCE_LEVEL_BY_SOURCE,
    DocumentSection,
    RawDocument,
    save_documents_jsonl,
)

OPENFDA_CAERS_URL = "https://api.fda.gov/food/event.json"
CAERS_LICENSE_NOTE = "openFDA CAERS (US Government public domain; with openFDA disclaimer)."


def parse_caers_event(
    event: dict[str, Any],
    entity_ids_hint: list[str] | None = None,
) -> RawDocument | None:
    """Convert a single openFDA CAERS JSON event into a structured RawDocument."""
    report_num = str(event.get("report_number", "")).strip()
    if not report_num:
        return None

    products = [
        str(p.get("name_brand", "")).strip()
        for p in (event.get("products") or [])
        if p.get("name_brand")
    ]
    reactions = [str(r) for r in (event.get("reactions") or []) if r]
    outcomes = [str(o) for o in (event.get("outcomes") or []) if o]
    date_started = str(event.get("date_started") or event.get("date_created") or "")

    year: int | None = None
    if len(date_started) >= 4 and date_started[:4].isdigit():
        year = int(date_started[:4])

    lines = [
        f"Report Number: {report_num}",
        f"Products: {', '.join(products) if products else 'Unspecified'}",
        f"Reactions: {', '.join(reactions) if reactions else 'Unspecified'}",
        f"Outcomes: {', '.join(outcomes) if outcomes else 'Unspecified'}",
        f"Date: {date_started or 'Unspecified'}",
    ]
    return RawDocument(
        doc_id=f"caers:{report_num}",
        source="caers",
        title=f"CAERS Report {report_num}",
        year=year,
        url=OPENFDA_CAERS_URL,
        license="US Government public domain",
        evidence_level_hint=EVIDENCE_LEVEL_BY_SOURCE["caers"],
        entity_ids_hint=list(entity_ids_hint or []),
        sections=[DocumentSection(section="Adverse Event Narrative", text="\n".join(lines))],
    )


class CAERSIngestor:
    """Fetch openFDA CAERS reports matching in-scope botanicals and supplements."""

    def __init__(
        self,
        output_path: Path = Path("data/raw/corpus/caers.jsonl"),
        manifest_path: Path = Path("data/manifests/caers.json"),
        http_client: httpx.Client | None = None,
    ) -> None:
        self.output_path = output_path
        self.manifest_path = manifest_path
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(timeout=15.0)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> CAERSIngestor:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    @retry(
        retry=retry_if_exception_type((httpx.HTTPError, httpx.TimeoutException)),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=8),
        reraise=True,
    )
    def _query_events(self, product_term: str, limit: int = 5) -> list[dict[str, Any]]:
        resp = self._client.get(
            OPENFDA_CAERS_URL,
            params={
                "search": f'products.name_brand:"{product_term}"',
                "limit": limit,
            },
        )
        if resp.status_code == 404:
            return []
        resp.raise_for_status()
        results = resp.json().get("results") or []
        return [r for r in results if isinstance(r, dict)]

    def ingest_products(
        self,
        items: list[dict[str, str]],
        per_item_limit: int = 5,
        max_items: int | None = None,
    ) -> list[RawDocument]:
        """Fetch CAERS reports for [{entity_id, search_term}] and save JSONL."""
        docs_by_id: dict[str, RawDocument] = {}
        subset = items[:max_items] if max_items is not None else items
        for item in subset:
            try:
                events = self._query_events(item["search_term"], limit=per_item_limit)
            except Exception:
                continue
            for ev in events:
                doc = parse_caers_event(ev, entity_ids_hint=[item["entity_id"]])
                if doc is not None:
                    docs_by_id[doc.doc_id] = doc

        docs = list(docs_by_id.values())
        save_documents_jsonl(docs, self.output_path)
        write_manifest(
            self.manifest_path,
            source="caers",
            url=OPENFDA_CAERS_URL,
            sha256=sha256_file(self.output_path),
            license_note=CAERS_LICENSE_NOTE,
            extra={"document_count": len(docs)},
        )
        return docs
