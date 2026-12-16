"""RxNav / RxClass client for resolving drug RxCUIs and WHO ATC classes."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from herbrx.common.manifests import sha256_file, write_manifest

RXNAV_BASE_URL = "https://rxnav.nlm.nih.gov/REST"
RXNAV_LICENSE_NOTE = (
    "UMLS / NLM RxNorm & RxClass terms (public domain / attribution; verify redistribution)."
)


class RxNormClient:
    """Client for RxNav REST API with on-disk JSON caching and retries."""

    def __init__(
        self,
        cache_path: Path = Path("data/raw/rxnorm_cache.json"),
        manifest_path: Path = Path("data/manifests/rxnorm.json"),
        timeout: float = 15.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.cache_path = cache_path
        self.manifest_path = manifest_path
        self.timeout = timeout
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(timeout=timeout)
        self._cache: dict[str, Any] = self._load_cache()

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> RxNormClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _load_cache(self) -> dict[str, Any]:
        if self.cache_path.exists():
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        return {"rxcui": {}, "atc": {}}

    def save_cache(self) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self._cache, indent=2, sort_keys=True) + "\n"
        self.cache_path.write_text(payload, encoding="utf-8")
        write_manifest(
            self.manifest_path,
            source="rxnorm_rxclass",
            url=RXNAV_BASE_URL,
            sha256=sha256_file(self.cache_path),
            license_note=RXNAV_LICENSE_NOTE,
            extra={
                "cached_rxcui_queries": len(self._cache.get("rxcui", {})),
                "cached_atc_queries": len(self._cache.get("atc", {})),
            },
        )

    @retry(
        retry=retry_if_exception_type((httpx.HTTPError, httpx.TimeoutException)),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=8),
        reraise=True,
    )
    def _get_json(self, path: str, params: dict[str, str | int]) -> dict[str, Any]:
        response = self._client.get(f"{RXNAV_BASE_URL}/{path}", params=params)
        response.raise_for_status()
        data = response.json()
        return data if isinstance(data, dict) else {}

    def resolve_rxcui(self, name: str) -> str | None:
        """Resolve a drug generic name to an RxCUI string, or None if not found."""
        key = name.strip().lower()
        rxcui_cache: dict[str, str | None] = self._cache.setdefault("rxcui", {})
        if key in rxcui_cache:
            return rxcui_cache[key]

        data = self._get_json("rxcui.json", {"name": name, "search": 1})
        ids = data.get("idGroup", {}).get("rxnormId") or []
        if not ids:
            # Fall back to normalized string search (search=2)
            data = self._get_json("rxcui.json", {"name": name, "search": 2})
            ids = data.get("idGroup", {}).get("rxnormId") or []

        rxcui = str(ids[0]) if ids else None
        rxcui_cache[key] = rxcui
        return rxcui

    def fetch_atc_classes(self, rxcui: str) -> list[dict[str, str]]:
        """Fetch WHO ATC class entries ({class_id, class_name}) for an RxCUI."""
        atc_cache: dict[str, list[dict[str, str]]] = self._cache.setdefault("atc", {})
        if rxcui in atc_cache:
            return atc_cache[rxcui]

        data = self._get_json(
            "rxclass/class/byRxcui.json",
            {"rxcui": rxcui, "relaSource": "ATC"},
        )
        raw_items = data.get("rxclassDrugInfoList", {}).get("rxclassDrugInfo") or []
        classes: list[dict[str, str]] = []
        seen: set[str] = set()
        for item in raw_items:
            concept = item.get("rxclassMinConceptItem", {})
            class_id = str(concept.get("classId", "")).strip()
            class_name = str(concept.get("className", "")).strip()
            if class_id and class_id not in seen:
                seen.add(class_id)
                classes.append({"class_id": class_id, "class_name": class_name})

        atc_cache[rxcui] = classes
        return classes

    def resolve_drug(self, name: str) -> tuple[str | None, list[dict[str, str]]]:
        """Resolve a drug name to (rxcui, atc_classes)."""
        rxcui = self.resolve_rxcui(name)
        if not rxcui:
            return None, []
        atc = self.fetch_atc_classes(rxcui)
        return rxcui, atc
