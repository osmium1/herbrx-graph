"""Deterministic rule-based severity grading driven by configs/grading.yaml."""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

from herbrx.grading.evidence import EvidenceLevel
from herbrx.grading.pk_models import PkResult

GRADING_CONFIG_DEFAULT = Path("configs/grading.yaml")


class SeverityTier(StrEnum):
    """Ordered severity tiers from highest to lowest."""

    CRITICAL = "CRITICAL"
    MAJOR = "MAJOR"
    MODERATE = "MODERATE"
    MINOR = "MINOR"
    THEORETICAL = "THEORETICAL"
    NO_KNOWN_INTERACTION = "NO_KNOWN_INTERACTION"


SEVERITY_RANK: dict[SeverityTier, int] = {
    SeverityTier.CRITICAL: 5,
    SeverityTier.MAJOR: 4,
    SeverityTier.MODERATE: 3,
    SeverityTier.MINOR: 2,
    SeverityTier.THEORETICAL: 1,
    SeverityTier.NO_KNOWN_INTERACTION: 0,
}


class GradingConfig(BaseModel):
    """Validated grading thresholds and rules loaded from configs/grading.yaml."""

    auc_ratio_major: float = 5.0
    auc_ratio_moderate: float = 2.0
    auc_ratio_minor: float = 1.25
    nti_escalates_moderate_to_major: bool = True
    in_vitro_cap_tier: SeverityTier = SeverityTier.THEORETICAL
    predicted_cap_tier: SeverityTier = SeverityTier.THEORETICAL
    show_by_default_min_tier: SeverityTier = SeverityTier.MINOR


@lru_cache(maxsize=4)
def load_grading_config(path: Path = GRADING_CONFIG_DEFAULT) -> GradingConfig:
    """Load GradingConfig from YAML."""
    if not path.exists():
        return GradingConfig()
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    rules = raw.get("severity_rules", {})
    return GradingConfig(
        auc_ratio_major=float(rules.get("auc_ratio_major", 5.0)),
        auc_ratio_moderate=float(rules.get("auc_ratio_moderate", 2.0)),
        auc_ratio_minor=float(rules.get("auc_ratio_minor", 1.25)),
        nti_escalates_moderate_to_major=bool(rules.get("nti_escalates_moderate_to_major", True)),
        in_vitro_cap_tier=SeverityTier(rules.get("in_vitro_cap_tier", "THEORETICAL")),
        predicted_cap_tier=SeverityTier(rules.get("predicted_cap_tier", "THEORETICAL")),
        show_by_default_min_tier=SeverityTier(rules.get("show_by_default_min_tier", "MINOR")),
    )


class InteractionFinding(BaseModel):
    """Input finding to be graded deterministically."""

    agent_id: str
    drug_id: str
    evidence_level: EvidenceLevel
    evidence_ids: list[str] = Field(default_factory=list)
    mechanism_path: str = ""
    is_nti: bool = False
    contraindicated_in_label: bool = False
    auc_ratio: float | None = None
    direction: Literal["increase", "decrease", "unknown", "none"] = "unknown"
    interaction_exists: bool = True
    pk_results: list[PkResult] = Field(default_factory=list)


class GradedFinding(BaseModel):
    """Deterministic graded output with rationale and provenance."""

    agent_id: str
    drug_id: str
    severity: SeverityTier
    best_evidence: EvidenceLevel
    rationale: list[str] = Field(default_factory=list)
    mechanism_paths: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    show_by_default: bool
    conflict: bool = False


def severity_rank(tier: SeverityTier) -> int:
    """Return integer rank for a SeverityTier."""
    return SEVERITY_RANK[tier]


def _cap_tier(tier: SeverityTier, cap: SeverityTier) -> SeverityTier:
    return cap if severity_rank(tier) > severity_rank(cap) else tier


def grade(
    finding: InteractionFinding,
    config: GradingConfig | None = None,
) -> GradedFinding:
    """Deterministically grade a single InteractionFinding according to configs/grading.yaml."""
    cfg = config or load_grading_config()
    rationale: list[str] = []

    if not finding.interaction_exists:
        tier = SeverityTier.NO_KNOWN_INTERACTION
        rationale.append("No documented interaction found -> NO_KNOWN_INTERACTION")
    elif finding.contraindicated_in_label:
        tier = SeverityTier.CRITICAL
        rationale.append("Label contraindication -> CRITICAL")
    elif finding.evidence_level in {EvidenceLevel.IN_VITRO, EvidenceLevel.PREDICTED}:
        cap = (
            cfg.in_vitro_cap_tier
            if finding.evidence_level == EvidenceLevel.IN_VITRO
            else cfg.predicted_cap_tier
        )
        tier = cap
        rationale.append(f"{finding.evidence_level.value}-only evidence capped at {cap.value}")
        if any(pk.status == "EXPOSURE_UNQUANTIFIED" for pk in finding.pk_results):
            rationale.append("PK exposure unquantified -> capped at THEORETICAL")
        elif any(pk.flagged is True for pk in finding.pk_results):
            rationale.append("Static PK model flagged mechanistic potential")
    elif finding.evidence_level == EvidenceLevel.HUMAN_PK_STUDY:
        if finding.auc_ratio is not None and finding.auc_ratio > 0:
            fold = finding.auc_ratio if finding.auc_ratio >= 1.0 else (1.0 / finding.auc_ratio)
            if fold >= cfg.auc_ratio_major:
                tier = SeverityTier.MAJOR
                rationale.append(
                    f"HUMAN_PK_STUDY fold-change {fold:.2f} >= {cfg.auc_ratio_major} -> MAJOR"
                )
            elif fold >= cfg.auc_ratio_moderate:
                tier = SeverityTier.MODERATE
                rationale.append(
                    f"HUMAN_PK_STUDY fold-change {fold:.2f} >= {cfg.auc_ratio_moderate} -> MODERATE"
                )
            elif fold >= cfg.auc_ratio_minor:
                tier = SeverityTier.MINOR
                rationale.append(
                    f"HUMAN_PK_STUDY fold-change {fold:.2f} >= {cfg.auc_ratio_minor} -> MINOR"
                )
            else:
                tier = SeverityTier.NO_KNOWN_INTERACTION
                rationale.append(
                    f"HUMAN_PK_STUDY fold-change {fold:.2f} < {cfg.auc_ratio_minor} "
                    "-> NO_KNOWN_INTERACTION"
                )
        else:
            tier = SeverityTier.MODERATE
            rationale.append("HUMAN_PK_STUDY without quantified AUC ratio -> MODERATE")
    elif finding.evidence_level == EvidenceLevel.HUMAN_CLINICAL:
        tier = SeverityTier.MODERATE
        rationale.append("HUMAN_CLINICAL evidence -> MODERATE")
    elif finding.evidence_level == EvidenceLevel.LABEL:
        tier = SeverityTier.MODERATE
        rationale.append("FDA/DailyMed LABEL interaction -> MODERATE")
    elif finding.evidence_level in {
        EvidenceLevel.CASE_REPORT,
        EvidenceLevel.FAERS_CAERS_SIGNAL,
    }:
        tier = SeverityTier.MINOR
        rationale.append(f"{finding.evidence_level.value} evidence -> MINOR")
    else:
        tier = SeverityTier.THEORETICAL
        rationale.append("Default fallback -> THEORETICAL")

    # Apply NTI escalation: MODERATE -> MAJOR
    if finding.is_nti and tier == SeverityTier.MODERATE and cfg.nti_escalates_moderate_to_major:
        tier = SeverityTier.MAJOR
        rationale.append("NTI drug escalation: MODERATE -> MAJOR")

    # Re-enforce non-clinical cap if needed
    if finding.evidence_level == EvidenceLevel.IN_VITRO:
        tier = _cap_tier(tier, cfg.in_vitro_cap_tier)
    elif finding.evidence_level == EvidenceLevel.PREDICTED:
        tier = _cap_tier(tier, cfg.predicted_cap_tier)

    show_by_default = severity_rank(tier) >= severity_rank(cfg.show_by_default_min_tier)
    mech_paths = [finding.mechanism_path] if finding.mechanism_path else []

    return GradedFinding(
        agent_id=finding.agent_id,
        drug_id=finding.drug_id,
        severity=tier,
        best_evidence=finding.evidence_level,
        rationale=rationale,
        mechanism_paths=mech_paths,
        evidence_ids=sorted(set(finding.evidence_ids)),
        show_by_default=show_by_default,
        conflict=False,
    )
