"""Tests for gold finalisation: promotion rule, B-to-gold mapping, noisy inheritance, validate."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from eval.gold.finalise import (
    BRecord,
    build_gold,
    citation_domain_ok,
    cited_pmids,
    load_cited_pmids,
    should_promote,
)
from eval.gold.make_noisy_variants import load_synonym_pool, make_variants, typo
from eval.gold.schema import GoldBin, GoldCategory, LabelStatus
from eval.gold.validate import split_for

SCOPE = Path("configs/scope.yaml")


def _a(
    case_id: str, category: str, agent: str, drug: str, atype: str = "botanical"
) -> dict[str, Any]:
    return {
        "case_id": case_id,
        "category": category,
        "agent": {"canonical_name": agent, "latin_name": "x", "type": atype},
        "drug": {"generic_name": drug, "is_nti": True, "drug_class": "x"},
    }


def _search(source: str, found: bool) -> dict[str, Any]:
    return {"source": source, "query": "q", "results_reviewed": 3, "found": found}


def _cite(url: str, pmid: int | None = 123) -> dict[str, Any]:
    return {
        "source": "PubMed",
        "url": url,
        "pmid": pmid,
        "title": "t",
        "retrieved_date": "2026-12-29",
        "supporting_quote": "dropped verbatim text",
    }


def _b(case_id: str, decision: str, **kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"case_id": case_id, "decision": decision, "searched": []}
    base.update(kw)
    return base


def _unclear(case_id: str, searched: list[dict[str, Any]]) -> BRecord:
    return BRecord.model_validate(_b(case_id, "UNCLEAR", searched=searched))


def test_promotion_rule() -> None:
    two_neg = [_search("PubMed", False), _search("PubMed", False)]
    assert should_promote("NO_DOC", _unclear("gold-a-041", two_neg))
    assert should_promote("NO_DOC", _unclear("gold-a-041", [*two_neg, _search("MSK", False)]))
    assert not should_promote("NO_DOC", _unclear("gold-a-041", two_neg[:1]))
    assert not should_promote("NO_DOC", _unclear("gold-a-041", [*two_neg, _search("PubMed", True)]))
    assert not should_promote("PD_CLASS", _unclear("gold-a-041", two_neg))
    assert not should_promote("NO_DOC", _unclear("gold-a-060", two_neg))
    only_msk = [_search("MSK", False), _search("MSK", False)]
    assert not should_promote("NO_DOC", _unclear("gold-a-041", only_msk))


def test_citation_domains() -> None:
    assert citation_domain_ok("https://pubmed.ncbi.nlm.nih.gov/123/")
    assert citation_domain_ok("https://www.mskcc.org/cancer-care/x")
    assert citation_domain_ok("https://www.hiv-druginteractions.org/checker")
    assert not citation_domain_ok("https://www.drugs.com/x")
    assert not citation_domain_ok("https://evilmskcc.org/x")


def test_build_gold_maps_rules(tmp_path: Path) -> None:
    a_rows = [
        _a("gold-a-001", "HIGH_RISK", "St. John's wort", "warfarin"),
        _a("gold-a-002", "HIGH_RISK", "St. John's wort", "tacrolimus"),
        _a("gold-a-003", "NO_DOC", "chamomile", "metformin"),
        _a("gold-a-004", "PD_CLASS", "kava", "alprazolam"),
        _a("gold-a-005", "HIGH_RISK", "ginkgo", "warfarin"),
        _a("gold-a-006", "NO_DOC", "turmeric", "no-such-drug"),
    ]
    neg = [_search("PubMed", False), _search("PubMed", False)]
    b_rows = [
        _b(
            "gold-a-001",
            "LABELED",
            gold_bin="SEVERE",
            interaction_exists=True,
            source_rating_text="avoid",
            evidence_type="human_pk",
            mechanism_proteins_named_by_source=["CYP3A4"],
            citations=[_cite("https://pubmed.ncbi.nlm.nih.gov/123/")],
            confidence="high",
            notes="n",
        ),
        _b(  # off-domain citation -> rejected
            "gold-a-002",
            "LABELED",
            gold_bin="MODERATE",
            interaction_exists=True,
            citations=[_cite("https://www.drugs.com/x", None)],
        ),
        _b("gold-a-003", "UNCLEAR", searched=neg),
        _b("gold-a-004", "UNCLEAR", searched=neg, notes="blocked"),
        _b("gold-a-099", "UNCLEAR"),  # not in A -> skipped
        _b("gold-a-001", "UNCLEAR"),  # duplicate -> rejected
        _b("gold-a-005", "MAYBE"),  # schema error
        _b("gold-a-006", "LABELED", gold_bin="NONE_DOCUMENTED", interaction_exists=False),
        {"summary": {"total": 6}},
    ]
    a_path, b_path = tmp_path / "a.jsonl", tmp_path / "b.jsonl"
    a_path.write_text("".join(json.dumps(r) + "\n" for r in a_rows))
    b_path.write_text("".join(json.dumps(r) + "\n" for r in b_rows))

    result = build_gold(a_path, b_path, SCOPE)
    outcomes = {(e.case_id, e.outcome) for e in result.log}
    assert ("gold-a-001", "gold") in outcomes
    assert ("gold-a-002", "rejected") in outcomes
    assert ("gold-a-003", "promoted") in outcomes
    assert ("gold-a-004", "dropped") in outcomes
    assert ("gold-a-099", "skipped") in outcomes
    assert ("gold-a-001", "rejected") in outcomes
    assert ("gold-a-005", "rejected") in outcomes
    assert not any(e.case_id == "summary" for e in result.log)

    by_id = {c.case_id: c for c in result.cases}
    assert set(by_id) == {"gold-a-001", "gold-a-003", "gold-a-006"}
    labeled = by_id["gold-a-001"]
    assert labeled.label_status == LabelStatus.LLM_LABELED
    assert labeled.expected.gold_bin == GoldBin.SEVERE
    assert labeled.expected.mechanism_proteins == ["CYP3A4"]
    assert labeled.expected.nti_drug is True  # warfarin, from scope.yaml
    assert labeled.citations[0].pmid == 123
    assert "supporting_quote" not in labeled.model_dump_json()
    promoted = by_id["gold-a-003"]
    assert promoted.expected.gold_bin == GoldBin.NONE_DOCUMENTED
    assert promoted.expected.interaction_exists is False
    assert (promoted.label_basis, promoted.confidence) == ("pubmed_only", "low")
    assert promoted.category == GoldCategory.NO_DOC_INTERACTION
    assert promoted.expected.nti_drug is False  # metformin, from scope.yaml
    # input_A says is_nti=true for every drug here; an out-of-scope drug must stay None
    assert by_id["gold-a-006"].expected.nti_drug is None
    assert cited_pmids(result.cases) == [123]


def test_noisy_variants_inherit_and_follow_parent_split(tmp_path: Path) -> None:
    a_path, b_path = tmp_path / "a.jsonl", tmp_path / "b.jsonl"
    rows = [_a(f"gold-a-{i:03d}", "HIGH_RISK", "St. John's wort", "warfarin") for i in range(1, 9)]
    rows.append(_a("gold-a-009", "NO_DOC", "chamomile", "metformin"))
    a_path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    labeled = [
        _b(
            f"gold-a-{i:03d}",
            "LABELED",
            gold_bin="MODERATE",
            interaction_exists=True,
            citations=[_cite("https://pubmed.ncbi.nlm.nih.gov/1/")],
        )
        for i in range(1, 9)
    ]
    neg = [_search("PubMed", False), _search("PubMed", False)]
    b_path.write_text(
        "".join(json.dumps(r) + "\n" for r in [*labeled, _b("gold-a-009", "UNCLEAR", searched=neg)])
    )
    cases = build_gold(a_path, b_path, SCOPE).cases
    pool = load_synonym_pool(Path("configs/synonyms_seed.yaml"))
    variants = make_variants(cases, pool, target=5)

    assert len(variants) == 5
    parents = {c.case_id: c for c in cases}
    for v in variants:
        assert v.inherits_from in parents
        parent = parents[v.inherits_from]
        assert v.category == GoldCategory.NOISY_INPUT
        assert v.expected == parent.expected
        assert v.citations == parent.citations
        assert v.label_status == LabelStatus.LLM_LABELED
        assert (v.agents[0].mention, v.agents[1].mention) != (
            parent.agents[0].mention,
            parent.agents[1].mention,
        )
        assert split_for(v) == split_for(parent)
    # the promoted (pubmed_only, low confidence) case is never used as a parent
    assert all(v.inherits_from != "gold-a-009" for v in variants)


def test_synonym_pool_excludes_ambiguous_aliases() -> None:
    pool = load_synonym_pool(Path("configs/synonyms_seed.yaml"))
    flat = {s.lower() for values in pool.values() for s in values}
    assert not flat & {"brahmi", "ginseng", "cinnamon", "orange"}
    assert "haldi" in pool["curcuma longa"]


def test_typo_swaps_adjacent_letters() -> None:
    out = typo("grapefruit", "salt")
    assert out is not None and out != "grapefruit"
    assert sorted(out) == sorted("grapefruit")
    assert typo("tea", "salt") is None


def test_load_cited_pmids(tmp_path: Path) -> None:
    assert load_cited_pmids(tmp_path / "missing.txt") == set()
    f = tmp_path / "p.txt"
    f.write_text("1\n22\n")
    assert load_cited_pmids(f) == {1, 22}
