"""Evidence level hierarchy and deterministic ordering."""

from __future__ import annotations

from collections.abc import Iterable
from enum import StrEnum


class EvidenceLevel(StrEnum):
    """Ordered evidence levels from strongest clinical PK to predicted."""

    HUMAN_PK_STUDY = "HUMAN_PK_STUDY"
    HUMAN_CLINICAL = "HUMAN_CLINICAL"
    LABEL = "LABEL"
    CASE_REPORT = "CASE_REPORT"
    FAERS_CAERS_SIGNAL = "FAERS_CAERS_SIGNAL"
    IN_VITRO = "IN_VITRO"
    PREDICTED = "PREDICTED"


EVIDENCE_RANK: dict[EvidenceLevel, int] = {
    EvidenceLevel.HUMAN_PK_STUDY: 7,
    EvidenceLevel.HUMAN_CLINICAL: 6,
    EvidenceLevel.LABEL: 5,
    EvidenceLevel.CASE_REPORT: 4,
    EvidenceLevel.FAERS_CAERS_SIGNAL: 3,
    EvidenceLevel.IN_VITRO: 2,
    EvidenceLevel.PREDICTED: 1,
}


def evidence_rank(level: EvidenceLevel) -> int:
    """Return integer strength rank (higher = stronger evidence)."""
    return EVIDENCE_RANK[level]


def best_evidence(levels: Iterable[EvidenceLevel]) -> EvidenceLevel | None:
    """Return the strongest EvidenceLevel from an iterable, or None if empty."""
    items = list(levels)
    if not items:
        return None
    return max(items, key=evidence_rank)
