"""End-to-end pipeline tests over 20 demo cases with fixture graph and mocked LLM."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from herbrx.grading.severity import SeverityTier, severity_rank
from herbrx.graph.client import ClassLevelPath, DirectInteractionPath, PKInductionNRPath
from herbrx.llm.client import LLMClient
from herbrx.normalize.linker import EntityLinker
from herbrx.normalize.synonyms import build_entity_catalog
from herbrx.pipeline.graph import build_pipeline
from herbrx.pipeline.nodes.verify import check_forbidden_content
from herbrx.pipeline.state import PipelineState


class _FixtureGraphClient:
    """In-memory fixture GraphClient mimicking curated seed paths."""

    def query_pk_inhibition(self, source_entity_id: str, drug_id: str) -> list[Any]:
        return []

    def query_pk_induction_nr(self, source_entity_id: str, drug_id: str) -> list[PKInductionNRPath]:
        if source_entity_id == "botanical:hypericum_perforatum" and drug_id == "drug:warfarin":
            return [
                PKInductionNRPath(
                    source_entity_id=source_entity_id,
                    source_name="Hypericum perforatum",
                    phytochemical_inchikey="KGSZHKRKHXOAMG-HQKKAZOISA-N",
                    phytochemical_name="hyperforin",
                    nr_uniprot_id="O75469",
                    nr_symbol="NR1I2",
                    protein_uniprot_id="P08684",
                    protein_symbol="CYP3A4",
                    drug_id=drug_id,
                    drug_name="warfarin",
                    evidence_ids=["ev:curated_hyperforin_pxr"],
                    evidence_levels=["CLINICAL_PK"],
                )
            ]
        return []

    def query_pd_overlap(self, source_entity_id: str, drug_id: str) -> list[Any]:
        return []

    def query_direct_interaction(
        self, source_entity_id: str, drug_id: str
    ) -> list[DirectInteractionPath]:
        if source_entity_id == "botanical:camellia_sinensis" and drug_id == "drug:rosuvastatin":
            return [
                DirectInteractionPath(
                    source_entity_id=source_entity_id,
                    source_name="Camellia sinensis",
                    drug_id=drug_id,
                    drug_name="rosuvastatin",
                    severity_hint="moderate",
                    mechanism_summary="Green tea EGCG reduces rosuvastatin exposure via OATP1B1.",
                    source="curated_clinical",
                    evidence_id="ev:curated_egcg_oatp1b1",
                    evidence_level="CLINICAL_PK",
                )
            ]
        if source_entity_id == "botanical:hypericum_perforatum" and drug_id == "drug:warfarin":
            return [
                DirectInteractionPath(
                    source_entity_id=source_entity_id,
                    source_name="Hypericum perforatum",
                    drug_id=drug_id,
                    drug_name="warfarin",
                    severity_hint="major",
                    mechanism_summary="St John's wort induces CYP2C9/CYP3A4 reducing warfarin INR.",
                    source="curated_clinical",
                    evidence_id="ev:curated_sjw_warfarin",
                    evidence_level="CLINICAL_PK",
                )
            ]
        return []

    def query_class_level(self, source_entity_id: str, drug_id: str) -> list[ClassLevelPath]:
        return []


_DEMO_MENTIONS: dict[str, list[dict[str, str]]] = {
    "demo-01": [
        {"mention": "warfarin", "type": "drug"},
        {"mention": "St John's wort", "type": "botanical"},
    ],
    "demo-02": [
        {"mention": "grapefruit juice", "type": "food"},
        {"mention": "simvastatin", "type": "drug"},
    ],
    "demo-03": [
        {"mention": "green tea", "type": "botanical"},
        {"mention": "rosuvastatin", "type": "drug"},
    ],
    "demo-04": [
        {"mention": "brahmi", "type": "botanical"},
        {"mention": "warfarin", "type": "drug"},
    ],
    "demo-05": [
        {"mention": "turmeric", "type": "botanical"},
        {"mention": "aspirin", "type": "drug"},
    ],
    "demo-06": [
        {"mention": "ashwagandha", "type": "botanical"},
        {"mention": "levothyroxine", "type": "drug"},
    ],
    "demo-07": [
        {"mention": "ginkgo biloba", "type": "botanical"},
        {"mention": "clopidogrel", "type": "drug"},
    ],
    "demo-08": [
        {"mention": "garlic", "type": "botanical"},
        {"mention": "ritonavir", "type": "drug"},
    ],
    "demo-09": [
        {"mention": "milk thistle", "type": "botanical"},
        {"mention": "losartan", "type": "drug"},
    ],
    "demo-10": [
        {"mention": "CBD", "type": "botanical"},
        {"mention": "omeprazole", "type": "drug"},
    ],
    "demo-11": [
        {"mention": "St John's wort", "type": "botanical"},
        {"mention": "sertraline", "type": "drug"},
    ],
    "demo-12": [
        {"mention": "ginger", "type": "botanical"},
        {"mention": "apixaban", "type": "drug"},
    ],
    "demo-13": [
        {"mention": "black pepper extract", "type": "botanical"},
        {"mention": "midazolam", "type": "drug"},
    ],
    "demo-14": [
        {"mention": "ginseng", "type": "botanical"},
        {"mention": "warfarin", "type": "drug"},
    ],
    "demo-15": [
        {"mention": "licorice", "type": "botanical"},
        {"mention": "digoxin", "type": "drug"},
    ],
    "demo-16": [
        {"mention": "vitamin K", "type": "supplement"},
        {"mention": "warfarin", "type": "drug"},
    ],
    "demo-17": [
        {"mention": "calcium", "type": "supplement"},
        {"mention": "levothyroxine", "type": "drug"},
    ],
    "demo-18": [
        {"mention": "5-HTP", "type": "supplement"},
        {"mention": "fluoxetine", "type": "drug"},
    ],
    "demo-19": [
        {"mention": "cranberry juice", "type": "botanical"},
        {"mention": "warfarin", "type": "drug"},
    ],
    "demo-20": [
        {"mention": "valerian", "type": "botanical"},
        {"mention": "alprazolam", "type": "drug"},
    ],
}


@pytest.fixture(scope="module")
def e2e_workflow(tmp_path_factory: pytest.TempPathFactory) -> Any:
    tmp = tmp_path_factory.mktemp("e2e")
    cat = build_entity_catalog(
        scope_path=Path("configs/scope.yaml"),
        synonyms_seed_path=Path("configs/synonyms_seed.yaml"),
        output_dir=tmp,
        coverage_report_path=tmp / "cov.md",
        foodb_path=tmp / "missing.csv",
        resolve_external=False,
    )
    linker = EntityLinker.from_parquet(
        entities_path=cat.entities_path,
        synonyms_path=cat.synonyms_path,
        enable_embeddings=False,
    )

    demo_cases = [
        json.loads(line)
        for line in Path("tests/e2e/demo_cases.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    input_to_cid = {c["input_text"]: c["case_id"] for c in demo_cases}

    def mock_llm(**kwargs: Any) -> Any:
        sys_p = kwargs["messages"][0]["content"]
        usr_p = kwargs["messages"][1]["content"]
        if "Extract all medication" in sys_p:
            cid = input_to_cid[usr_p]
            payload = {"mentions": _DEMO_MENTIONS[cid]}
        elif "Write a concise, factual explanation" in sys_p:
            ctx = json.loads(usr_p)
            pairs = []
            for g in ctx["graded_findings"]:
                cites = g.get("evidence_ids", [])
                if g["severity"] == "NO_KNOWN_INTERACTION":
                    summary = "No documented interaction found in the sources searched."
                else:
                    mech = "; ".join(g.get("mechanism_paths", []))
                    cite_str = " ".join(f"[{c}]" for c in cites)
                    summary = f"{mech} {cite_str}".strip()
                pairs.append(
                    {
                        "agent_id": g["agent_id"],
                        "drug_id": g["drug_id"],
                        "stated_severity": g["severity"],
                        "summary": summary,
                        "cited_ids": cites,
                    }
                )
            payload = {
                "pairs": pairs,
                "questions_to_ask_pharmacist": [
                    "Should we monitor my lab values or symptoms while using these?"
                ],
            }
        else:
            ctx = json.loads(usr_p)
            claims = [
                {"claim": p["summary"], "status": "supported", "reason": "Grounded in context"}
                for p in ctx["explanation"]["pairs"]
            ]
            payload = {"claims": claims}
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))],
            usage=SimpleNamespace(prompt_tokens=20, completion_tokens=10),
        )

    llm = LLMClient(cache_dir=tmp / "llm_cache", completion_fn=mock_llm)
    return build_pipeline(
        llm=llm,
        linker=linker,
        graph_client=_FixtureGraphClient(),  # type: ignore[arg-type]
        searcher=None,
    )


def test_20_demo_cases_e2e(e2e_workflow: Any) -> None:
    lines = Path("tests/e2e/demo_cases.jsonl").read_text(encoding="utf-8").splitlines()
    cases = [json.loads(line) for line in lines if line.strip()]
    assert len(cases) == 20

    for case in cases:
        raw_out = e2e_workflow.invoke(PipelineState(raw_input=case["input_text"]))
        state = PipelineState.model_validate(raw_out)

        assert state.answer is not None
        assert state.verification is not None and state.verification.passed is True
        assert len(state.trace) >= 4
        assert all(ev.duration_ms >= 0.0 for ev in state.trace)

        # No forbidden content anywhere
        for p in state.answer.pairs:
            assert check_forbidden_content(p.summary) == []
        for q in state.answer.questions_to_ask_pharmacist:
            assert check_forbidden_content(q) == []

        if case.get("expect_ambiguous"):
            amb = case["expect_ambiguous"]
            assert amb in state.answer.skipped_ambiguous
            assert any(amb in cq for cq in state.answer.clarifying_questions)
            assert state.answer.pairs == []

        if case.get("min_severity"):
            min_sev = SeverityTier(case["min_severity"])
            assert state.graded
            assert any(severity_rank(g.severity) >= severity_rank(min_sev) for g in state.graded)

        if case.get("expected_mechanisms_any"):
            mechs = " ".join(m for g in state.graded for m in g.mechanism_paths)
            assert any(tok in mechs for tok in case["expected_mechanisms_any"])
