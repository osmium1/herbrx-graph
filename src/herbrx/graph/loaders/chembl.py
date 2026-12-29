"""Load INHIBITS / ACTIVATES edges from the ChEMBL activities CSV (see ingest/chembl.py)."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from neo4j import Driver

from herbrx.graph.loaders.bioactivity import aggregate_best_bioactivity, normalize_to_micromolar
from herbrx.graph.loaders.common import (
    batched,
    make_evidence_id,
    merge_evidences,
    skip_missing_source,
    utc_now_iso,
)

CHEMBL_ACTIVITIES_DEFAULT = Path("data/raw/chembl/activities.csv")
NUCLEAR_RECEPTOR_UNIPROTS = frozenset({"O75469", "P35869"})  # NR1I2 (PXR), AHR
INHIBITION_TYPES = {"Ki", "IC50"}
ACTIVATION_TYPES = {"EC50", "AC50"}


def _citation(row: dict[str, str]) -> str:
    if row.get("pmid"):
        return f"PMID:{row['pmid']}"
    if row.get("document_chembl_id"):
        return f"ChEMBL:{row['document_chembl_id']}"
    return f"ChEMBL:activity:{row['activity_id']}"


def parse_chembl_activities(
    path: Path = CHEMBL_ACTIVITIES_DEFAULT,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (inhibits, activates) records; only exact '=' relations with valid units.

    Ki/IC50 against enzymes and transporters become INHIBITS; EC50/AC50 against the nuclear
    receptors (PXR, AHR) become ACTIVATES. Everything else is ignored.
    """
    if skip_missing_source(path, "chembl"):
        return [], []
    inhibits: list[dict[str, Any]] = []
    activates: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if row["standard_relation"].strip() != "=":
                continue
            value_um = normalize_to_micromolar(row["standard_value"], row["standard_units"])
            if value_um is None:
                continue
            kind = row["standard_type"]
            is_nr = row["uniprot_id"] in NUCLEAR_RECEPTOR_UNIPROTS
            if kind in INHIBITION_TYPES and not is_nr:
                target, suffix = inhibits, "_INHIBITION"
            elif kind in ACTIVATION_TYPES and is_nr:
                target, suffix = activates, "_ACTIVATION"
            else:
                continue
            target.append(
                {
                    "inchikey": row["inchikey"],
                    "name": row["compound_name"],
                    "uniprot_id": row["uniprot_id"],
                    "mechanism": f"{kind.upper()}{suffix}",
                    "value_um": value_um,
                    "source": "chembl",
                    "evidence_level": "IN_VITRO",
                    "citation": _citation(row),
                    "structure_match": row.get("match", ""),
                }
            )
    return aggregate_best_bioactivity(inhibits), aggregate_best_bioactivity(activates)


def load_chembl(driver: Driver, path: Path = CHEMBL_ACTIVITIES_DEFAULT) -> dict[str, int]:
    """Idempotently MERGE ChEMBL-derived INHIBITS and ACTIVATES edges."""
    inhibits, activates = parse_chembl_activities(path)
    if not inhibits and not activates:
        return {"INHIBITS": 0, "ACTIVATES": 0}

    now = utc_now_iso()
    evidences: list[dict[str, Any]] = []
    rows_by_type: dict[str, list[dict[str, Any]]] = {"INHIBITS": [], "ACTIVATES": []}
    for rel_type, records in (("INHIBITS", inhibits), ("ACTIVATES", activates)):
        for rec in records:
            ev_id = make_evidence_id(
                "chembl",
                rec["citation"],
                f"{rec['inchikey']}->{rel_type}->{rec['uniprot_id']}:{rec['mechanism']}",
            )
            rows_by_type[rel_type].append(
                {
                    "inchikey": rec["inchikey"],
                    "name": rec["name"],
                    "uniprot_id": rec["uniprot_id"],
                    "mechanism": rec["mechanism"],
                    "value_um": rec["value_um"],
                    "assay_count": rec.get("assay_count", 1),
                    "structure_match": rec["structure_match"],
                    "source": "chembl",
                    "evidence_id": ev_id,
                    "evidence_level": "IN_VITRO",
                    "retrieved_at": now,
                }
            )
            evidences.append(
                {
                    "evidence_id": ev_id,
                    "source": "chembl",
                    "evidence_level": "IN_VITRO",
                    "citation": rec["citation"],
                    "retrieved_at": now,
                }
            )
    merge_evidences(driver, evidences)

    queries = {
        "INHIBITS": """
        UNWIND $rows AS row
        MERGE (c:Phytochemical {inchikey: row.inchikey})
        ON CREATE SET c.name = row.name
        WITH c, row
        MATCH (p:Protein {uniprot_id: row.uniprot_id})
        MERGE (c)-[r:INHIBITS {mechanism: row.mechanism}]->(p)
        SET r.value_um = row.value_um, r.assay_count = row.assay_count,
            r.structure_match = row.structure_match, r.source = row.source,
            r.evidence_id = row.evidence_id, r.evidence_level = row.evidence_level,
            r.retrieved_at = row.retrieved_at
        """,
        "ACTIVATES": """
        UNWIND $rows AS row
        MERGE (c:Phytochemical {inchikey: row.inchikey})
        ON CREATE SET c.name = row.name
        WITH c, row
        MATCH (p:Protein {uniprot_id: row.uniprot_id})
        MERGE (c)-[r:ACTIVATES]->(p)
        SET r.mechanism = row.mechanism, r.ec50_um = row.value_um,
            r.structure_match = row.structure_match, r.source = row.source,
            r.evidence_id = row.evidence_id, r.evidence_level = row.evidence_level,
            r.retrieved_at = row.retrieved_at
        """,
    }
    with driver.session() as session:
        for rel_type, rows in rows_by_type.items():
            for batch in batched(rows):
                session.run(queries[rel_type], rows=batch)
    return {rel: len(rows) for rel, rows in rows_by_type.items()}
