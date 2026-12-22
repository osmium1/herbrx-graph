"""Property-based tests for deterministic grading invariants."""

from __future__ import annotations

import itertools

from herbrx.grading.aggregate import aggregate_findings
from herbrx.grading.evidence import EvidenceLevel, evidence_rank
from herbrx.grading.severity import (
    GradingConfig,
    InteractionFinding,
    SeverityTier,
    grade,
    severity_rank,
)


def test_severity_monotonic_in_evidence_level_exhaustive() -> None:
    """Property: for all (ev1, ev2), evidence_rank(ev1) >= evidence_rank(ev2)
    implies severity(ev1) >= severity(ev2).
    """
    for ev1, ev2 in itertools.product(EvidenceLevel, EvidenceLevel):
        g1 = grade(InteractionFinding(agent_id="botanical:a", drug_id="drug:x", evidence_level=ev1))
        g2 = grade(InteractionFinding(agent_id="botanical:a", drug_id="drug:x", evidence_level=ev2))
        if evidence_rank(ev1) >= evidence_rank(ev2):
            assert severity_rank(g1.severity) >= severity_rank(g2.severity)


def test_adding_evidence_never_lowers_severity_and_is_deterministic() -> None:
    """Property: across all (ev1, ev2, is_nti, d1, d2) combinations, adding evidence
    never lowers severity and repeated calls are strictly deterministic.
    """
    directions = ("increase", "decrease", "unknown", "none")
    for ev1, ev2, is_nti, d1, d2 in itertools.product(
        EvidenceLevel, EvidenceLevel, (False, True), directions, directions
    ):
        f1 = InteractionFinding(
            agent_id="botanical:a",
            drug_id="drug:x",
            evidence_level=ev1,
            is_nti=is_nti,
            direction=d1,  # type: ignore[arg-type]
        )
        f2 = InteractionFinding(
            agent_id="botanical:a",
            drug_id="drug:x",
            evidence_level=ev2,
            is_nti=is_nti,
            direction=d2,  # type: ignore[arg-type]
        )
        single = grade(f1)
        combined_1 = aggregate_findings([f1, f2])[0]
        combined_2 = aggregate_findings([f1, f2])[0]

        assert severity_rank(combined_1.severity) >= severity_rank(single.severity)
        assert combined_1 == combined_2


def test_changing_config_threshold_changes_outcome() -> None:
    finding = InteractionFinding(
        agent_id="botanical:a",
        drug_id="drug:x",
        evidence_level=EvidenceLevel.HUMAN_PK_STUDY,
        auc_ratio=3.5,
    )
    default_cfg = GradingConfig(auc_ratio_major=5.0)
    strict_cfg = GradingConfig(auc_ratio_major=3.0)

    assert grade(finding, config=default_cfg).severity == SeverityTier.MODERATE
    assert grade(finding, config=strict_cfg).severity == SeverityTier.MAJOR
