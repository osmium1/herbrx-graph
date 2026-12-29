"""explain node: LLM explanation grounded in GradedFinding + snippets, with template fallback."""

from __future__ import annotations

import json
import time
from typing import Any

from herbrx.grading.severity import SeverityTier
from herbrx.llm.client import LLMClient, load_prompt
from herbrx.pipeline.state import (
    PairExplanation,
    PipelineState,
    StructuredAnswer,
    TraceEvent,
)


def template_answer(state: PipelineState) -> StructuredAnswer:
    """Deterministic fallback answer built purely from graded findings and ambiguity state."""
    pairs: list[PairExplanation] = []
    for g in state.graded:
        if g.severity == SeverityTier.NO_KNOWN_INTERACTION:
            summary = "No documented interaction found in the sources searched."
        else:
            mech = "; ".join(g.mechanism_paths) if g.mechanism_paths else "Mechanism under review."
            cites = ", ".join(f"[{eid}]" for eid in g.evidence_ids)
            summary = (
                f"Graded severity: {g.severity.value} ({g.best_evidence.value}). "
                f"{mech} {cites}".strip()
            )
        pairs.append(
            PairExplanation(
                agent_id=g.agent_id,
                drug_id=g.drug_id,
                stated_severity=g.severity.value,
                summary=summary,
                cited_ids=list(g.evidence_ids),
            )
        )

    questions = [
        "Could any of these herbs or supplements affect how my prescription medications work?",
        "What monitoring or lab checks should we consider if I use these together?",
    ]
    return StructuredAnswer(
        pairs=pairs,
        questions_to_ask_pharmacist=questions,
        skipped_ambiguous=[a.mention for a in state.ambiguous],
        unlinked_mentions=list(state.unlinked),
        clarifying_questions=[a.clarifying_question for a in state.ambiguous],
    )


def explain_node(
    state: PipelineState,
    llm: LLMClient,
    failure_reasons: list[str] | None = None,
) -> dict[str, Any]:
    """Generate a grounded structured explanation from GradedFinding and literature hits."""
    t0 = time.perf_counter()

    if state.early_exit or not state.graded:
        ans = template_answer(state)
        if state.early_exit and not ans.clarifying_questions:
            ans.clarifying_questions.append(
                "Please specify at least one herb/food/supplement and one medication to check."
            )
        dt = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "answer": ans,
            "trace": [TraceEvent(node="explain", duration_ms=dt, detail="early_exit_template")],
        }

    _, system_prompt = load_prompt("explain")
    context_payload: dict[str, Any] = {
        "graded_findings": [g.model_dump(mode="json") for g in state.graded],
        "literature_snippets": [
            {
                "chunk_id": h.chunk_id,
                "doc_id": h.doc_id,
                "source": h.source,
                "section": h.section,
                "text": h.text,
            }
            for h in state.literature_hits
        ],
    }
    if failure_reasons:
        context_payload["previous_verification_failures"] = failure_reasons

    resp = llm.complete(
        system_prompt=system_prompt,
        user_prompt=json.dumps(context_payload),
        json_mode=True,
    )
    data = json.loads(resp.content)
    pairs = [PairExplanation.model_validate(p) for p in data.get("pairs", [])]
    questions = [str(q) for q in data.get("questions_to_ask_pharmacist", [])]

    ans = StructuredAnswer(
        pairs=pairs,
        questions_to_ask_pharmacist=questions,
        skipped_ambiguous=[a.mention for a in state.ambiguous],
        unlinked_mentions=list(state.unlinked),
        clarifying_questions=[a.clarifying_question for a in state.ambiguous],
    )
    dt = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "answer": ans,
        "trace": [TraceEvent(node="explain", duration_ms=dt, detail=f"pairs={len(pairs)}")],
    }
