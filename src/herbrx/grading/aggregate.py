"""Aggregate multiple findings per (agent, drug) pair deterministically."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence

from herbrx.grading.evidence import EvidenceLevel, best_evidence
from herbrx.grading.severity import (
    GradedFinding,
    GradingConfig,
    InteractionFinding,
    grade,
    severity_rank,
)

_HUMAN_EVIDENCE = frozenset(
    {
        EvidenceLevel.HUMAN_PK_STUDY,
        EvidenceLevel.HUMAN_CLINICAL,
        EvidenceLevel.LABEL,
    }
)


def aggregate_findings(
    findings: Sequence[InteractionFinding],
    config: GradingConfig | None = None,
) -> list[GradedFinding]:
    """Combine findings per (agent_id, drug_id): max severity, union evidence, conflict flag."""
    grouped: dict[tuple[str, str], list[InteractionFinding]] = defaultdict(list)
    for item in findings:
        grouped[(item.agent_id, item.drug_id)].append(item)

    results: list[GradedFinding] = []
    for (agent_id, drug_id), group in sorted(grouped.items()):
        graded = [grade(item, config=config) for item in group]
        max_graded = max(graded, key=lambda g: severity_rank(g.severity))

        best_ev = best_evidence(item.evidence_level for item in group)
        assert best_ev is not None

        all_ev_ids = sorted({eid for g in graded for eid in g.evidence_ids})
        deduped_paths = list(dict.fromkeys(p for g in graded for p in g.mechanism_paths if p))
        combined_rationale = list(dict.fromkeys(r for g in graded for r in g.rationale if r))

        human_dirs = {
            item.direction
            for item in group
            if item.evidence_level in _HUMAN_EVIDENCE and item.direction in {"increase", "decrease"}
        }
        conflict = len(human_dirs) > 1
        if conflict:
            combined_rationale.append(
                "Conflict: human evidence disagrees on exposure/effect direction"
            )

        results.append(
            GradedFinding(
                agent_id=agent_id,
                drug_id=drug_id,
                severity=max_graded.severity,
                best_evidence=best_ev,
                rationale=combined_rationale,
                mechanism_paths=deduped_paths,
                evidence_ids=all_ev_ids,
                show_by_default=max_graded.show_by_default,
                conflict=conflict,
            )
        )
    return results
