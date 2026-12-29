"""Build data/raw/corpus/*.jsonl from NCCIH, DailyMed, PMC Open Access and (optionally) CAERS."""

from __future__ import annotations

import logging
from collections.abc import Collection
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

from herbrx.ingest.caers import CAERSIngestor
from herbrx.ingest.dailymed import DailyMedIngestor
from herbrx.ingest.documents import RawDocument
from herbrx.ingest.nccih import NCCIHIngestor
from herbrx.ingest.pmc_oa import PMCOAIngestor

logger = logging.getLogger(__name__)

CORPUS_DIR = Path("data/raw/corpus")
ALL_SOURCES = ("nccih", "dailymed", "pmc_oa", "caers")
AGENT_TYPES = ("botanical", "food", "supplement")


def load_entity_lists(
    entities_path: Path = Path("data/processed/entities.parquet"),
    scope_path: Path = Path("configs/scope.yaml"),
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """(agents, drugs) as [{entity_id, name, common_name}] from the catalog and scope.yaml."""
    scope: dict[str, Any] = yaml.safe_load(scope_path.read_text(encoding="utf-8")) or {}
    common: dict[str, str] = {}
    for section in ("botanicals", "foods", "supplements"):
        for item in scope.get(section, []):
            common[str(item["name"]).lower()] = str(item.get("common_name") or item["name"])
    ents = pd.read_parquet(entities_path)
    agents: list[dict[str, str]] = []
    drugs: list[dict[str, str]] = []
    for row in ents.itertuples():
        name = str(row.canonical_name)
        if row.entity_type in AGENT_TYPES:
            agents.append(
                {
                    "entity_id": str(row.entity_id),
                    "name": name,
                    "common_name": common.get(name.lower(), name),
                }
            )
        elif row.entity_type == "drug":
            drugs.append({"entity_id": str(row.entity_id), "name": name})
    return agents, drugs


def ingest_corpus(
    sources: Collection[str] = ALL_SOURCES,
    *,
    corpus_dir: Path = CORPUS_DIR,
    exclude_pmids: Collection[int] = (),
    max_pmc_per_entity: int = 15,
    limit: int | None = None,
    entities_path: Path = Path("data/processed/entities.parquet"),
    scope_path: Path = Path("configs/scope.yaml"),
) -> dict[str, int]:
    """Fetch the requested sources; returns {source: document_count}. CAERS failures are skipped."""
    agents, drugs = load_entity_lists(entities_path, scope_path)
    counts: dict[str, int] = {}
    if "nccih" in sources:
        with NCCIHIngestor(output_path=corpus_dir / "nccih.jsonl") as nccih:
            counts["nccih"] = len(nccih.ingest_botanicals(agents, limit=limit))
    if "dailymed" in sources:
        with DailyMedIngestor(output_path=corpus_dir / "dailymed.jsonl") as dailymed:
            counts["dailymed"] = len(dailymed.ingest_drugs(drugs, limit=limit))
    if "pmc_oa" in sources:
        pmc_agents = [a for a in agents if a["entity_id"].split(":")[0] in {"botanical", "food"}]
        with PMCOAIngestor(output_path=corpus_dir / "pmc_oa.jsonl") as pmc:
            docs = pmc.ingest_botanicals(
                pmc_agents,
                max_per_botanical=max_pmc_per_entity,
                limit_botanicals=limit,
                exclude_pmids=exclude_pmids,
            )
        counts["pmc_oa"] = len(docs)
    if "caers" in sources:
        try:
            items = [
                {"entity_id": a["entity_id"], "search_term": a["common_name"]}
                for a in agents
                if a["entity_id"].startswith(("botanical:", "supplement:"))
            ]
            with CAERSIngestor(output_path=corpus_dir / "caers.jsonl") as caers:
                counts["caers"] = len(caers.ingest_products(items, max_items=limit))
        except Exception as exc:  # CAERS is optional by design
            logger.warning("CAERS skipped: %s", exc)
            counts["caers"] = 0
    return counts


def leaked_pmids(docs: Collection[RawDocument], excluded: Collection[int]) -> list[str]:
    """PMIDs of corpus documents that appear in the exclusion list (should be empty)."""
    ex = {str(p) for p in excluded}
    return sorted({d.pmid for d in docs if d.pmid and d.pmid in ex})
