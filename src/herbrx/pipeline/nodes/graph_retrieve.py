"""graph_retrieve node: execute all 5 Cypher queries per (agent, drug) pair."""

from __future__ import annotations

import time
from typing import Any

from herbrx.grading.evidence import EvidenceLevel
from herbrx.graph.client import GraphClient
from herbrx.pipeline.state import PipelineState, TraceEvent

_LEVEL_MAP: dict[str, EvidenceLevel] = {
    "HUMAN_PK_STUDY": EvidenceLevel.HUMAN_PK_STUDY,
    "CLINICAL_PK": EvidenceLevel.HUMAN_PK_STUDY,
    "HUMAN_CLINICAL": EvidenceLevel.HUMAN_CLINICAL,
    "CLINICAL_TRIAL": EvidenceLevel.HUMAN_CLINICAL,
    "LABEL": EvidenceLevel.LABEL,
    "CURATED_AUTHORITATIVE": EvidenceLevel.LABEL,
    "CASE_REPORT": EvidenceLevel.CASE_REPORT,
    "FAERS_CAERS_SIGNAL": EvidenceLevel.FAERS_CAERS_SIGNAL,
    "IN_VITRO": EvidenceLevel.IN_VITRO,
    "TIME_DEPENDENT_INHIBITION": EvidenceLevel.IN_VITRO,
    "CURATED_SEED": EvidenceLevel.IN_VITRO,
    "PREDICTED": EvidenceLevel.PREDICTED,
}


def _map_evidence_level(raw_levels: list[str]) -> EvidenceLevel:
    mapped = [_LEVEL_MAP.get(lvl.upper(), EvidenceLevel.IN_VITRO) for lvl in raw_levels if lvl]
    if not mapped:
        return EvidenceLevel.IN_VITRO
    # Path strength is bounded by its weakest mechanistic link unless direct clinical/label
    order = {
        EvidenceLevel.HUMAN_PK_STUDY: 7,
        EvidenceLevel.HUMAN_CLINICAL: 6,
        EvidenceLevel.LABEL: 5,
        EvidenceLevel.CASE_REPORT: 4,
        EvidenceLevel.FAERS_CAERS_SIGNAL: 3,
        EvidenceLevel.IN_VITRO: 2,
        EvidenceLevel.PREDICTED: 1,
    }
    return min(mapped, key=lambda lv: order[lv])


def graph_retrieve_node(
    state: PipelineState,
    graph_client: GraphClient | None = None,
) -> dict[str, Any]:
    """Run all 5 mechanistic & clinical Cypher queries for every (agent, drug) pair."""
    t0 = time.perf_counter()
    agents = [e for e in state.linked if e.entity_type in {"botanical", "food", "supplement"}]
    drugs = [e for e in state.linked if e.entity_type == "drug"]

    findings: list[dict[str, Any]] = []
    if graph_client is not None and agents and drugs:
        for agent in agents:
            for drug in drugs:
                aid = agent.entity_id
                did = drug.entity_id

                for inh in graph_client.query_pk_inhibition(aid, did):
                    findings.append(
                        {
                            "agent_id": aid,
                            "drug_id": did,
                            "evidence_level": _map_evidence_level(inh.evidence_levels).value,
                            "evidence_ids": inh.evidence_ids,
                            "mechanism_path": (
                                f"{inh.source_name} -> {inh.phytochemical_name} "
                                f"-[INHIBITS]-> {inh.protein_symbol} "
                                f"<-[SUBSTRATE_OF]- {inh.drug_name}"
                            ),
                            "interaction_exists": True,
                        }
                    )

                for ind in graph_client.query_pk_induction_nr(aid, did):
                    findings.append(
                        {
                            "agent_id": aid,
                            "drug_id": did,
                            "evidence_level": _map_evidence_level(ind.evidence_levels).value,
                            "evidence_ids": ind.evidence_ids,
                            "mechanism_path": (
                                f"{ind.source_name} -> {ind.phytochemical_name} "
                                f"-[ACTIVATES]-> {ind.nr_symbol} -> {ind.protein_symbol} "
                                f"<-[SUBSTRATE_OF]- {ind.drug_name}"
                            ),
                            "interaction_exists": True,
                        }
                    )

                for pd_hit in graph_client.query_pd_overlap(aid, did):
                    findings.append(
                        {
                            "agent_id": aid,
                            "drug_id": did,
                            "evidence_level": _map_evidence_level(pd_hit.evidence_levels).value,
                            "evidence_ids": pd_hit.evidence_ids,
                            "mechanism_path": (
                                f"{pd_hit.source_name} & {pd_hit.drug_name} -> {pd_hit.effect_name}"
                            ),
                            "interaction_exists": True,
                        }
                    )

                for direct in graph_client.query_direct_interaction(aid, did):
                    findings.append(
                        {
                            "agent_id": aid,
                            "drug_id": did,
                            "evidence_level": _map_evidence_level([direct.evidence_level]).value,
                            "evidence_ids": [direct.evidence_id],
                            "mechanism_path": direct.mechanism_summary
                            or f"{direct.source_name} -[INTERACTS_WITH]-> {direct.drug_name}",
                            "interaction_exists": True,
                        }
                    )

                for cls in graph_client.query_class_level(aid, did):
                    findings.append(
                        {
                            "agent_id": aid,
                            "drug_id": did,
                            "evidence_level": _map_evidence_level(cls.evidence_levels).value,
                            "evidence_ids": cls.evidence_ids,
                            "mechanism_path": (
                                f"{cls.source_name} -[INTERACTS_WITH]-> "
                                f"{cls.class_name} <-[BELONGS_TO]- {cls.drug_name}"
                            ),
                            "interaction_exists": True,
                        }
                    )

    dt = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "graph_findings": findings,
        "trace": [
            TraceEvent(
                node="graph_retrieve",
                duration_ms=dt,
                detail=f"findings={len(findings)}",
            )
        ],
    }
