"""Load ACTIVATES (compound -> NR) and UPREGULATES (NR -> Protein) edges."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from neo4j import Driver

from herbrx.graph.loaders.common import (
    batched,
    make_evidence_id,
    merge_evidences,
    read_curated_csv,
    utc_now_iso,
)
from herbrx.graph.loaders.composition import (
    KEY_CONSTITUENTS_DEFAULT,
    parse_curated_key_constituents,
)

NR_REGULATION_DEFAULT = Path("data/curated/nr_regulation.csv")


def load_nuclear_receptors(
    driver: Driver,
    *,
    key_constituents_path: Path = KEY_CONSTITUENTS_DEFAULT,
    nr_regulation_path: Path = NR_REGULATION_DEFAULT,
) -> dict[str, int]:
    """Load ACTIVATES and UPREGULATES edges into Neo4j."""
    now = utc_now_iso()
    evidences: list[dict[str, Any]] = []
    activates_rows: list[dict[str, Any]] = []
    upregulates_rows: list[dict[str, Any]] = []

    for item in parse_curated_key_constituents(key_constituents_path):
        if item["relationship_type"] == "ACTIVATES" and item["target_uniprot_id"]:
            ev_id = make_evidence_id(
                "curated_seed",
                item["citation"],
                f"{item['inchikey']}->ACTIVATES->{item['target_uniprot_id']}",
            )
            activates_rows.append(
                {
                    "inchikey": item["inchikey"],
                    "name": item["phytochemical_name"],
                    "smiles": item["smiles"],
                    "uniprot_id": item["target_uniprot_id"],
                    "mechanism": item["mechanism"] or "NR_AGONIST",
                    "ec50_um": None,
                    "source": "curated_seed",
                    "evidence_id": ev_id,
                    "evidence_level": item["evidence_level"],
                    "retrieved_at": now,
                }
            )
            evidences.append(
                {
                    "evidence_id": ev_id,
                    "source": "curated_seed",
                    "evidence_level": item["evidence_level"],
                    "citation": item["citation"] or "curated_seed",
                    "retrieved_at": now,
                }
            )

    for raw in read_curated_csv(nr_regulation_path):
        nr_uid = raw["nr_uniprot_id"].strip()
        target_uid = raw["target_uniprot_id"].strip()
        ev_level = raw.get("evidence_level", "CURATED_SEED").strip()
        citation = raw.get("citation", "").strip() or "curated_seed"
        ev_id = make_evidence_id("curated_nr_regulation", citation, f"{nr_uid}->{target_uid}")
        upregulates_rows.append(
            {
                "nr_uniprot_id": nr_uid,
                "target_uniprot_id": target_uid,
                "source": "curated_nr_regulation",
                "evidence_id": ev_id,
                "evidence_level": ev_level,
                "retrieved_at": now,
            }
        )
        evidences.append(
            {
                "evidence_id": ev_id,
                "source": "curated_nr_regulation",
                "evidence_level": ev_level,
                "citation": citation,
                "retrieved_at": now,
            }
        )

    merge_evidences(driver, evidences)
    with driver.session() as session:
        if activates_rows:
            for batch in batched(activates_rows):
                session.run(
                    """
                    UNWIND $rows AS row
                    MERGE (c:Phytochemical {inchikey: row.inchikey})
                    ON CREATE SET c.name = row.name, c.smiles = row.smiles
                    WITH c, row
                    MATCH (nr:Protein {uniprot_id: row.uniprot_id})
                    MERGE (c)-[r:ACTIVATES]->(nr)
                    SET r.mechanism = row.mechanism,
                        r.ec50_um = row.ec50_um,
                        r.source = row.source,
                        r.evidence_id = row.evidence_id,
                        r.evidence_level = row.evidence_level,
                        r.retrieved_at = row.retrieved_at
                    """,
                    rows=batch,
                )
        if upregulates_rows:
            for batch in batched(upregulates_rows):
                session.run(
                    """
                    UNWIND $rows AS row
                    MATCH (nr:Protein {uniprot_id: row.nr_uniprot_id})
                    MATCH (t:Protein {uniprot_id: row.target_uniprot_id})
                    MERGE (nr)-[r:UPREGULATES]->(t)
                    SET r.source = row.source,
                        r.evidence_id = row.evidence_id,
                        r.evidence_level = row.evidence_level,
                        r.retrieved_at = row.retrieved_at
                    """,
                    rows=batch,
                )

    return {"ACTIVATES": len(activates_rows), "UPREGULATES": len(upregulates_rows)}
