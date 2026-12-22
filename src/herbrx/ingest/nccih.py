"""NCCIH 'Herbs at a Glance' ingestor respecting robots.txt and rate limits."""

from __future__ import annotations

import re
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.robotparser import RobotFileParser

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from herbrx.common.manifests import sha256_file, write_manifest
from herbrx.ingest.documents import (
    EVIDENCE_LEVEL_BY_SOURCE,
    DocumentSection,
    RawDocument,
    save_documents_jsonl,
)

NCCIH_BASE_URL = "https://www.nccih.nih.gov"
NCCIH_ROBOTS_URL = f"{NCCIH_BASE_URL}/robots.txt"
NCCIH_LICENSE_NOTE = "NCCIH (US Government public domain; text stored locally only)."

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _to_nccih_slug(common_name: str) -> str:
    return _SLUG_RE.sub("-", common_name.strip().lower()).strip("-")


class _NCCIHSectionParser(HTMLParser):
    """Extract heading-delimited sections from NCCIH HTML without altering text."""

    def __init__(self) -> None:
        super().__init__()
        self.sections: list[DocumentSection] = []
        self._current_heading = "Overview"
        self._current_chunks: list[str] = []
        self._in_heading = False
        self._in_content = False
        self._skip_depth = 0
        self._heading_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "nav", "footer", "header"}:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if tag in {"h1", "h2", "h3"}:
            self._flush_section()
            self._in_heading = True
            self._heading_buf = []
        elif tag in {"p", "li"}:
            self._in_content = True

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "nav", "footer", "header"}:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return
        if tag in {"h1", "h2", "h3"} and self._in_heading:
            heading = " ".join("".join(self._heading_buf).split())
            if heading:
                self._current_heading = heading
            self._in_heading = False
        elif tag in {"p", "li"} and self._in_content:
            self._current_chunks.append("\n")
            self._in_content = False

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_heading:
            self._heading_buf.append(data)
        elif self._in_content:
            self._current_chunks.append(data)

    def _flush_section(self) -> None:
        text = "".join(self._current_chunks).strip()
        if text:
            self.sections.append(DocumentSection(section=self._current_heading, text=text))
        self._current_chunks = []

    def close(self) -> None:
        super().close()
        self._flush_section()


def parse_nccih_html(html: str) -> list[DocumentSection]:
    """Parse NCCIH HTML into DocumentSection objects."""
    parser = _NCCIHSectionParser()
    parser.feed(html)
    parser.close()
    return parser.sections


class NCCIHIngestor:
    """Fetch NCCIH Herbs at a Glance pages for in-scope botanicals."""

    def __init__(
        self,
        output_path: Path = Path("data/raw/corpus/nccih.jsonl"),
        manifest_path: Path = Path("data/manifests/nccih.json"),
        min_interval_seconds: float = 0.5,
        user_agent: str = "herbrx-research-bot/0.1",
        http_client: httpx.Client | None = None,
    ) -> None:
        self.output_path = output_path
        self.manifest_path = manifest_path
        self.min_interval_seconds = min_interval_seconds
        self.user_agent = user_agent
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(
            timeout=15.0,
            follow_redirects=True,
            headers={"User-Agent": user_agent},
        )
        self._last_request_ts = 0.0
        self._robot_parser: RobotFileParser | None = None

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> NCCIHIngestor:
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

    def _is_allowed(self, url: str) -> bool:
        if self._robot_parser is None:
            rp = RobotFileParser()
            try:
                resp = self._client.get(NCCIH_ROBOTS_URL)
                if resp.status_code == 200:
                    rp.parse(resp.text.splitlines())
                else:
                    rp.parse(["User-agent: *", "Allow: /"])
            except Exception:
                rp.parse(["User-agent: *", "Allow: /"])
            self._robot_parser = rp
        return self._robot_parser.can_fetch(self.user_agent, url)

    @retry(
        retry=retry_if_exception_type((httpx.HTTPError, httpx.TimeoutException)),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=8),
        reraise=True,
    )
    def _fetch_html(self, url: str) -> str | None:
        self._throttle()
        resp = self._client.get(url)
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return resp.text

    def ingest_botanicals(
        self,
        botanicals: list[dict[str, str]],
        limit: int | None = None,
    ) -> list[RawDocument]:
        """Fetch NCCIH pages for [{entity_id, common_name, name}] and save JSONL."""
        docs: list[RawDocument] = []
        items = botanicals[:limit] if limit is not None else botanicals
        for item in items:
            common = item.get("common_name") or item["name"]
            slug = _to_nccih_slug(common)
            if not slug:
                continue
            url = f"{NCCIH_BASE_URL}/health/{slug}"
            if not self._is_allowed(url):
                continue
            try:
                html = self._fetch_html(url)
            except Exception:
                continue
            if not html:
                continue
            sections = parse_nccih_html(html)
            if not sections:
                continue
            docs.append(
                RawDocument(
                    doc_id=f"nccih:{slug}",
                    source="nccih",
                    title=common,
                    url=url,
                    license="US Government public domain",
                    evidence_level_hint=EVIDENCE_LEVEL_BY_SOURCE["nccih"],
                    entity_ids_hint=[item["entity_id"]],
                    sections=sections,
                )
            )

        save_documents_jsonl(docs, self.output_path)
        write_manifest(
            self.manifest_path,
            source="nccih",
            url=NCCIH_BASE_URL,
            sha256=sha256_file(self.output_path),
            license_note=NCCIH_LICENSE_NOTE,
            extra={"document_count": len(docs)},
        )
        return docs
