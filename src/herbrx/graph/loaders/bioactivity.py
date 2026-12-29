"""Load INHIBITS bioactivity edges from BindingDB, ChEMBL, and curated seeds."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from neo4j import Driver

from herbrx.graph.loaders.common import (
    batched,
    make_evidence_id,
    merge_evidences,
    skip_missing_source,
    utc_now_iso,
)
from herbrx.graph.loaders.composition import (
    KEY_CONSTITUENTS_DEFAULT,
    inchikey_from_smiles,
    parse_curated_key_constituents,
)

BINDINGDB_DEFAULT = Path("data/raw/bindingdb/BindingDB_All.tsv")


def normalize_to_micromolar(value: float | str | None, units: str | None) -> float | None:
    """Convert Ki/IC50/EC50 value to micromolar (µM), returning None if invalid."""
    if value is None or units is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num <= 0:
        return None

    u = units.strip()
    if u == "nM":
        return num / 1000.0
    if u in {"uM", "µM", "μM"}:
        return num
    if u == "mM":
        return num * 1000.0
    if u == "M":
        return num * 1_000_000.0
    return None


def is_valid_bioactivity_assay(
    *,
    relation: str | None,
    value: float | str | None,
    units: str | None,
    organism: str | None,
) -> bool:
    """Return True only for human targets with valid units and non-'>' relations."""
    if not organism or "homo sapiens" not in organism.strip().lower():
        return False
    rel = (relation or "=").strip()
    if rel.startswith(">"):
        return False
    return normalize_to_micromolar(value, units) is not None


def aggregate_best_bioactivity(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep lowest (µM) value per (inchikey, uniprot_id, mechanism) with assay_count."""
    grouped: dict[tuple[str, str, str], dict[str, Any]] = {}
    for rec in records:
        key = (
            str(rec["inchikey"]),
            str(rec["uniprot_id"]),
            str(rec.get("mechanism", "INHIBITION")),
        )
        val_um = rec.get("value_um")
        existing = grouped.get(key)
        if existing is None:
            grouped[key] = {**rec, "assay_count": 1}
        else:
            existing["assay_count"] += 1
            if val_um is not None and (
                existing.get("value_um") is None or float(val_um) < float(existing["value_um"])
            ):
                existing["value_um"] = val_um
                existing["citation"] = rec.get("citation") or existing.get("citation")
    return list(grouped.values())


def parse_bindingdb_tsv(
    tsv_path: Path = BINDINGDB_DEFAULT,
    scope_uniprot_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Parse BindingDB TSV for human scope targets, normalizing Ki/IC50 to µM."""
    if skip_missing_source(tsv_path, "bindingdb"):
        return []

    raw_records: list[dict[str, Any]] = []
    with tsv_path.open("r", encoding="utf-8", errors="replace") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        for row in reader:
            uniprot = str(
                row.get("UniProt (SwissProt) Primary ID of Target Chain")
                or row.get("UniProt (SwissProt) Primary ID of Target Chain 1")
                or ""
            ).strip()
            if not uniprot or (scope_uniprot_ids and uniprot not in scope_uniprot_ids):
                continue
            organism = str(row.get("Target Source Organism According to Curator or DataSource", ""))
            smiles = str(row.get("Ligand SMILES", "")).strip()
            ik = str(row.get("Ligand InChI Key", "")).strip() or inchikey_from_smiles(smiles)
            if not ik:
                continue

            for metric_col in ("Ki (nM)", "IC50 (nM)"):
                raw_val = str(row.get(metric_col, "")).strip()
                if not raw_val:
                    continue
                relation = ">" if raw_val.startswith(">") else "="
                clean_val = raw_val.lstrip("=<>~ ")
                if not is_valid_bioactivity_assay(
                    relation=relation, value=clean_val, units="nM", organism=organism
                ):
                    continue
                val_um = normalize_to_micromolar(clean_val, "nM")
                raw_records.append(
                    {
                        "inchikey": ik,
                        "name": str(row.get("BindingDB Ligand Name", "")).strip() or ik,
                        "smiles": smiles or None,
                        "uniprot_id": uniprot,
                        "mechanism": metric_col.split()[0].upper() + "_INHIBITION",
                        "value_um": val_um,
                        "source": "bindingdb",
                        "evidence_level": "IN_VITRO",
                        "citation": str(row.get("PMID", "")).strip() or "BindingDB",
                    }
                )
    return aggregate_best_bioactivity(raw_records)


def load_bioactivity(
    driver: Driver,
    *,
    scope_uniprot_ids: set[str] | None = None,
    bindingdb_path: Path = BINDINGDB_DEFAULT,
    key_constituents_path: Path = KEY_CONSTITUENTS_DEFAULT,
) -> int:
    """Load INHIBITS edges into Neo4j from BindingDB and curated key_constituents."""
    records = parse_bindingdb_tsv(bindingdb_path, scope_uniprot_ids=scope_uniprot_ids)
    for item in parse_curated_key_constituents(key_constituents_path):
        if item["relationship_type"] == "INHIBITS" and item["target_uniprot_id"]:
            records.append(
                {
                    "inchikey": item["inchikey"],
                    "name": item["phytochemical_name"],
                    "smiles": item["smiles"],
                    "uniprot_id": item["target_uniprot_id"],
                    "mechanism": item["mechanism"] or "INHIBITION",
                    "value_um": None,
                    "assay_count": 1,
                    "source": "curated_seed",
                    "evidence_level": item["evidence_level"],
                    "citation": item["citation"] or "curated_seed",
                }
            )

    if not records:
        return 0

    now = utc_now_iso()
    evidences: list[dict[str, Any]] = []
    rel_rows: list[dict[str, Any]] = []
    for rec in records:
        ev_id = make_evidence_id(
            rec["source"],
            rec.get("citation"),
            f"{rec['inchikey']}->{rec['uniprot_id']}:{rec['mechanism']}",
        )
        rel_rows.append(
            {
                "inchikey": rec["inchikey"],
                "name": rec["name"],
                "smiles": rec.get("smiles"),
                "uniprot_id": rec["uniprot_id"],
                "mechanism": rec["mechanism"],
                "value_um": rec.get("value_um"),
                "assay_count": rec.get("assay_count", 1),
                "source": rec["source"],
                "evidence_id": ev_id,
                "evidence_level": rec["evidence_level"],
                "retrieved_at": now,
            }
        )
        evidences.append(
            {
                "evidence_id": ev_id,
                "source": rec["source"],
                "evidence_level": rec["evidence_level"],
                "citation": rec.get("citation") or rec["source"],
                "retrieved_at": now,
            }
        )

    merge_evidences(driver, evidences)
    query = """
    UNWIND $rows AS row
    MERGE (c:Phytochemical {inchikey: row.inchikey})
    ON CREATE SET c.name = row.name, c.smiles = row.smiles
    WITH c, row
    MATCH (p:Protein {uniprot_id: row.uniprot_id})
    MERGE (c)-[r:INHIBITS {mechanism: row.mechanism}]->(p)
    SET r.value_um = row.value_um,
        r.assay_count = row.assay_count,
        r.source = row.source,
        r.evidence_id = row.evidence_id,
        r.evidence_level = row.evidence_level,
        r.retrieved_at = row.retrieved_at
    """
    with driver.session() as session:
        for batch in batched(rel_rows):
            session.run(query, rows=batch)
    return len(rel_rows)
