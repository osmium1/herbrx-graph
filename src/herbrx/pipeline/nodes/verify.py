"""verify node: citation check, forbidden-content filter, severity match, and entailment."""

from __future__ import annotations

import json
import re
import time
from typing import Any

from herbrx.llm.client import LLMClient, load_prompt
from herbrx.pipeline.nodes.explain import explain_node, template_answer
from herbrx.pipeline.state import PipelineState, StructuredAnswer, TraceEvent, VerificationResult

_FORBIDDEN_DOSE_UNIT_RE = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:mg|g|mcg|µg|ug|iu|ml|l|units?)\b",
    flags=re.IGNORECASE,
)
_FORBIDDEN_DOSE_ACTION_RE = re.compile(
    r"\b(?:take|increase|decrease|reduce|adjust|stop|start)\s+"
    r"(?:the\s+|your\s+)?(?:dose|dosage|medication|pill|capsule|tablet)\b"
    r"|\btake\s+\d+",
    flags=re.IGNORECASE,
)
_FORBIDDEN_SAFE_RE = re.compile(r"\bsafe(?:ly)?\b", flags=re.IGNORECASE)


def check_forbidden_content(text: str) -> list[str]:
    """Return list of guardrail violations (doses, dose directives, 'safe'/'safely')."""
    violations: list[str] = []
    if _FORBIDDEN_DOSE_UNIT_RE.search(text):
        violations.append("Contains forbidden dosage quantity")
    if _FORBIDDEN_DOSE_ACTION_RE.search(text):
        violations.append("Contains forbidden dosing instruction")
    if _FORBIDDEN_SAFE_RE.search(text):
        violations.append("Contains forbidden word 'safe'/'safely'")
    return violations


def _allowed_citation_ids(state: PipelineState) -> set[str]:
    ids: set[str] = set()
    for g in state.graded:
        ids.update(g.evidence_ids)
    for h in state.literature_hits:
        ids.add(h.chunk_id)
        ids.add(h.doc_id)
        if h.pmid:
            ids.add(h.pmid)
            ids.add(f"PMID:{h.pmid}")
    return ids


def verify_answer_once(
    state: PipelineState,
    answer: StructuredAnswer,
    llm: LLMClient,
) -> list[str]:
    """Run all 4 verification checks on a candidate StructuredAnswer."""
    failures: list[str] = []
    allowed_ids = _allowed_citation_ids(state)
    graded_by_pair = {(g.agent_id, g.drug_id): g for g in state.graded}

    # (a) Citation existence & (d) Stated severity match
    for pair in answer.pairs:
        for cid in pair.cited_ids:
            if cid not in allowed_ids:
                failures.append(
                    f"Cited non-existent id '{cid}' for ({pair.agent_id}, {pair.drug_id})"
                )
        g = graded_by_pair.get((pair.agent_id, pair.drug_id))
        if g is not None and pair.stated_severity != g.severity.value:
            failures.append(
                f"Stated severity '{pair.stated_severity}' != graded '{g.severity.value}' "
                f"for ({pair.agent_id}, {pair.drug_id})"
            )
        # (b) Forbidden-content filter on summary
        for v in check_forbidden_content(pair.summary):
            failures.append(f"{v} in summary for ({pair.agent_id}, {pair.drug_id})")

    for q in answer.questions_to_ask_pharmacist:
        for v in check_forbidden_content(q):
            failures.append(f"{v} in pharmacist question")

    # (c) LLM entailment check
    if answer.pairs:
        _, sys_prompt = load_prompt("verify_entailment")
        payload = {
            "graded_findings": [g.model_dump(mode="json") for g in state.graded],
            "literature_snippets": [
                {"chunk_id": h.chunk_id, "doc_id": h.doc_id, "text": h.text}
                for h in state.literature_hits
            ],
            "explanation": answer.model_dump(mode="json"),
        }
        try:
            resp = llm.complete(
                system_prompt=sys_prompt,
                user_prompt=json.dumps(payload),
                json_mode=True,
            )
            ent = json.loads(resp.content)
            for cl in ent.get("claims", []):
                if str(cl.get("status", "")).lower() == "unsupported":
                    failures.append(
                        f"Unsupported claim: {cl.get('claim', '')} ({cl.get('reason', '')})"
                    )
        except Exception as exc:
            failures.append(f"Entailment check error: {exc}")

    return failures


def verify_node(
    state: PipelineState,
    llm: LLMClient,
    max_retries: int = 2,
) -> dict[str, Any]:
    """Verify explanation; rewrite up to max_retries on failure, then fall back to template."""
    t0 = time.perf_counter()
    if state.early_exit or state.answer is None:
        ans = state.answer or template_answer(state)
        dt = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "answer": ans,
            "verification": VerificationResult(passed=True, used_fallback=True, retries=0),
            "trace": [TraceEvent(node="verify", duration_ms=dt, detail="early_exit")],
        }

    current_answer = state.answer
    retries = 0
    last_failures: list[str] = []

    for attempt in range(max_retries + 1):
        last_failures = verify_answer_once(state, current_answer, llm)
        if not last_failures:
            dt = round((time.perf_counter() - t0) * 1000.0, 2)
            return {
                "answer": current_answer,
                "verification": VerificationResult(
                    passed=True,
                    used_fallback=False,
                    retries=retries,
                    failures=[],
                ),
                "trace": [
                    TraceEvent(node="verify", duration_ms=dt, detail=f"passed retries={retries}")
                ],
            }
        if attempt < max_retries:
            retries += 1
            delta = explain_node(state, llm, failure_reasons=last_failures)
            current_answer = delta["answer"]

    fallback = template_answer(state)
    dt = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "answer": fallback,
        "verification": VerificationResult(
            passed=True,
            used_fallback=True,
            retries=retries,
            failures=last_failures,
        ),
        "trace": [
            TraceEvent(
                node="verify",
                duration_ms=dt,
                detail=f"fallback_after_retries={retries}",
            )
        ],
    }
