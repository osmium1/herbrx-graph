"""Load canonical entities and BELONGS_TO drug-class edges into Neo4j."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd
from neo4j import Driver

from herbrx.graph.loaders.common import batched, make_evidence_id, merge_evidences, utc_now_iso

_LABEL_AND_ID_KEY: dict[str, tuple[str, str]] = {
    "drug": ("Drug", "drug_id"),
    "drug_class": ("DrugClass", "class_id"),
    "botanical": ("Botanical", "botanical_id"),
    "food": ("Food", "food_id"),
    "supplement": ("Supplement", "supplement_id"),
    "protein": ("Protein", "uniprot_id"),
    "product": ("Product", "dsld_id"),
}


def load_entities(
    driver: Driver,
    entities_path: Path = Path("data/processed/entities.parquet"),
    synonyms_path: Path = Path("data/processed/synonyms.parquet"),
) -> dict[str, int]:
    """Load Drug, DrugClass, Botanical, Food, Supplement, Protein, Product, and BELONGS_TO."""
    if not entities_path.exists():
        raise FileNotFoundError(
            f"Entities file not found at {entities_path}. Run `herbrx build-entities` first."
        )

    entities_df = pd.read_parquet(entities_path)
    syn_map: dict[str, list[str]] = {}
    if synonyms_path.exists():
        syn_df = pd.read_parquet(synonyms_path)
        for eid, grp in syn_df.groupby("entity_id"):
            syn_map[str(eid)] = sorted({str(s) for s in grp["synonym_norm"]})

    by_type: dict[str, list[dict[str, Any]]] = {k: [] for k in _LABEL_AND_ID_KEY}
    drug_classes: list[tuple[str, list[str]]] = []
    drugs_with_atc: list[tuple[str, list[str]]] = []

    for _, row in entities_df.iterrows():
        eid = str(row["entity_id"])
        etype = str(row["entity_type"])
        cname = str(row["canonical_name"])
        ids = json.loads(str(row["ids"])) if row.get("ids") else {}
        if etype not in _LABEL_AND_ID_KEY:
            continue

        _, id_key = _LABEL_AND_ID_KEY[etype]
        node_props: dict[str, Any] = {
            id_key: str(ids["uniprot_id"]) if etype == "protein" and ids.get("uniprot_id") else eid,
            "entity_id": eid,
            "name": cname,
            "synonyms": syn_map.get(eid, []),
        }
        if etype == "drug":
            node_props["rxcui"] = ids.get("rxcui")
            node_props["is_nti"] = bool(ids.get("is_nti", False))
            node_props["atc_codes"] = ids.get("atc_codes", [])
            drugs_with_atc.append((eid, [str(c) for c in ids.get("atc_codes", [])]))
        elif etype == "drug_class":
            prefixes = [str(p) for p in ids.get("atc_prefixes", [])]
            node_props["atc_prefixes"] = prefixes
            drug_classes.append((eid, prefixes))
        elif etype in {"botanical", "food"}:
            node_props["ncbi_tax_id"] = ids.get("ncbi_tax_id")
            if ids.get("foodb_id"):
                node_props["foodb_id"] = ids.get("foodb_id")
            if ids.get("foodb_public_id"):
                node_props["foodb_public_id"] = ids.get("foodb_public_id")
        elif etype == "protein":
            node_props["symbol"] = cname
            node_props["hgnc_symbol"] = ids.get("hgnc_symbol", cname)

        by_type[etype].append(node_props)

    counts: dict[str, int] = {}
    with driver.session() as session:
        for etype, rows in by_type.items():
            if not rows:
                continue
            label, id_key = _LABEL_AND_ID_KEY[etype]
            cypher = f"""
            UNWIND $rows AS row
            MERGE (n:{label} {{{id_key}: row.{id_key}}})
            SET n += row
            """
            for batch in batched(rows):
                session.run(cypher, rows=batch)
            counts[label] = len(rows)

    # Build BELONGS_TO edges from Drug.atc_codes matching DrugClass.atc_prefixes
    now = utc_now_iso()
    belongs_rows: list[dict[str, Any]] = []
    evidences: list[dict[str, Any]] = []
    for drug_id, atc_codes in drugs_with_atc:
        for class_id, prefixes in drug_classes:
            if any(code.startswith(pref) for code in atc_codes for pref in prefixes):
                ev_id = make_evidence_id("rxclass", "ATC", f"{drug_id}->{class_id}")
                belongs_rows.append(
                    {
                        "drug_id": drug_id,
                        "class_id": class_id,
                        "source": "rxclass",
                        "evidence_id": ev_id,
                        "evidence_level": "CURATED_AUTHORITATIVE",
                        "retrieved_at": now,
                    }
                )
                evidences.append(
                    {
                        "evidence_id": ev_id,
                        "source": "rxclass",
                        "evidence_level": "CURATED_AUTHORITATIVE",
                        "citation": "WHO ATC / NLM RxClass",
                        "retrieved_at": now,
                    }
                )

    merge_evidences(driver, evidences)
    if belongs_rows:
        cypher_rel = """
        UNWIND $rows AS row
        MATCH (d:Drug {drug_id: row.drug_id})
        MATCH (c:DrugClass {class_id: row.class_id})
        MERGE (d)-[r:BELONGS_TO]->(c)
        SET r.source = row.source,
            r.evidence_id = row.evidence_id,
            r.evidence_level = row.evidence_level,
            r.retrieved_at = row.retrieved_at
        """
        with driver.session() as session:
            for batch in batched(belongs_rows):
                session.run(cypher_rel, rows=batch)
    counts["BELONGS_TO"] = len(belongs_rows)
    return counts
