"""PMC Open Access subset ingestor via NCBI E-utilities + JATS XML parser."""

from __future__ import annotations

import logging
import re
import time
import xml.etree.ElementTree as ET
from collections.abc import Collection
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

NCBI_EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
PMC_LICENSE_NOTE = "PMC Open Access subset (commercial-use-compatible CC-BY / CC0 only)."

#: article-id types that carry the PMC accession.
_PMC_ID_TYPES = frozenset({"pmcid", "pmc", "pmcaid"})


#: Matches only genuine NonCommercial markers. A bare ``nc`` substring would also hit
#: ordinary words such as "accordance", silently rejecting CC-BY articles.
_NONCOMMERCIAL_RE = re.compile(r"non[\s-]?commercial|\bby[-\s]nc\b|licenses/by-nc")


def is_commercial_compatible_license(license_text: str) -> bool:
    """Return True if license permits commercial/redistribution (CC BY or CC0, not NC)."""
    low = license_text.lower()
    if _NONCOMMERCIAL_RE.search(low):
        return False
    return any(
        tok in low
        for tok in (
            "cc0",
            "cc-by",
            "cc by",
            "creativecommons.org/licenses/by",
            "publicdomain/zero",
        )
    )


def parse_pmc_jats_xml(
    xml_text: str,
    entity_ids_hint: list[str] | None = None,
) -> list[RawDocument]:
    """Parse PMC JATS XML into RawDocument records, filtering to commercial-compatible licenses."""
    root = ET.fromstring(xml_text)
    docs: list[RawDocument] = []
    for article in root.findall(".//article"):
        pmcid = ""
        pmid: str | None = None
        for aid in article.findall(".//article-meta/article-id"):
            id_type = aid.attrib.get("pub-id-type", "")
            val = (aid.text or "").strip()
            # PMC serves the accession as pub-id-type="pmcid" (already "PMC..."-prefixed);
            # older/other records use "pmc" or "pmcaid" with a bare number.
            if id_type in _PMC_ID_TYPES and val and not pmcid:
                pmcid = val if val.upper().startswith("PMC") else f"PMC{val}"
            elif id_type == "pmid" and val:
                pmid = val

        if not pmcid:
            continue

        # Check license
        lic_el = article.find(".//permissions/license")
        lic_text = ""
        if lic_el is not None:
            lic_text = " ".join(lic_el.itertext()).strip()
            href = lic_el.attrib.get("{http://www.w3.org/1999/xlink}href", "")
            lic_text = f"{lic_text} {href}".strip()
        if not is_commercial_compatible_license(lic_text):
            continue

        title_el = article.find(".//article-meta/title-group/article-title")
        title = " ".join(title_el.itertext()).strip() if title_el is not None else pmcid

        year: int | None = None
        year_el = article.find(".//article-meta/pub-date/year")
        if year_el is not None and (year_el.text or "").strip().isdigit():
            year = int((year_el.text or "").strip())

        sections: list[DocumentSection] = []
        abstract_el = article.find(".//article-meta/abstract")
        if abstract_el is not None:
            abs_text = " ".join(abstract_el.itertext()).strip()
            if abs_text:
                sections.append(DocumentSection(section="Abstract", text=abs_text))

        for sec in article.findall("./body/sec"):
            sec_title_el = sec.find("title")
            sec_name = (
                " ".join(sec_title_el.itertext()).strip() if sec_title_el is not None else "Body"
            )
            paras = [" ".join(p.itertext()).strip() for p in sec.findall(".//p")]
            sec_text = "\n".join(p for p in paras if p)
            if sec_text:
                sections.append(DocumentSection(section=sec_name, text=sec_text))

        if not sections:
            continue

        docs.append(
            RawDocument(
                doc_id=f"pmc:{pmcid}",
                source="pmc_oa",
                title=title,
                pmid=pmid,
                year=year,
                url=f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/",
                license=lic_text[:200],
                evidence_level_hint=EVIDENCE_LEVEL_BY_SOURCE["pmc_oa"],
                entity_ids_hint=list(entity_ids_hint or []),
                sections=sections,
            )
        )
    return docs


logger = logging.getLogger(__name__)


class PMCOAIngestor:
    """Search and download PMC Open Access JATS XML articles for in-scope botanicals."""

    def __init__(
        self,
        output_path: Path = Path("data/raw/corpus/pmc_oa.jsonl"),
        manifest_path: Path = Path("data/manifests/pmc_oa.json"),
        min_interval_seconds: float = 0.35,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.output_path = output_path
        self.manifest_path = manifest_path
        self.min_interval_seconds = min_interval_seconds
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(timeout=20.0)
        self._last_request_ts = 0.0

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> PMCOAIngestor:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _throttle(self) -> None:
        if self.min_interval_seconds <= 0:
            return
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
    def _search_pmc(self, term: str, retmax: int = 5) -> list[str]:
        self._throttle()
        resp = self._client.get(
            f"{NCBI_EUTILS}/esearch.fcgi",
            params={"db": "pmc", "term": term, "retmax": retmax, "retmode": "json"},
        )
        resp.raise_for_status()
        ids = resp.json().get("esearchresult", {}).get("idlist") or []
        return [str(i) for i in ids]

    @retry(
        retry=retry_if_exception_type((httpx.HTTPError, httpx.TimeoutException)),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=8),
        reraise=True,
    )
    def _fetch_jats(self, pmc_ids: list[str]) -> str:
        self._throttle()
        resp = self._client.get(
            f"{NCBI_EUTILS}/efetch.fcgi",
            params={"db": "pmc", "id": ",".join(pmc_ids), "retmode": "xml"},
        )
        resp.raise_for_status()
        return resp.text

    def ingest_botanicals(
        self,
        botanicals: list[dict[str, str]],
        max_per_botanical: int = 3,
        limit_botanicals: int | None = None,
        exclude_pmids: Collection[int | str] = (),
        overfetch: int = 5,
    ) -> list[RawDocument]:
        """Search and fetch PMC OA articles for each botanical x interaction terms.

        Papers whose PMID is in ``exclude_pmids`` are dropped; ``overfetch`` extra hits are
        requested so that exclusions and license filtering still leave ``max_per_botanical``.
        """
        excluded = {str(p) for p in exclude_pmids}
        docs_by_id: dict[str, RawDocument] = {}
        items = botanicals[:limit_botanicals] if limit_botanicals is not None else botanicals
        for item in items:
            name = item["name"]
            term = (
                f'"{name}"[Title/Abstract] AND '
                '("drug interaction"[Title/Abstract] OR pharmacokinetic[Title/Abstract] '
                'OR "cytochrome P450"[Title/Abstract]) AND "open access"[filter]'
            )
            try:
                pmc_ids = self._search_pmc(term, retmax=max_per_botanical + overfetch)
                if not pmc_ids:
                    continue
                xml_text = self._fetch_jats(pmc_ids)
                parsed = parse_pmc_jats_xml(xml_text, entity_ids_hint=[item["entity_id"]])
                kept = [d for d in parsed if not (d.pmid and d.pmid in excluded)]
                for doc in kept[:max_per_botanical]:
                    docs_by_id[doc.doc_id] = doc
            except Exception as exc:
                logger.warning("PMC OA fetch failed for %s: %s", name, exc)
                continue

        docs = list(docs_by_id.values())
        save_documents_jsonl(docs, self.output_path)
        write_manifest(
            self.manifest_path,
            source="pmc_oa",
            url=NCBI_EUTILS,
            sha256=sha256_file(self.output_path),
            license_note=PMC_LICENSE_NOTE,
            extra={"document_count": len(docs)},
        )
        return docs
