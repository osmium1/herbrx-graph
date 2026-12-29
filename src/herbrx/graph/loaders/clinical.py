"""Load INTERACTS_WITH and ASSOCIATED_WITH edges with holdout support."""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

import yaml
from neo4j import Driver

from herbrx.graph.loaders.common import (
    batched,
    make_evidence_id,
    merge_evidences,
    read_curated_csv,
    utc_now_iso,
)

CLINICAL_INTERACTIONS_DEFAULT = Path("data/curated/clinical_interactions.csv")
CLINICAL_EXTRACTED_DEFAULT = Path("data/curated/clinical_interactions_extracted.csv")
HOLDOUT_DEFAULT = Path("configs/holdout.yaml")


def load_holdout_keys(holdout_path: Path = HOLDOUT_DEFAULT) -> set[tuple[str, str]]:
    """Load holdout (source_entity_id, target_entity_id) pairs from YAML."""
    if not holdout_path.exists():
        return set()
    data = yaml.safe_load(holdout_path.read_text(encoding="utf-8")) or {}
    keys: set[tuple[str, str]] = set()
    for item in data.get("holdout_edges", []) or []:
        src = str(item.get("source_entity_id", "")).strip()
        tgt = str(item.get("target_entity_id", "")).strip()
        if src and tgt:
            keys.add((src, tgt))
    return keys


def sample_holdout_edges(
    clinical_path: Path = CLINICAL_INTERACTIONS_DEFAULT,
    output_path: Path = HOLDOUT_DEFAULT,
    frac: float = 0.3,
    seed: int = 42,
) -> list[dict[str, str]]:
    """Sample a fraction of INTERACTS_WITH edges from clinical_interactions.csv."""
    rows = [
        r
        for r in read_curated_csv(clinical_path)
        if r.get("relationship_type", "INTERACTS_WITH").strip() == "INTERACTS_WITH"
    ]
    rng = random.Random(seed)
    n_sample = round(len(rows) * frac) if rows else 0
    if rows and frac > 0 and n_sample == 0:
        n_sample = 1
    sampled = rng.sample(rows, min(n_sample, len(rows))) if n_sample > 0 else []
    payload = [
        {
            "source_entity_id": r["source_entity_id"].strip(),
            "target_entity_id": r["target_entity_id"].strip(),
        }
        for r in sampled
    ]
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        yaml.safe_dump({"holdout_edges": payload}, sort_keys=False),
        encoding="utf-8",
    )
    return payload


def remove_holdout_edges(driver: Driver, holdout_keys: set[tuple[str, str]]) -> int:
    """Delete any existing INTERACTS_WITH edges matching holdout_keys."""
    if not holdout_keys:
        return 0
    rows = [{"source_entity_id": s, "target_entity_id": t} for s, t in sorted(holdout_keys)]
    query = """
    UNWIND $rows AS row
    MATCH (a {entity_id: row.source_entity_id})
          -[r:INTERACTS_WITH]->(b {entity_id: row.target_entity_id})
    DELETE r
    RETURN count(r) AS deleted
    """
    deleted = 0
    with driver.session() as session:
        for batch in batched(rows):
            rec = session.run(query, rows=batch).single()
            if rec:
                deleted += int(rec["deleted"])
    return deleted


def load_clinical_interactions(
    driver: Driver,
    *,
    clinical_path: Path = CLINICAL_INTERACTIONS_DEFAULT,
    holdout_keys: set[tuple[str, str]] | None = None,
    extracted_path: Path = CLINICAL_EXTRACTED_DEFAULT,
) -> dict[str, int]:
    """Load INTERACTS_WITH and ASSOCIATED_WITH edges, excluding holdout_keys.

    Rows from ``extracted_path`` (label-extracted interactions) are merged in; a curated row for
    the same (source, relationship, target) wins. Extracted rows keep their own ``source`` and
    ``evidence_id`` columns.
    """
    holdout = holdout_keys or set()
    if holdout:
        remove_holdout_edges(driver, holdout)

    rows = read_curated_csv(clinical_path)
    curated_keys = {
        (
            r["source_entity_id"].strip(),
            r.get("relationship_type", "INTERACTS_WITH").strip(),
            r["target_entity_id"].strip(),
        )
        for r in rows
    }
    for extra in read_curated_csv(extracted_path):
        key = (
            extra["source_entity_id"].strip(),
            extra.get("relationship_type", "INTERACTS_WITH").strip(),
            extra["target_entity_id"].strip(),
        )
        if key not in curated_keys:
            rows.append(extra)
    if not rows:
        return {"INTERACTS_WITH": 0, "ASSOCIATED_WITH": 0}

    now = utc_now_iso()
    interacts_rows: list[dict[str, Any]] = []
    associated_rows: list[dict[str, Any]] = []
    evidences: list[dict[str, Any]] = []

    for raw in rows:
        src = raw["source_entity_id"].strip()
        tgt = raw["target_entity_id"].strip()
        rel_type = raw.get("relationship_type", "INTERACTS_WITH").strip()
        if rel_type == "INTERACTS_WITH" and (src, tgt) in holdout:
            continue

        source_name = (raw.get("source") or "").strip() or "curated_clinical"
        citation = raw.get("citation", "").strip() or source_name
        ev_level = raw.get("evidence_level", "CLINICAL_PK").strip()
        ev_id = (raw.get("evidence_id") or "").strip() or make_evidence_id(
            source_name, citation, f"{src}->{rel_type}->{tgt}"
        )

        payload = {
            "source_entity_id": src,
            "target_entity_id": tgt,
            "severity_hint": raw.get("severity_hint", "").strip() or None,
            "mechanism_summary": raw.get("mechanism_summary", "").strip() or None,
            "source": source_name,
            "evidence_id": ev_id,
            "evidence_level": ev_level,
            "retrieved_at": now,
        }
        evidences.append(
            {
                "evidence_id": ev_id,
                "source": source_name,
                "evidence_level": ev_level,
                "citation": citation,
                "retrieved_at": now,
            }
        )
        if rel_type == "ASSOCIATED_WITH":
            associated_rows.append(payload)
        else:
            interacts_rows.append(payload)

    merge_evidences(driver, evidences)
    with driver.session() as session:
        if interacts_rows:
            for batch in batched(interacts_rows):
                session.run(
                    """
                    UNWIND $rows AS row
                    MATCH (a {entity_id: row.source_entity_id})
                    MATCH (b {entity_id: row.target_entity_id})
                    MERGE (a)-[r:INTERACTS_WITH]->(b)
                    SET r.severity_hint = row.severity_hint,
                        r.mechanism_summary = row.mechanism_summary,
                        r.source = row.source,
                        r.evidence_id = row.evidence_id,
                        r.evidence_level = row.evidence_level,
                        r.retrieved_at = row.retrieved_at
                    """,
                    rows=batch,
                )
        if associated_rows:
            for batch in batched(associated_rows):
                session.run(
                    """
                    UNWIND $rows AS row
                    MATCH (a {entity_id: row.source_entity_id})
                    MATCH (b {entity_id: row.target_entity_id})
                    MERGE (a)-[r:ASSOCIATED_WITH]->(b)
                    SET r.severity_hint = row.severity_hint,
                        r.mechanism_summary = row.mechanism_summary,
                        r.source = row.source,
                        r.evidence_id = row.evidence_id,
                        r.evidence_level = row.evidence_level,
                        r.retrieved_at = row.retrieved_at
                    """,
                    rows=batch,
                )

    return {
        "INTERACTS_WITH": len(interacts_rows),
        "ASSOCIATED_WITH": len(associated_rows),
    }
