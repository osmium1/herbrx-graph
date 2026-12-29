"""Load SUBSTRATE_OF edges from FDA CYP/transporter substrate CSV tables."""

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

FDA_SUBSTRATES_DEFAULT = Path("data/raw/fda_tables/fda_substrates.csv")


def parse_fda_substrates_csv(csv_path: Path = FDA_SUBSTRATES_DEFAULT) -> list[dict[str, Any]]:
    """Parse FDA substrate CSV (drug_name, protein_symbol, role, fm, citation)."""
    if skip_missing_source(csv_path, "fda_ddi_table", optional=False):
        return []
    rows: list[dict[str, Any]] = []
    with csv_path.open("r", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for raw in reader:
            drug_name = str(raw.get("drug_name", "")).strip()
            protein_symbol = str(raw.get("protein_symbol", "")).strip()
            if not drug_name or not protein_symbol:
                continue
            role_raw = str(raw.get("role", "")).strip().lower()
            if role_raw in {"sensitive", "moderate sensitive", "major"}:
                role = "major"
            elif role_raw in {"minor", "other"}:
                role = "minor"
            else:
                role = role_raw or "minor"

            fm_raw = str(raw.get("fm", "")).strip()
            fm_val = float(fm_raw) if fm_raw else None
            citation = str(raw.get("citation", "")).strip() or "FDA DDI Table"
            rows.append(
                {
                    "drug_name": drug_name,
                    "protein_symbol": protein_symbol,
                    "role": role,
                    "fm": fm_val,
                    "citation": citation,
                }
            )
    return rows


def load_substrates(
    driver: Driver,
    csv_path: Path = FDA_SUBSTRATES_DEFAULT,
) -> int:
    """Load SUBSTRATE_OF edges from FDA substrate CSV into Neo4j."""
    parsed = parse_fda_substrates_csv(csv_path)
    if not parsed:
        return 0

    now = utc_now_iso()
    rel_rows: list[dict[str, Any]] = []
    evidences: list[dict[str, Any]] = []
    for item in parsed:
        ev_id = make_evidence_id(
            "fda_ddi_table",
            item["citation"],
            f"{item['drug_name']}->{item['protein_symbol']}",
        )
        rel_rows.append(
            {
                "drug_name": item["drug_name"].lower(),
                "protein_symbol": item["protein_symbol"].upper(),
                "role": item["role"],
                "fm": item["fm"],
                "source": "fda_ddi_table",
                "evidence_id": ev_id,
                "evidence_level": "CURATED_AUTHORITATIVE",
                "retrieved_at": now,
            }
        )
        evidences.append(
            {
                "evidence_id": ev_id,
                "source": "fda_ddi_table",
                "evidence_level": "CURATED_AUTHORITATIVE",
                "citation": item["citation"],
                "retrieved_at": now,
            }
        )

    merge_evidences(driver, evidences)
    query = """
    UNWIND $rows AS row
    MATCH (d:Drug) WHERE toLower(d.name) = row.drug_name
    MATCH (p:Protein) WHERE toUpper(p.symbol) = row.protein_symbol
    MERGE (d)-[r:SUBSTRATE_OF]->(p)
    SET r.role = row.role,
        r.fm = row.fm,
        r.source = row.source,
        r.evidence_id = row.evidence_id,
        r.evidence_level = row.evidence_level,
        r.retrieved_at = row.retrieved_at
    """
    with driver.session() as session:
        for batch in batched(rel_rows):
            session.run(query, rows=batch)
    return len(rel_rows)
