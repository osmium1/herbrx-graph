"""Unit tests for gold evaluation schema, candidates, validation, freeze, and kappa."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from eval.gold.agreement import (
    cohens_kappa_linear_weighted,
    cohens_kappa_unweighted,
    compute_gold_agreement,
)
from eval.gold.make_candidates import generate_candidates
from eval.gold.schema import (
    SEVERITY_ORDER,
    AgentType,
    ExpectedOutcome,
    GoldAgent,
    GoldCase,
    GoldCategory,
    GoldCitation,
    LabelerAnnotation,
    LabelStatus,
    SeverityTier,
)
from eval.gold.validate import assign_split, freeze_test_split, validate_gold


def _make_case(
    case_id: str,
    category: GoldCategory = GoldCategory.HIGH_RISK,
    mention_a: str = "Hypericum perforatum",
    mention_b: str = "warfarin",
    label_status: LabelStatus = LabelStatus.ADJUDICATED,
    with_citation: bool = True,
) -> GoldCase:
    citations = (
        [
            GoldCitation(
                source="FDA Label",
                id_or_url="PMID:12345",
                retrieved_date=date(2026, 12, 16),
            )
        ]
        if with_citation
        else []
    )
    return GoldCase(
        case_id=case_id,
        category=category,
        input_text=f"Check {mention_a} with {mention_b}",
        agents=[
            GoldAgent(mention=mention_a, type=AgentType.BOTANICAL),
            GoldAgent(mention=mention_b, type=AgentType.DRUG),
        ],
        expected=ExpectedOutcome(
            interaction_exists=True,
            severity_tier=SeverityTier.MAJOR,
            mechanism_proteins=["CYP3A4"],
            nti_drug=True,
        ),
        citations=citations,
        label_status=label_status,
    )


def test_schema_accept_and_reject() -> None:
    valid = _make_case("case-001")
    assert valid.case_id == "case-001"

    # Reject unknown category
    with pytest.raises(ValidationError):
        GoldCase.model_validate(
            {
                "case_id": "case-bad",
                "category": "INVALID_CAT",
                "input_text": "test",
                "agents": [{"mention": "warfarin", "type": "drug"}],
            }
        )

    # Reject extra copied-text field on citation
    with pytest.raises(ValidationError):
        GoldCitation.model_validate(
            {
                "source": "PubMed",
                "id_or_url": "PMID:1",
                "retrieved_date": "2026-12-16",
                "quoted_text": "forbidden copied prose",
            }
        )

    # Reject empty agents list
    with pytest.raises(ValidationError):
        GoldCase(
            case_id="case-no-agents",
            category=GoldCategory.HIGH_RISK,
            input_text="empty",
            agents=[],
        )


def test_split_stability_when_adding_cases() -> None:
    initial_ids = [f"case-{i:03d}" for i in range(1, 21)]
    initial_splits = {cid: assign_split(cid, seed="herbrx-gold-v1") for cid in initial_ids}

    extended_ids = initial_ids + [f"case-{i:03d}" for i in range(21, 51)]
    extended_splits = {cid: assign_split(cid, seed="herbrx-gold-v1") for cid in extended_ids}

    for cid in initial_ids:
        assert initial_splits[cid] == extended_splits[cid]


def test_validate_and_freeze_detection(tmp_path: Path) -> None:
    gold_path = tmp_path / "gold.jsonl"
    freeze_path = tmp_path / "FROZEN.sha256"

    # Pick case_ids that land in test split
    test_ids = [
        f"g-{i}" for i in range(20) if assign_split(f"g-{i}", "herbrx-gold-v1").value == "test"
    ]
    assert len(test_ids) >= 2

    cases = [_make_case(test_ids[0]), _make_case(test_ids[1])]
    gold_path.write_text(
        "\n".join(json.dumps(c.model_dump(mode="json")) for c in cases) + "\n",
        encoding="utf-8",
    )

    rep1 = validate_gold(gold_path=gold_path, freeze_path=freeze_path)
    assert rep1.errors == []

    freeze_test_split(gold_path=gold_path, freeze_path=freeze_path)
    assert freeze_path.exists()

    # Unchanged test split passes
    rep2 = validate_gold(gold_path=gold_path, freeze_path=freeze_path)
    assert rep2.errors == []

    # Modifying a test-split case fails validation unless --unfreeze is passed
    cases[0] = cases[0].model_copy(update={"notes": "modified after freeze"})
    gold_path.write_text(
        "\n".join(json.dumps(c.model_dump(mode="json")) for c in cases) + "\n",
        encoding="utf-8",
    )
    rep_fail = validate_gold(gold_path=gold_path, freeze_path=freeze_path)
    assert any("FROZEN.sha256" in err for err in rep_fail.errors)

    rep_unfrozen = validate_gold(gold_path=gold_path, freeze_path=freeze_path, unfreeze=True)
    assert rep_unfrozen.errors == []


def test_validate_rejects_missing_citation_and_out_of_scope(tmp_path: Path) -> None:
    gold_path = tmp_path / "gold.jsonl"
    no_cit = _make_case("c-1", with_citation=False)
    out_of_scope = _make_case("c-2", category=GoldCategory.HIGH_RISK, mention_a="Unicorn horn")
    noisy_ok = _make_case("c-3", category=GoldCategory.NOISY_INPUT, mention_a="tumeric 500mg cap")

    gold_path.write_text(
        "\n".join(json.dumps(c.model_dump(mode="json")) for c in (no_cit, out_of_scope, noisy_ok))
        + "\n",
        encoding="utf-8",
    )
    rep = validate_gold(gold_path=gold_path, freeze_path=tmp_path / "FROZEN.sha256")
    assert any("at least 1 citation" in e for e in rep.errors)
    assert any("outside scope.yaml" in e for e in rep.errors)
    assert not any("c-3" in e for e in rep.errors)


def test_cohens_kappa_known_inputs() -> None:
    # Perfect agreement -> 1.0 (ignoring None)
    assert cohens_kappa_unweighted([True, False, True, None], [True, False, True, False]) == 1.0

    # Chance-level agreement -> ~0.0
    y_a = [True, True, False, False]
    y_b = [True, False, True, False]
    kappa_chance = cohens_kappa_unweighted(y_a, y_b)
    assert kappa_chance is not None
    assert abs(kappa_chance) < 1e-9

    # Linear-weighted severity kappa: perfect = 1.0
    sev = [
        SeverityTier.MINOR,
        SeverityTier.MODERATE,
        SeverityTier.MAJOR,
        None,
    ]
    assert cohens_kappa_linear_weighted(sev, sev, SEVERITY_ORDER) == 1.0

    # Compute report on GoldCase list
    case = _make_case("k-1").model_copy(
        update={
            "labeler_a": LabelerAnnotation(
                interaction_exists=True, severity_tier=SeverityTier.MAJOR
            ),
            "labeler_b": LabelerAnnotation(
                interaction_exists=True, severity_tier=SeverityTier.MAJOR
            ),
        }
    )
    report = compute_gold_agreement([case])
    assert report.n_interaction_pairs == 1
    assert report.kappa_interaction_exists == 1.0
    assert report.n_severity_pairs == 1
    assert report.kappa_severity_linear == 1.0


def test_make_candidates_quotas(tmp_path: Path) -> None:
    out_csv = tmp_path / "candidates.csv"
    rows = generate_candidates(output_path=out_csv, seed=42)
    assert len(rows) == 180
    assert all(r["interaction_exists"] == "" and r["severity_tier"] == "" for r in rows)
