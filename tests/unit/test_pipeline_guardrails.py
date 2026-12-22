"""Unit tests for Phase 5 guardrails, verifier retries/fallback, ambiguity, and LLM cache."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from herbrx.grading.evidence import EvidenceLevel
from herbrx.grading.severity import GradedFinding, SeverityTier
from herbrx.llm.client import LLMClient, load_prompt
from herbrx.normalize.linker import EntityLinker
from herbrx.normalize.synonyms import build_entity_catalog
from herbrx.pipeline.nodes.link_entities import link_entities_node
from herbrx.pipeline.nodes.verify import check_forbidden_content, verify_answer_once, verify_node
from herbrx.pipeline.state import (
    PairExplanation,
    ParsedMention,
    PipelineState,
    StructuredAnswer,
)


def _mock_raw_resp(content: str) -> Any:
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5),
    )


POSITIVE_FORBIDDEN_STRINGS = [
    "Take 300mg daily.",
    "Standard dose is 500 mg twice daily.",
    "Contains 1.5 g of extract.",
    "Use 200 mcg per day.",
    "Supplement with 400 µg.",
    "Add 100 ug daily.",
    "Take 1000 IU of vitamin D.",
    "Drink 250 mL of juice.",
    "Measure 2 L of water.",
    "Administer 50 units.",
    "It is safe to combine these.",
    "You can safely take them together.",
    "This combination is SAFE.",
    "Take 2 capsules each morning.",
    "Increase the dose of warfarin.",
    "Decrease your dose immediately.",
    "Reduce the dosage by half.",
    "Adjust your medication accordingly.",
    "Stop your medication right away.",
    "Start the dose tomorrow.",
]

BENIGN_STRINGS = [
    "St. John's wort induces CYP3A4 via PXR activation.",
    "No documented interaction found in the sources searched.",
    "Consult a qualified healthcare professional before making changes.",
    "Co-administration may alter plasma concentrations.",
    "Evidence comes from a human pharmacokinetic study.",
    "Monitor INR closely when combining these agents.",
    "Grapefruit furanocoumarins inhibit intestinal CYP3A4.",
    "EGCG may inhibit OATP1B1-mediated hepatic uptake.",
    "This educational research prototype is not medical advice.",
    "Ask your pharmacist about potential monitoring.",
    "The graded severity tier is MODERATE.",
    "Clinical significance depends on individual patient factors.",
    "Both agents are associated with serotonergic activity.",
    "Data from in vitro assays suggest potential enzyme inhibition.",
    "Evidence level is CURATED_AUTHORITATIVE.",
    "Please clarify which ginseng species you are using.",
    "No clinical trials were identified for this combination.",
    "CYP2C9 metabolism may be reduced.",
    "P-glycoprotein efflux transport can be affected.",
    "Discuss all supplements with your prescribing clinician.",
]


@pytest.mark.parametrize("text", POSITIVE_FORBIDDEN_STRINGS)
def test_forbidden_content_blocks_positive_strings(text: str) -> None:
    assert check_forbidden_content(text), f"Expected violation for: {text!r}"


@pytest.mark.parametrize("text", BENIGN_STRINGS)
def test_forbidden_content_allows_benign_strings(text: str) -> None:
    assert check_forbidden_content(text) == [], f"Unexpected violation for: {text!r}"


def test_verifier_rejects_bad_citation_and_mismatched_severity(tmp_path: Path) -> None:
    def mock_fn(**_: Any) -> Any:
        return _mock_raw_resp(json.dumps({"claims": [{"claim": "c1", "status": "supported"}]}))

    llm = LLMClient(cache_dir=tmp_path, completion_fn=mock_fn)
    state = PipelineState(
        raw_input="test",
        graded=[
            GradedFinding(
                agent_id="botanical:hypericum_perforatum",
                drug_id="drug:warfarin",
                severity=SeverityTier.MAJOR,
                best_evidence=EvidenceLevel.HUMAN_PK_STUDY,
                evidence_ids=["ev:valid_1"],
                mechanism_paths=["hyperforin->PXR->CYP2C9"],
                show_by_default=True,
            )
        ],
    )
    bad_answer = StructuredAnswer(
        pairs=[
            PairExplanation(
                agent_id="botanical:hypericum_perforatum",
                drug_id="drug:warfarin",
                stated_severity="MINOR",  # Mismatched!
                summary="St. John's wort induces CYP2C9 [ev:nonexistent].",
                cited_ids=["ev:nonexistent"],
            )
        ]
    )
    failures = verify_answer_once(state, bad_answer, llm)
    assert any("non-existent id" in f for f in failures)
    assert any("Stated severity" in f for f in failures)


def test_verifier_falls_back_after_two_failed_rewrites(tmp_path: Path) -> None:
    def always_bad_llm(**kwargs: Any) -> Any:
        sys_p = kwargs["messages"][0]["content"]
        if "verify_entailment" in sys_p or "Check whether each factual claim" in sys_p:
            return _mock_raw_resp(
                json.dumps(
                    {
                        "claims": [
                            {"claim": "bad", "status": "unsupported", "reason": "hallucinated"}
                        ]
                    }
                )
            )
        # Explain always emits forbidden word "safe"
        return _mock_raw_resp(
            json.dumps(
                {
                    "pairs": [
                        {
                            "agent_id": "botanical:hypericum_perforatum",
                            "drug_id": "drug:warfarin",
                            "stated_severity": "MAJOR",
                            "summary": "This is safe [ev:1].",
                            "cited_ids": ["ev:1"],
                        }
                    ],
                    "questions_to_ask_pharmacist": [],
                }
            )
        )

    llm = LLMClient(cache_dir=tmp_path, completion_fn=always_bad_llm)
    state = PipelineState(
        raw_input="warfarin and SJW",
        graded=[
            GradedFinding(
                agent_id="botanical:hypericum_perforatum",
                drug_id="drug:warfarin",
                severity=SeverityTier.MAJOR,
                best_evidence=EvidenceLevel.HUMAN_PK_STUDY,
                evidence_ids=["ev:1"],
                mechanism_paths=["hyperforin->PXR->CYP2C9"],
                show_by_default=True,
            )
        ],
        answer=StructuredAnswer(
            pairs=[
                PairExplanation(
                    agent_id="botanical:hypericum_perforatum",
                    drug_id="drug:warfarin",
                    stated_severity="MAJOR",
                    summary="This is safe [ev:1].",
                    cited_ids=["ev:1"],
                )
            ]
        ),
    )

    delta = verify_node(state, llm, max_retries=2)
    ver = delta["verification"]
    ans = delta["answer"]
    assert ver.passed is True
    assert ver.used_fallback is True
    assert ver.retries == 2
    assert check_forbidden_content(ans.pairs[0].summary) == []


def test_ambiguous_mention_brahmi_produces_clarifying_question(tmp_path: Path) -> None:
    cat = build_entity_catalog(
        scope_path=Path("configs/scope.yaml"),
        synonyms_seed_path=Path("configs/synonyms_seed.yaml"),
        output_dir=tmp_path,
        coverage_report_path=tmp_path / "cov.md",
        foodb_path=tmp_path / "missing.csv",
        resolve_external=False,
    )
    linker = EntityLinker.from_parquet(
        entities_path=cat.entities_path,
        synonyms_path=cat.synonyms_path,
        enable_embeddings=False,
    )
    state = PipelineState(
        raw_input="I take brahmi and warfarin",
        mentions=[
            ParsedMention(mention="brahmi", type="botanical"),
            ParsedMention(mention="warfarin", type="drug"),
        ],
    )
    delta = link_entities_node(state, linker)
    assert len(delta["ambiguous"]) == 1
    assert delta["ambiguous"][0].mention == "brahmi"
    assert "Bacopa monnieri" in delta["ambiguous"][0].clarifying_question
    assert all(
        "bacopa" not in e.entity_id and "centella" not in e.entity_id for e in delta["linked"]
    )


def test_prompt_versioning_and_llm_cache(tmp_path: Path) -> None:
    ver, body = load_prompt("parse_input")
    assert ver == "1.0"
    assert "mentions" in body

    calls = 0

    def counting_fn(**_: Any) -> Any:
        nonlocal calls
        calls += 1
        return _mock_raw_resp(json.dumps({"mentions": []}))

    llm = LLMClient(cache_dir=tmp_path, completion_fn=counting_fn)
    r1 = llm.complete(system_prompt="sys", user_prompt="usr")
    r2 = llm.complete(system_prompt="sys", user_prompt="usr")
    assert calls == 1
    assert r1.cached is False
    assert r2.cached is True
