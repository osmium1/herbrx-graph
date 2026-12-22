"""Tests for evidence ordering, severity rule table, NTI escalation, and aggregation."""

from __future__ import annotations

import pytest

from herbrx.grading.aggregate import aggregate_findings
from herbrx.grading.evidence import EvidenceLevel, best_evidence, evidence_rank
from herbrx.grading.pk_models import reversible_systemic_r1
from herbrx.grading.severity import (
    InteractionFinding,
    SeverityTier,
    grade,
)


def test_evidence_ordering_and_best_evidence() -> None:
    assert evidence_rank(EvidenceLevel.HUMAN_PK_STUDY) > evidence_rank(EvidenceLevel.HUMAN_CLINICAL)
    assert evidence_rank(EvidenceLevel.HUMAN_CLINICAL) > evidence_rank(EvidenceLevel.LABEL)
    assert evidence_rank(EvidenceLevel.LABEL) > evidence_rank(EvidenceLevel.CASE_REPORT)
    assert evidence_rank(EvidenceLevel.CASE_REPORT) > evidence_rank(
        EvidenceLevel.FAERS_CAERS_SIGNAL
    )
    assert evidence_rank(EvidenceLevel.FAERS_CAERS_SIGNAL) > evidence_rank(EvidenceLevel.IN_VITRO)
    assert evidence_rank(EvidenceLevel.IN_VITRO) > evidence_rank(EvidenceLevel.PREDICTED)

    assert best_evidence([]) is None
    assert (
        best_evidence([EvidenceLevel.IN_VITRO, EvidenceLevel.LABEL, EvidenceLevel.PREDICTED])
        == EvidenceLevel.LABEL
    )


@pytest.mark.parametrize(
    "kwargs,expected_tier,expected_show",
    [
        (
            {"evidence_level": EvidenceLevel.HUMAN_PK_STUDY, "interaction_exists": False},
            SeverityTier.NO_KNOWN_INTERACTION,
            False,
        ),
        (
            {"evidence_level": EvidenceLevel.LABEL, "contraindicated_in_label": True},
            SeverityTier.CRITICAL,
            True,
        ),
        (
            {"evidence_level": EvidenceLevel.HUMAN_PK_STUDY, "auc_ratio": 5.5},
            SeverityTier.MAJOR,
            True,
        ),
        (
            {"evidence_level": EvidenceLevel.HUMAN_PK_STUDY, "auc_ratio": 0.18},
            SeverityTier.MAJOR,
            True,
        ),
        (
            {"evidence_level": EvidenceLevel.HUMAN_PK_STUDY, "auc_ratio": 2.5},
            SeverityTier.MODERATE,
            True,
        ),
        (
            {"evidence_level": EvidenceLevel.HUMAN_PK_STUDY, "auc_ratio": 1.4},
            SeverityTier.MINOR,
            True,
        ),
        (
            {"evidence_level": EvidenceLevel.HUMAN_PK_STUDY, "auc_ratio": 1.1},
            SeverityTier.NO_KNOWN_INTERACTION,
            False,
        ),
        (
            {"evidence_level": EvidenceLevel.HUMAN_CLINICAL},
            SeverityTier.MODERATE,
            True,
        ),
        (
            {"evidence_level": EvidenceLevel.LABEL},
            SeverityTier.MODERATE,
            True,
        ),
        (
            {"evidence_level": EvidenceLevel.CASE_REPORT},
            SeverityTier.MINOR,
            True,
        ),
        (
            {"evidence_level": EvidenceLevel.FAERS_CAERS_SIGNAL},
            SeverityTier.MINOR,
            True,
        ),
        (
            {"evidence_level": EvidenceLevel.IN_VITRO},
            SeverityTier.THEORETICAL,
            False,
        ),
        (
            {"evidence_level": EvidenceLevel.PREDICTED},
            SeverityTier.THEORETICAL,
            False,
        ),
    ],
)
def test_severity_rule_table_rows(
    kwargs: dict[str, object],
    expected_tier: SeverityTier,
    expected_show: bool,
) -> None:
    finding = InteractionFinding(
        agent_id="botanical:hypericum_perforatum",
        drug_id="drug:midazolam",
        evidence_ids=["ev:1"],
        mechanism_path="hyperforin->PXR->CYP3A4",
        **kwargs,  # type: ignore[arg-type]
    )
    graded = grade(finding)
    assert graded.severity == expected_tier
    assert graded.show_by_default is expected_show
    assert len(graded.rationale) >= 1


def test_nti_escalation_and_predicted_cap() -> None:
    # NTI escalates MODERATE -> MAJOR
    nti_mod = InteractionFinding(
        agent_id="botanical:hypericum_perforatum",
        drug_id="drug:warfarin",
        evidence_level=EvidenceLevel.HUMAN_CLINICAL,
        is_nti=True,
    )
    graded_nti = grade(nti_mod)
    assert graded_nti.severity == SeverityTier.MAJOR
    assert any("NTI" in r for r in graded_nti.rationale)

    # PREDICTED-only never exceeds THEORETICAL even with huge potency (R1=101) & NTI=True
    strong_pk = reversible_systemic_r1(10.0, 0.1)
    assert strong_pk.flagged is True and strong_pk.value == pytest.approx(101.0)
    pred = InteractionFinding(
        agent_id="botanical:curcuma_longa",
        drug_id="drug:warfarin",
        evidence_level=EvidenceLevel.PREDICTED,
        is_nti=True,
        pk_results=[strong_pk],
    )
    graded_pred = grade(pred)
    assert graded_pred.severity == SeverityTier.THEORETICAL
    assert graded_pred.show_by_default is False


def test_aggregate_max_severity_union_dedupe_and_conflict() -> None:
    f1 = InteractionFinding(
        agent_id="botanical:ginkgo_biloba",
        drug_id="drug:warfarin",
        evidence_level=EvidenceLevel.HUMAN_PK_STUDY,
        auc_ratio=2.2,
        direction="increase",
        mechanism_path="path_a",
        evidence_ids=["ev:2", "ev:1"],
    )
    f2 = InteractionFinding(
        agent_id="botanical:ginkgo_biloba",
        drug_id="drug:warfarin",
        evidence_level=EvidenceLevel.HUMAN_CLINICAL,
        direction="decrease",
        mechanism_path="path_a",
        evidence_ids=["ev:3", "ev:1"],
    )
    f3 = InteractionFinding(
        agent_id="botanical:ginkgo_biloba",
        drug_id="drug:warfarin",
        evidence_level=EvidenceLevel.IN_VITRO,
        mechanism_path="path_b",
        evidence_ids=["ev:4"],
    )
    agg = aggregate_findings([f1, f2, f3])
    assert len(agg) == 1
    out = agg[0]
    assert out.severity == SeverityTier.MODERATE
    assert out.best_evidence == EvidenceLevel.HUMAN_PK_STUDY
    assert out.evidence_ids == ["ev:1", "ev:2", "ev:3", "ev:4"]
    assert out.mechanism_paths == ["path_a", "path_b"]
    assert out.conflict is True
