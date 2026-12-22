"""Typed Pydantic state for the 7-step HerbRx LangGraph pipeline."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

from herbrx.grading.severity import GradedFinding
from herbrx.vector.search import SearchHit


def _append_trace(existing: list[TraceEvent], new: list[TraceEvent]) -> list[TraceEvent]:
    return [*existing, *new]


class ParsedMention(BaseModel):
    """Surface mention extracted by parse_input (no IDs)."""

    mention: str
    type: Literal["drug", "botanical", "food", "supplement"]


class LinkedEntity(BaseModel):
    """Canonical entity resolved by EntityLinker."""

    mention: str
    entity_id: str
    canonical_name: str
    entity_type: str
    score: float
    method: str


class AmbiguousMention(BaseModel):
    """Ambiguous mention requiring user clarification."""

    mention: str
    candidates: list[LinkedEntity] = Field(default_factory=list)
    clarifying_question: str


class PairExplanation(BaseModel):
    """Structured explanation for one (agent, drug) pair."""

    agent_id: str
    drug_id: str
    stated_severity: str
    summary: str
    cited_ids: list[str] = Field(default_factory=list)


class StructuredAnswer(BaseModel):
    """Final user-facing structured answer."""

    pairs: list[PairExplanation] = Field(default_factory=list)
    questions_to_ask_pharmacist: list[str] = Field(default_factory=list)
    skipped_ambiguous: list[str] = Field(default_factory=list)
    unlinked_mentions: list[str] = Field(default_factory=list)
    clarifying_questions: list[str] = Field(default_factory=list)
    notice: str = (
        "Educational research prototype, not medical advice. "
        "Consult a qualified healthcare professional before making medication decisions."
    )


class VerificationResult(BaseModel):
    """Outcome of the verify node."""

    passed: bool
    used_fallback: bool = False
    retries: int = 0
    failures: list[str] = Field(default_factory=list)


class TraceEvent(BaseModel):
    """Per-node execution timing record."""

    node: str
    duration_ms: float
    detail: str = ""


class PipelineState(BaseModel):
    """Full LangGraph state for HerbRx interaction checking."""

    raw_input: str
    mentions: list[ParsedMention] = Field(default_factory=list)
    linked: list[LinkedEntity] = Field(default_factory=list)
    unlinked: list[str] = Field(default_factory=list)
    ambiguous: list[AmbiguousMention] = Field(default_factory=list)
    graph_findings: list[dict[str, Any]] = Field(default_factory=list)
    literature_hits: list[SearchHit] = Field(default_factory=list)
    graded: list[GradedFinding] = Field(default_factory=list)
    answer: StructuredAnswer | None = None
    verification: VerificationResult | None = None
    trace: Annotated[list[TraceEvent], _append_trace] = Field(default_factory=list)
    early_exit: bool = False
