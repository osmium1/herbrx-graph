"""Compound InChIKey canonicalization and Botanical/Food -> Phytochemical CONTAINS loader."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import httpx
import pandas as pd
from neo4j import Driver
from rdkit import Chem
from rdkit.Chem.MolStandardize import rdMolStandardize

from herbrx.graph.loaders.common import (
    batched,
    make_evidence_id,
    merge_evidences,
    read_curated_csv,
    skip_missing_source,
    utc_now_iso,
)

PUBCHEM_BASE = "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name"
PUBCHEM_CACHE_DEFAULT = Path("data/raw/pubchem_inchikey_cache.json")
IMPPAT_DEFAULT = Path("data/raw/imppat/imppat_phytochemicals.csv")
DR_DUKES_DEFAULT = Path("data/raw/dr_dukes/dr_dukes_phytochemicals.csv")
FOODB_DIR_DEFAULT = Path("data/raw/foodb")
KEY_CONSTITUENTS_DEFAULT = Path("data/curated/key_constituents.csv")

_LARGEST_FRAGMENT = rdMolStandardize.LargestFragmentChooser()


def inchikey_from_smiles(smiles: str | None) -> str | None:
    """Canonicalize SMILES to InChIKey via RDKit, stripping salt/counterion fragments."""
    if not smiles or not smiles.strip():
        return None
    mol = Chem.MolFromSmiles(smiles.strip())
    if mol is None:
        return None
    parent = _LARGEST_FRAGMENT.choose(mol)
    return str(Chem.MolToInchiKey(parent))


def resolve_inchikey(
    *,
    smiles: str | None = None,
    inchikey: str | None = None,
    compound_name: str | None = None,
    pubchem_cache: dict[str, str | None] | None = None,
    allow_pubchem: bool = False,
    http_client: httpx.Client | None = None,
) -> str | None:
    """Resolve canonical InChIKey from SMILES (RDKit), explicit InChIKey, or PubChem fallback."""
    if smiles:
        ik = inchikey_from_smiles(smiles)
        if ik:
            return ik
    if inchikey and inchikey.strip():
        return inchikey.strip()
    if not compound_name or not allow_pubchem:
        return None

    key = compound_name.strip().lower()
    if pubchem_cache is not None and key in pubchem_cache:
        return pubchem_cache[key]

    client = http_client or httpx.Client(timeout=10.0)
    try:
        resp = client.get(f"{PUBCHEM_BASE}/{compound_name.strip()}/property/InChIKey/JSON")
        if resp.status_code == 200:
            props = resp.json().get("PropertyTable", {}).get("Properties", [])
            resolved = str(props[0]["InChIKey"]) if props else None
        else:
            resolved = None
    except Exception:
        resolved = None
    finally:
        if http_client is None:
            client.close()

    if pubchem_cache is not None:
        pubchem_cache[key] = resolved
    return resolved


def parse_curated_key_constituents(
    csv_path: Path = KEY_CONSTITUENTS_DEFAULT,
) -> list[dict[str, Any]]:
    """Parse active rows from data/curated/key_constituents.csv."""
    rows: list[dict[str, Any]] = []
    for raw in read_curated_csv(csv_path):
        ik = resolve_inchikey(
            smiles=raw.get("smiles"),
            inchikey=raw.get("inchikey"),
            compound_name=raw.get("phytochemical_name"),
        )
        if not ik:
            continue
        rows.append(
            {
                "source_entity_id": raw["source_entity_id"].strip(),
                "phytochemical_name": raw["phytochemical_name"].strip(),
                "inchikey": ik,
                "smiles": raw.get("smiles", "").strip() or None,
                "target_uniprot_id": raw.get("target_uniprot_id", "").strip() or None,
                "relationship_type": raw.get("relationship_type", "CONTAINS").strip(),
                "mechanism": raw.get("mechanism", "").strip() or None,
                "evidence_level": raw.get("evidence_level", "CURATED_SEED").strip(),
                "citation": raw.get("citation", "").strip() or None,
            }
        )
    return rows


def _parse_botanical_csv(csv_path: Path, source_name: str) -> list[dict[str, Any]]:
    if skip_missing_source(csv_path, source_name):
        return []
    out: list[dict[str, Any]] = []
    with csv_path.open("r", encoding="utf-8") as handle:
        for raw in csv.DictReader(handle):
            botanical = str(raw.get("botanical_name", "")).strip()
            comp = str(raw.get("phytochemical_name", "")).strip()
            if not botanical or not comp:
                continue
            out.append(
                {
                    "entity_name": botanical,
                    "entity_type": "botanical",
                    "phytochemical_name": comp,
                    "smiles": str(raw.get("smiles", "")).strip() or None,
                    "inchikey": str(raw.get("inchikey", "")).strip() or None,
                    "citation": str(raw.get("citation", "")).strip() or source_name,
                    "source": source_name,
                    "evidence_level": "CURATED_DATABASE",
                }
            )
    return out


def parse_foodb_contents(
    foodb_dir: Path = FOODB_DIR_DEFAULT,
    in_scope_food_names: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Parse FooDB Content.csv joined with Food & Compound, filtered to quantified/detected."""
    food_csv = foodb_dir / "Food.csv"
    content_csv = foodb_dir / "Content.csv"
    compound_csv = foodb_dir / "Compound.csv"
    if not (food_csv.exists() and content_csv.exists() and compound_csv.exists()):
        return []

    foods_df = pd.read_csv(food_csv, dtype=str, usecols=["id", "name", "name_scientific"]).fillna(
        ""
    )
    if in_scope_food_names is not None:
        targets = {n.strip().lower() for n in in_scope_food_names}
        foods_df = foods_df[
            foods_df["name"].str.lower().isin(targets)
            | foods_df["name_scientific"].str.lower().isin(targets)
        ]
    if foods_df.empty:
        return []

    food_name_by_id = {
        str(r["id"]): (str(r["name_scientific"]) or str(r["name"])) for _, r in foods_df.iterrows()
    }
    target_food_ids = set(food_name_by_id.keys())

    comp_df = pd.read_csv(
        compound_csv, dtype=str, usecols=["id", "name", "moldb_smiles", "moldb_inchikey"]
    ).fillna("")
    comp_by_id = {
        str(r["id"]): {
            "name": str(r["name"]),
            "smiles": str(r["moldb_smiles"]) or None,
            "inchikey": str(r["moldb_inchikey"]) or None,
        }
        for _, r in comp_df.iterrows()
    }

    records: list[dict[str, Any]] = []
    for chunk in pd.read_csv(
        content_csv,
        dtype=str,
        usecols=["source_id", "source_type", "food_id", "preparation_type", "citation"],
        chunksize=50000,
    ):
        chunk = chunk.fillna("")
        mask = (
            (chunk["source_type"] == "Compound")
            & chunk["food_id"].isin(target_food_ids)
            & chunk["preparation_type"].str.lower().isin({"quantified", "detected"})
        )
        for _, row in chunk[mask].iterrows():
            comp = comp_by_id.get(str(row["source_id"]))
            if not comp:
                continue
            records.append(
                {
                    "entity_name": food_name_by_id[str(row["food_id"])],
                    "entity_type": "food",
                    "phytochemical_name": comp["name"],
                    "smiles": comp["smiles"],
                    "inchikey": comp["inchikey"],
                    "citation": str(row["citation"]) or "FooDB",
                    "source": "foodb",
                    "evidence_level": "CURATED_DATABASE",
                }
            )
    return records


def load_composition(
    driver: Driver,
    *,
    allowed_inchikeys: set[str] | None = None,
    key_constituents_path: Path = KEY_CONSTITUENTS_DEFAULT,
    imppat_path: Path = IMPPAT_DEFAULT,
    dr_dukes_path: Path = DR_DUKES_DEFAULT,
    foodb_dir: Path = FOODB_DIR_DEFAULT,
    pubchem_cache_path: Path = PUBCHEM_CACHE_DEFAULT,
    allow_pubchem: bool = False,
) -> dict[str, int]:
    """Load Phytochemical nodes and CONTAINS edges into Neo4j."""
    cache: dict[str, str | None] = {}
    if pubchem_cache_path.exists():
        loaded = json.loads(pubchem_cache_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            cache = loaded

    curated = parse_curated_key_constituents(key_constituents_path)
    keep_keys = set(allowed_inchikeys or set()) | {r["inchikey"] for r in curated}

    raw_records: list[dict[str, Any]] = []
    raw_records.extend(_parse_botanical_csv(imppat_path, "imppat"))
    raw_records.extend(_parse_botanical_csv(dr_dukes_path, "dr_dukes"))

    # Load Food.csv only for foods in Neo4j if FooDB exists
    with driver.session() as session:
        food_rows = session.run("MATCH (f:Food) RETURN f.name AS name").data()
    in_scope_foods = {str(r["name"]) for r in food_rows}
    if in_scope_foods:
        raw_records.extend(parse_foodb_contents(foodb_dir, in_scope_food_names=in_scope_foods))

    now = utc_now_iso()
    phyto_nodes: dict[str, dict[str, Any]] = {}
    contains_by_id: list[dict[str, Any]] = []
    contains_by_name: list[dict[str, Any]] = []
    evidences: list[dict[str, Any]] = []

    for row in curated:
        ik = row["inchikey"]
        phyto_nodes[ik] = {
            "inchikey": ik,
            "name": row["phytochemical_name"],
            "smiles": row["smiles"],
        }
        ev_id = make_evidence_id(
            "curated_seed", row["citation"], f"{row['source_entity_id']}->{ik}"
        )
        contains_by_id.append(
            {
                "entity_id": row["source_entity_id"],
                "inchikey": ik,
                "source": "curated_seed",
                "evidence_id": ev_id,
                "evidence_level": row["evidence_level"],
                "retrieved_at": now,
            }
        )
        evidences.append(
            {
                "evidence_id": ev_id,
                "source": "curated_seed",
                "evidence_level": row["evidence_level"],
                "citation": row["citation"] or "curated_seed",
                "retrieved_at": now,
            }
        )

    for rec in raw_records:
        ik = resolve_inchikey(
            smiles=rec.get("smiles"),
            inchikey=rec.get("inchikey"),
            compound_name=rec.get("phytochemical_name"),
            pubchem_cache=cache,
            allow_pubchem=allow_pubchem,
        )
        if not ik or (keep_keys and ik not in keep_keys):
            continue
        phyto_nodes.setdefault(
            ik,
            {"inchikey": ik, "name": rec["phytochemical_name"], "smiles": rec.get("smiles")},
        )
        ev_id = make_evidence_id(rec["source"], rec["citation"], f"{rec['entity_name']}->{ik}")
        contains_by_name.append(
            {
                "entity_name": rec["entity_name"].lower(),
                "inchikey": ik,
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
                "citation": rec["citation"],
                "retrieved_at": now,
            }
        )

    if allow_pubchem and cache:
        pubchem_cache_path.parent.mkdir(parents=True, exist_ok=True)
        pubchem_cache_path.write_text(
            json.dumps(cache, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )

    merge_evidences(driver, evidences)
    with driver.session() as session:
        if phyto_nodes:
            for batch in batched(list(phyto_nodes.values())):
                session.run(
                    """
                    UNWIND $rows AS row
                    MERGE (p:Phytochemical {inchikey: row.inchikey})
                    SET p.name = coalesce(p.name, row.name),
                        p.smiles = coalesce(p.smiles, row.smiles)
                    """,
                    rows=batch,
                )
        if contains_by_id:
            for batch in batched(contains_by_id):
                session.run(
                    """
                    UNWIND $rows AS row
                    MATCH (s {entity_id: row.entity_id})
                    WHERE s:Botanical OR s:Food
                    MATCH (p:Phytochemical {inchikey: row.inchikey})
                    MERGE (s)-[r:CONTAINS]->(p)
                    SET r.source = row.source,
                        r.evidence_id = row.evidence_id,
                        r.evidence_level = row.evidence_level,
                        r.retrieved_at = row.retrieved_at
                    """,
                    rows=batch,
                )
        if contains_by_name:
            for batch in batched(contains_by_name):
                session.run(
                    """
                    UNWIND $rows AS row
                    MATCH (s)
                    WHERE (s:Botanical OR s:Food) AND toLower(s.name) = row.entity_name
                    MATCH (p:Phytochemical {inchikey: row.inchikey})
                    MERGE (s)-[r:CONTAINS]->(p)
                    SET r.source = row.source,
                        r.evidence_id = row.evidence_id,
                        r.evidence_level = row.evidence_level,
                        r.retrieved_at = row.retrieved_at
                    """,
                    rows=batch,
                )

    return {
        "Phytochemical": len(phyto_nodes),
        "CONTAINS": len(contains_by_id) + len(contains_by_name),
    }
