"""Pydantic schema for HerbRx gold evaluation cases."""

from __future__ import annotations

from datetime import date
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class GoldCategory(StrEnum):
    """Evaluation case categories."""

    HIGH_RISK = "HIGH_RISK"
    MULTI_HOP_NOVEL = "MULTI_HOP_NOVEL"
    NO_DOC_INTERACTION = "NO_DOC_INTERACTION"
    NOISY_INPUT = "NOISY_INPUT"
    PD_CLASS = "PD_CLASS"


class AgentType(StrEnum):
    """Supported agent types in gold cases."""

    BOTANICAL = "botanical"
    FOOD = "food"
    SUPPLEMENT = "supplement"
    DRUG = "drug"
    PROTEIN = "protein"
    DRUG_CLASS = "drug_class"


class SeverityTier(StrEnum):
    """Ordered severity tiers for deterministic grading and gold evaluation."""

    NO_DOCUMENTED_INTERACTION = "no_documented_interaction"
    MINOR = "minor"
    MODERATE = "moderate"
    MAJOR = "major"
    CONTRAINDICATED = "contraindicated"


SEVERITY_ORDER: list[SeverityTier] = [
    SeverityTier.NO_DOCUMENTED_INTERACTION,
    SeverityTier.MINOR,
    SeverityTier.MODERATE,
    SeverityTier.MAJOR,
    SeverityTier.CONTRAINDICATED,
]


class LabelStatus(StrEnum):
    """Annotation workflow status."""

    UNLABELED = "unlabeled"
    LABELED_A = "labeled_a"
    ADJUDICATED = "adjudicated"
    LLM_LABELED = "llm_labeled"


class GoldBin(StrEnum):
    """Three-bin gold label; engine tiers collapse onto these."""

    SEVERE = "SEVERE"
    MODERATE = "MODERATE"
    NONE_DOCUMENTED = "NONE_DOCUMENTED"


class SplitType(StrEnum):
    """Dataset split."""

    DEV = "dev"
    TEST = "test"


class GoldAgent(BaseModel):
    """A single agent mention in a gold case."""

    model_config = ConfigDict(extra="forbid")

    mention: str = Field(..., min_length=1)
    type: AgentType


class ExpectedOutcome(BaseModel):
    """Expected interaction outcome for a gold case."""

    model_config = ConfigDict(extra="forbid")

    interaction_exists: bool | None = None
    severity_tier: SeverityTier | None = None
    gold_bin: GoldBin | None = None
    mechanism_proteins: list[str] = Field(default_factory=list)
    nti_drug: bool | None = None


class GoldCitation(BaseModel):
    """Citation metadata (no copied source text permitted)."""

    model_config = ConfigDict(extra="forbid")

    source: str = Field(..., min_length=1)
    id_or_url: str = Field(..., min_length=1)
    retrieved_date: date
    url: str | None = None
    pmid: int | None = None
    title: str | None = None


class LabelerAnnotation(BaseModel):
    """Independent annotation from a single labeler for agreement tracking."""

    model_config = ConfigDict(extra="forbid")

    labeler_id: str | None = None
    interaction_exists: bool | None = None
    severity_tier: SeverityTier | None = None
    notes: str = ""


class GoldCase(BaseModel):
    """Top-level gold evaluation case record."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(..., min_length=1)
    category: GoldCategory
    input_text: str = Field(..., min_length=1)
    agents: list[GoldAgent] = Field(..., min_length=1)
    expected: ExpectedOutcome = Field(default_factory=ExpectedOutcome)
    citations: list[GoldCitation] = Field(default_factory=list)
    label_status: LabelStatus = LabelStatus.UNLABELED
    labeler_a: LabelerAnnotation | None = None
    labeler_b: LabelerAnnotation | None = None
    notes: str = ""
    split: SplitType | None = None
    source_rating_text: str | None = None
    evidence_type: str | None = None
    preclinical_only: bool | None = None
    label_basis: str | None = None
    confidence: str | None = None
    inherits_from: str | None = None
