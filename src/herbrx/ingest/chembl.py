"""ChEMBL bioactivity ingestor for curated key constituents against scope proteins.

For every compound in data/curated/key_constituents.csv it looks up the ChEMBL molecule by
InChIKey (exact match first, connectivity-block match as a recorded fallback), then downloads
human Ki / IC50 / EC50 / AC50 activities against the scope proteins' ChEMBL single-protein targets.
Responses are cached on disk and requests are rate-limited. Nothing is imputed: a compound with no
ChEMBL record simply yields no rows.
"""

from __future__ import annotations

import csv
import hashlib
import json
import time
from collections.abc import Collection, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from herbrx.common.manifests import sha256_file, write_manifest

CHEMBL_API = "https://www.ebi.ac.uk/chembl/api/data"
USER_AGENT = "herbrx-research-bot/0.1"
CHEMBL_DIR = Path("data/raw/chembl")
CHEMBL_ACTIVITIES_CSV = CHEMBL_DIR / "activities.csv"
CHEMBL_MANIFEST = Path("data/manifests/chembl.json")
ACTIVITY_TYPES = ("Ki", "IC50", "EC50", "AC50")
CSV_FIELDS = [
    "inchikey",
    "compound_name",
    "molecule_chembl_id",
    "match",
    "uniprot_id",
    "target_chembl_id",
    "activity_id",
    "standard_type",
    "standard_relation",
    "standard_value",
    "standard_units",
    "document_chembl_id",
    "pmid",
    "retrieved_at",
]


@dataclass(frozen=True)
class Compound:
    """A curated compound to look up."""

    inchikey: str
    name: str


class ChemblClient:
    """Tiny cached, rate-limited JSON client for the ChEMBL REST API."""

    def __init__(
        self,
        cache_dir: Path = CHEMBL_DIR / "cache",
        min_interval: float = 0.6,
        client: httpx.Client | None = None,
    ) -> None:
        self.cache_dir = cache_dir
        self.min_interval = min_interval
        self._last = 0.0
        self._owns = client is None
        self._http = client or httpx.Client(
            timeout=60.0, follow_redirects=True, headers={"User-Agent": USER_AGENT}
        )

    def close(self) -> None:
        if self._owns:
            self._http.close()

    def get(self, endpoint: str, params: dict[str, str | int]) -> dict[str, Any]:
        """GET ``{CHEMBL_API}/{endpoint}.json`` with caching, throttling and 3 retries."""
        key = hashlib.sha256(
            json.dumps([endpoint, sorted(params.items())], default=str).encode()
        ).hexdigest()
        cache_file = self.cache_dir / f"{key}.json"
        if cache_file.exists():
            cached: dict[str, Any] = json.loads(cache_file.read_text(encoding="utf-8"))
            return cached
        last_error: Exception | None = None
        for attempt in range(3):
            delta = time.monotonic() - self._last
            if delta < self.min_interval:
                time.sleep(self.min_interval - delta)
            self._last = time.monotonic()
            try:
                resp = self._http.get(f"{CHEMBL_API}/{endpoint}.json", params=params)
                resp.raise_for_status()
                data: dict[str, Any] = resp.json()
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                cache_file.write_text(json.dumps(data), encoding="utf-8")
                return data
            except (httpx.HTTPError, ValueError) as exc:
                last_error = exc
                time.sleep(2.0 * (attempt + 1))
        raise RuntimeError(f"ChEMBL request failed: {endpoint} {params}: {last_error}")

    def pages(
        self, endpoint: str, key: str, params: dict[str, str | int]
    ) -> Iterator[dict[str, Any]]:
        """Iterate over all records of a paginated list endpoint."""
        offset = 0
        while True:
            data = self.get(endpoint, {**params, "limit": 1000, "offset": offset})
            yield from data.get(key, [])
            if not data.get("page_meta", {}).get("next"):
                return
            offset += 1000


def find_target_ids(client: ChemblClient, uniprot_ids: Collection[str]) -> dict[str, str]:
    """Map human single-protein ChEMBL target IDs -> UniProt accession."""
    out: dict[str, str] = {}
    for acc in sorted(uniprot_ids):
        data = client.get("target", {"target_components__accession": acc, "limit": 20})
        for target in data.get("targets", []):
            if target.get("target_type") == "SINGLE PROTEIN" and target.get("organism") == (
                "Homo sapiens"
            ):
                out[str(target["target_chembl_id"])] = acc
                break
    return out


def find_molecules(client: ChemblClient, inchikey: str) -> list[tuple[str, str]]:
    """[(molecule_chembl_id, match_type)] by exact InChIKey, else by connectivity block."""
    exact = client.get(
        "molecule", {"molecule_structures__standard_inchi_key": inchikey, "limit": 5}
    )
    if exact.get("molecules"):
        return [(str(m["molecule_chembl_id"]), "exact") for m in exact["molecules"]]
    block = inchikey.split("-")[0]
    loose = client.get(
        "molecule", {"molecule_structures__standard_inchi_key__startswith": block, "limit": 5}
    )
    return [(str(m["molecule_chembl_id"]), "connectivity") for m in loose.get("molecules", [])]


def document_pmids(client: ChemblClient, doc_ids: Collection[str]) -> dict[str, str]:
    """document_chembl_id -> PubMed ID (only where ChEMBL records one)."""
    out: dict[str, str] = {}
    ids = sorted(doc_ids)
    for start in range(0, len(ids), 50):
        data = client.get(
            "document", {"document_chembl_id__in": ",".join(ids[start : start + 50]), "limit": 100}
        )
        for doc in data.get("documents", []):
            if doc.get("pubmed_id"):
                out[str(doc["document_chembl_id"])] = str(doc["pubmed_id"])
    return out


def fetch_activities(
    client: ChemblClient,
    compounds: Collection[Compound],
    target_to_uniprot: dict[str, str],
) -> list[dict[str, str]]:
    """Activity rows (CSV-ready) for all compounds against the given targets."""
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows: list[dict[str, str]] = []
    for comp in sorted(compounds, key=lambda c: c.inchikey):
        for mol_id, match in find_molecules(client, comp.inchikey):
            for act in client.pages(
                "activity",
                "activities",
                {
                    "molecule_chembl_id": mol_id,
                    "target_chembl_id__in": ",".join(sorted(target_to_uniprot)),
                    "standard_type__in": ",".join(ACTIVITY_TYPES),
                },
            ):
                target = str(act.get("target_chembl_id") or "")
                if target not in target_to_uniprot or not act.get("standard_value"):
                    continue
                rows.append(
                    {
                        "inchikey": comp.inchikey,
                        "compound_name": comp.name,
                        "molecule_chembl_id": mol_id,
                        "match": match,
                        "uniprot_id": target_to_uniprot[target],
                        "target_chembl_id": target,
                        "activity_id": str(act.get("activity_id")),
                        "standard_type": str(act.get("standard_type")),
                        "standard_relation": str(act.get("standard_relation") or ""),
                        "standard_value": str(act.get("standard_value")),
                        "standard_units": str(act.get("standard_units") or ""),
                        "document_chembl_id": str(act.get("document_chembl_id") or ""),
                        "pmid": "",
                        "retrieved_at": now,
                    }
                )
    pmids = document_pmids(
        client, {r["document_chembl_id"] for r in rows if r["document_chembl_id"]}
    )
    for row in rows:
        row["pmid"] = pmids.get(row["document_chembl_id"], "")
    return rows


def write_activities(rows: list[dict[str, str]], path: Path = CHEMBL_ACTIVITIES_CSV) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        writer.writerows(
            sorted(rows, key=lambda r: (r["inchikey"], r["uniprot_id"], r["activity_id"]))
        )


def ingest_chembl(
    compounds: Collection[Compound],
    scope_uniprot_ids: Collection[str],
    *,
    client: ChemblClient | None = None,
    csv_path: Path = CHEMBL_ACTIVITIES_CSV,
    manifest_path: Path = CHEMBL_MANIFEST,
) -> list[dict[str, str]]:
    """Run the whole ChEMBL fetch, write the activities CSV and a manifest."""
    chembl = client or ChemblClient()
    try:
        targets = find_target_ids(chembl, scope_uniprot_ids)
        rows = fetch_activities(chembl, compounds, targets)
    finally:
        if client is None:
            chembl.close()
    write_activities(rows, csv_path)
    write_manifest(
        manifest_path,
        source="chembl",
        url=CHEMBL_API,
        sha256=sha256_file(csv_path),
        license_note="ChEMBL data are CC BY-SA 3.0 (EMBL-EBI).",
        extra={
            "row_count": len(rows),
            "compound_count": len(compounds),
            "targets": sorted(targets.values()),
        },
    )
    return rows
