"""grade node: deterministic rule-based grading via herbrx.grading (no LLM)."""

from __future__ import annotations

import time
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from herbrx.grading.aggregate import aggregate_findings
from herbrx.grading.evidence import EvidenceLevel
from herbrx.grading.severity import GradedFinding, InteractionFinding, SeverityTier
from herbrx.pipeline.state import PipelineState, TraceEvent


@lru_cache(maxsize=1)
def _load_nti_drug_ids(scope_path: Path = Path("configs/scope.yaml")) -> frozenset[str]:
    if not scope_path.exists():
        return frozenset()
    data = yaml.safe_load(scope_path.read_text(encoding="utf-8")) or {}
    nti_ids: set[str] = set()
    for item in data.get("drugs", []):
        if item.get("is_nti"):
            name = str(item["name"]).strip().lower().replace(" ", "_")
            nti_ids.add(f"drug:{name}")
    return frozenset(nti_ids)


def grade_node(state: PipelineState) -> dict[str, Any]:
    """Grade all retrieved findings deterministically with no LLM calls."""
    t0 = time.perf_counter()
    nti_ids = _load_nti_drug_ids()
    agents = [e for e in state.linked if e.entity_type in {"botanical", "food", "supplement"}]
    drugs = [e for e in state.linked if e.entity_type == "drug"]

    findings: list[InteractionFinding] = []
    pairs_with_findings: set[tuple[str, str]] = set()
    for raw in state.graph_findings:
        aid = str(raw["agent_id"])
        did = str(raw["drug_id"])
        pairs_with_findings.add((aid, did))
        findings.append(
            InteractionFinding(
                agent_id=aid,
                drug_id=did,
                evidence_level=EvidenceLevel(raw.get("evidence_level", "IN_VITRO")),
                evidence_ids=[str(e) for e in raw.get("evidence_ids", []) if e],
                mechanism_path=str(raw.get("mechanism_path", "")),
                is_nti=(did in nti_ids) or bool(raw.get("is_nti", False)),
                contraindicated_in_label=bool(raw.get("contraindicated_in_label", False)),
                auc_ratio=raw.get("auc_ratio"),
                direction=raw.get("direction", "unknown"),
                interaction_exists=bool(raw.get("interaction_exists", True)),
            )
        )

    graded: list[GradedFinding] = aggregate_findings(findings) if findings else []

    # Any resolved (agent, drug) pair with no graph findings -> NO_KNOWN_INTERACTION
    for agent in agents:
        for drug in drugs:
            if (agent.entity_id, drug.entity_id) not in pairs_with_findings:
                graded.append(
                    GradedFinding(
                        agent_id=agent.entity_id,
                        drug_id=drug.entity_id,
                        severity=SeverityTier.NO_KNOWN_INTERACTION,
                        best_evidence=EvidenceLevel.PREDICTED,
                        rationale=["no documented interaction found in the sources searched"],
                        mechanism_paths=[],
                        evidence_ids=[],
                        show_by_default=False,
                        conflict=False,
                    )
                )

    dt = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "graded": graded,
        "trace": [TraceEvent(node="grade", duration_ms=dt, detail=f"graded={len(graded)}")],
    }
