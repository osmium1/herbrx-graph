"""NCBI E-utilities taxonomy client for resolving botanical and food tax IDs."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from herbrx.common.manifests import sha256_file, write_manifest

NCBI_EUTILS_BASE_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
NCBI_LICENSE_NOTE = "NCBI Taxonomy / E-utilities (US Government public domain)."


class NCBITaxonomyClient:
    """Resolve organism scientific names to NCBI Taxonomy IDs with polite rate limiting."""

    def __init__(
        self,
        cache_path: Path = Path("data/raw/ncbi_taxonomy_cache.json"),
        manifest_path: Path = Path("data/manifests/ncbi_taxonomy.json"),
        min_interval_seconds: float = 0.35,
        timeout: float = 15.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.cache_path = cache_path
        self.manifest_path = manifest_path
        self.min_interval_seconds = min_interval_seconds
        self.timeout = timeout
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(timeout=timeout)
        self._last_request_ts: float = 0.0
        self._cache: dict[str, dict[str, Any] | None] = self._load_cache()

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> NCBITaxonomyClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _load_cache(self) -> dict[str, dict[str, Any] | None]:
        if self.cache_path.exists():
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        return {}

    def save_cache(self) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self._cache, indent=2, sort_keys=True) + "\n"
        self.cache_path.write_text(payload, encoding="utf-8")
        write_manifest(
            self.manifest_path,
            source="ncbi_taxonomy",
            url=NCBI_EUTILS_BASE_URL,
            sha256=sha256_file(self.cache_path),
            license_note=NCBI_LICENSE_NOTE,
            extra={"cached_queries": len(self._cache)},
        )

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
    def _get_json(self, endpoint: str, params: dict[str, str | int]) -> dict[str, Any]:
        self._throttle()
        response = self._client.get(f"{NCBI_EUTILS_BASE_URL}/{endpoint}", params=params)
        response.raise_for_status()
        data = response.json()
        return data if isinstance(data, dict) else {}

    def resolve_taxid(self, latin_name: str) -> dict[str, Any] | None:
        """Resolve a Latin organism name to {tax_id, scientific_name, rank} or None."""
        key = latin_name.strip().lower()
        if key in self._cache:
            return self._cache[key]

        search = self._get_json(
            "esearch.fcgi",
            {
                "db": "taxonomy",
                "term": f"{latin_name}[Scientific Name]",
                "retmode": "json",
            },
        )
        id_list = search.get("esearchresult", {}).get("idlist") or []
        if not id_list:
            # Fallback to All Names for synonyms (e.g., Emblica officinalis -> Phyllanthus emblica)
            search = self._get_json(
                "esearch.fcgi",
                {
                    "db": "taxonomy",
                    "term": f"{latin_name}[All Names]",
                    "retmode": "json",
                },
            )
            id_list = search.get("esearchresult", {}).get("idlist") or []

        if not id_list:
            self._cache[key] = None
            return None

        tax_id = str(id_list[0])
        summary = self._get_json(
            "esummary.fcgi",
            {"db": "taxonomy", "id": tax_id, "retmode": "json"},
        )
        entry = summary.get("result", {}).get(tax_id, {})
        result = {
            "tax_id": tax_id,
            "scientific_name": entry.get("scientificname", latin_name),
            "rank": entry.get("rank", ""),
        }
        self._cache[key] = result
        return result
