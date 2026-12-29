"""Deterministically turn input_A.jsonl + output_B.jsonl into gold.jsonl (no web, no LLM).

Rules (see eval/gold/BUILD_REPORT.md for the outcome of the last run):
- B lines whose case_id is not in A are skipped; the trailing summary line is ignored.
- LABELED B cases become ``llm_labeled`` gold cases, labels copied verbatim.
- UNCLEAR B cases are dropped, except NO_DOC cases whose PubMed searches (>= 2) all came
  back empty (``found=false``); those are promoted to NONE_DOCUMENTED with low confidence.
- Rejections: schema errors, duplicate case_ids, or citations outside the allowed domains.
- ``nti_drug`` comes only from configs/scope.yaml.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlparse

import typer
import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from eval.gold.schema import (
    AgentType,
    ExpectedOutcome,
    GoldAgent,
    GoldBin,
    GoldCase,
    GoldCategory,
    GoldCitation,
    LabelStatus,
)
from eval.gold.validate import split_for

app = typer.Typer(help="Build gold.jsonl from input_A.jsonl and output_B.jsonl.")

ALLOWED_CITATION_DOMAINS: frozenset[str] = frozenset(
    {"mskcc.org", "pubmed.ncbi.nlm.nih.gov", "ncbi.nlm.nih.gov", "hiv-druginteractions.org"}
)
NEVER_PROMOTE: frozenset[str] = frozenset({"gold-a-060"})
PROMOTION_MIN_PUBMED_SEARCHES = 2
PROMOTED_NOTE = "No documented interaction found in the PubMed searches run; MSK not checked."

CATEGORY_MAP: dict[str, GoldCategory] = {
    "HIGH_RISK": GoldCategory.HIGH_RISK,
    "MULTI_HOP_NOVEL": GoldCategory.MULTI_HOP_NOVEL,
    "NO_DOC": GoldCategory.NO_DOC_INTERACTION,
    "NO_DOC_INTERACTION": GoldCategory.NO_DOC_INTERACTION,
    "PD_CLASS": GoldCategory.PD_CLASS,
}

Outcome = Literal["gold", "promoted", "dropped", "rejected", "skipped"]


class BCitation(BaseModel):
    """Citation as written in output_B (supporting_quote is intentionally ignored)."""

    model_config = ConfigDict(extra="ignore")

    source: str
    url: str
    pmid: int | None = None
    title: str
    retrieved_date: date


class BSearch(BaseModel):
    """One logged search in output_B."""

    model_config = ConfigDict(extra="ignore")

    source: str
    query: str = ""
    found: bool


class BRecord(BaseModel):
    """One case line of output_B.jsonl."""

    model_config = ConfigDict(extra="ignore")

    case_id: str
    decision: Literal["LABELED", "UNCLEAR"]
    gold_bin: GoldBin | None = None
    interaction_exists: bool | None = None
    preclinical_only: bool = False
    source_rating_text: str | None = None
    evidence_type: str = "none"
    mechanism_proteins_named_by_source: list[str] = Field(default_factory=list)
    citations: list[BCitation] = Field(default_factory=list)
    searched: list[BSearch] = Field(default_factory=list)
    confidence: str = "medium"
    notes: str = ""


class LogEntry(BaseModel):
    """What happened to one case during the build."""

    case_id: str
    outcome: Outcome
    reason: str
    category: str | None = None
    agent: str | None = None
    drug: str | None = None


class BuildResult(BaseModel):
    """Gold cases plus the per-case build log."""

    cases: list[GoldCase]
    log: list[LogEntry]


def load_nti_map(scope_path: Path = Path("configs/scope.yaml")) -> dict[str, bool]:
    """Map lowercase drug name -> is_nti, read only from scope.yaml."""
    scope: dict[str, Any] = yaml.safe_load(scope_path.read_text(encoding="utf-8")) or {}
    return {
        str(d["name"]).strip().lower(): bool(d["is_nti"])
        for d in scope.get("drugs", [])
        if "name" in d and "is_nti" in d
    }


def citation_domain_ok(url: str) -> bool:
    """True if the URL host is one of the allowed domains (or a subdomain of one)."""
    host = (urlparse(url).hostname or "").lower()
    return any(host == d or host.endswith("." + d) for d in ALLOWED_CITATION_DOMAINS)


def should_promote(category: str, record: BRecord) -> bool:
    """NO_DOC + UNCLEAR + >=2 PubMed searches that all found nothing (and not excluded)."""
    if record.decision != "UNCLEAR" or category != "NO_DOC":
        return False
    if record.case_id in NEVER_PROMOTE:
        return False
    pubmed = [s for s in record.searched if s.source == "PubMed"]
    return len(pubmed) >= PROMOTION_MIN_PUBMED_SEARCHES and not any(s.found for s in pubmed)


def _label_basis(record: BRecord) -> str:
    sources = sorted({c.source.lower() for c in record.citations})
    return "_".join(sources) if sources else "searches_only"


def _to_gold(
    a: dict[str, Any],
    record: BRecord | None,
    nti: dict[str, bool],
    *,
    promoted: bool,
) -> GoldCase:
    agent = a["agent"]["canonical_name"]
    drug = a["drug"]["generic_name"]
    category = CATEGORY_MAP[a["category"]]
    if promoted or record is None:
        expected = ExpectedOutcome(
            interaction_exists=False,
            gold_bin=GoldBin.NONE_DOCUMENTED,
            nti_drug=nti.get(drug.strip().lower()),
        )
        return GoldCase(
            case_id=a["case_id"],
            category=category,
            input_text=f"I take {drug} and {agent}.",
            agents=[
                GoldAgent(mention=agent, type=AgentType(a["agent"]["type"])),
                GoldAgent(mention=drug, type=AgentType.DRUG),
            ],
            expected=expected,
            label_status=LabelStatus.LLM_LABELED,
            notes=PROMOTED_NOTE,
            evidence_type="none",
            preclinical_only=False,
            label_basis="pubmed_only",
            confidence="low",
        )
    citations = [
        GoldCitation(
            source=c.source,
            id_or_url=f"PMID:{c.pmid}" if c.pmid else c.url,
            retrieved_date=c.retrieved_date,
            url=c.url,
            pmid=c.pmid,
            title=c.title,
        )
        for c in record.citations
    ]
    return GoldCase(
        case_id=a["case_id"],
        category=category,
        input_text=f"I take {drug} and {agent}.",
        agents=[
            GoldAgent(mention=agent, type=AgentType(a["agent"]["type"])),
            GoldAgent(mention=drug, type=AgentType.DRUG),
        ],
        expected=ExpectedOutcome(
            interaction_exists=record.interaction_exists,
            gold_bin=record.gold_bin,
            mechanism_proteins=record.mechanism_proteins_named_by_source,
            nti_drug=nti.get(drug.strip().lower()),
        ),
        citations=citations,
        label_status=LabelStatus.LLM_LABELED,
        notes=record.notes,
        source_rating_text=record.source_rating_text,
        evidence_type=record.evidence_type,
        preclinical_only=record.preclinical_only,
        label_basis=_label_basis(record),
        confidence=record.confidence,
    )


def build_gold(
    a_path: Path = Path("eval/gold/input_A.jsonl"),
    b_path: Path = Path("eval/gold/output_B.jsonl"),
    scope_path: Path = Path("configs/scope.yaml"),
) -> BuildResult:
    """Apply the finalisation rules and return gold cases plus a per-case log."""
    a_by_id: dict[str, dict[str, Any]] = {}
    for line in a_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            a_by_id[row["case_id"]] = row
    nti = load_nti_map(scope_path)

    cases: list[GoldCase] = []
    log: list[LogEntry] = []
    seen: set[str] = set()

    for lineno, line in enumerate(b_path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError as exc:
            log.append(
                LogEntry(case_id=f"line-{lineno}", outcome="rejected", reason=f"JSON: {exc}")
            )
            continue
        if isinstance(raw, dict) and "summary" in raw and "case_id" not in raw:
            continue
        case_id = str(raw.get("case_id", f"line-{lineno}")) if isinstance(raw, dict) else "?"
        try:
            record = BRecord.model_validate(raw)
        except ValidationError as exc:
            log.append(
                LogEntry(
                    case_id=case_id,
                    outcome="rejected",
                    reason=f"schema: {exc.error_count()} error(s)",
                )
            )
            continue
        if record.case_id not in a_by_id:
            log.append(
                LogEntry(case_id=case_id, outcome="skipped", reason="case_id not in input_A")
            )
            continue
        a = a_by_id[record.case_id]
        info = {
            "category": a["category"],
            "agent": a["agent"]["canonical_name"],
            "drug": a["drug"]["generic_name"],
        }
        if record.case_id in seen:
            log.append(
                LogEntry(case_id=case_id, outcome="rejected", reason="duplicate case_id", **info)
            )
            continue
        seen.add(record.case_id)

        if record.decision == "LABELED":
            if record.gold_bin is None or record.interaction_exists is None:
                log.append(
                    LogEntry(
                        case_id=case_id,
                        outcome="rejected",
                        reason="schema: LABELED without gold_bin/interaction_exists",
                        **info,
                    )
                )
                continue
            bad = [c.url for c in record.citations if not citation_domain_ok(c.url)]
            if bad:
                log.append(
                    LogEntry(
                        case_id=case_id,
                        outcome="rejected",
                        reason=f"citation domain not allowed: {bad[0]}",
                        **info,
                    )
                )
                continue
            try:
                case = _to_gold(a, record, nti, promoted=False)
            except ValidationError as exc:
                log.append(
                    LogEntry(
                        case_id=case_id,
                        outcome="rejected",
                        reason=f"schema: {exc.error_count()} error(s)",
                        **info,
                    )
                )
                continue
            cases.append(case)
            log.append(
                LogEntry(case_id=case_id, outcome="gold", reason=record.gold_bin.value, **info)
            )
        elif should_promote(a["category"], record):
            cases.append(_to_gold(a, record, nti, promoted=True))
            log.append(
                LogEntry(
                    case_id=case_id,
                    outcome="promoted",
                    reason="NO_DOC, UNCLEAR, >=2 PubMed searches all found=false",
                    **info,
                )
            )
        else:
            log.append(
                LogEntry(
                    case_id=case_id,
                    outcome="dropped",
                    reason=f"UNCLEAR in B: {record.notes}".strip(),
                    **info,
                )
            )

    cases.sort(key=lambda c: c.case_id)
    return BuildResult(cases=cases, log=log)


def write_gold(cases: list[GoldCase], path: Path) -> None:
    """Write gold cases as JSONL (sorted by case_id)."""
    ordered = sorted(cases, key=lambda c: c.case_id)
    path.write_text("".join(c.model_dump_json() + "\n" for c in ordered), encoding="utf-8")


def read_gold(path: Path) -> list[GoldCase]:
    """Read gold.jsonl."""
    return [
        GoldCase.model_validate_json(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def cited_pmids(cases: list[GoldCase]) -> list[int]:
    """Sorted unique PMIDs cited anywhere in the gold set."""
    return sorted({c.pmid for case in cases for c in case.citations if c.pmid is not None})


def load_cited_pmids(path: Path = Path("eval/gold/gold_cited_pmids.txt")) -> set[int]:
    """PMIDs cited by gold (to exclude from retrieval during eval); empty if not generated yet."""
    if not path.exists():
        return set()
    return {int(x) for x in path.read_text(encoding="utf-8").split() if x.strip()}


def render_report(cases: list[GoldCase], log: list[LogEntry], seed: str) -> str:
    """Render BUILD_REPORT.md from the final gold set and the build log."""
    by_cat = Counter(c.category.value for c in cases)
    by_bin = Counter(c.expected.gold_bin.value for c in cases if c.expected.gold_bin)
    by_split = Counter(split_for(c, seed).value for c in cases)
    by_basis = Counter(c.label_basis or "-" for c in cases)
    outcomes = Counter(e.outcome for e in log)
    parents = [c for c in cases if c.inherits_from is None]
    noisy = [c for c in cases if c.inherits_from is not None]

    def table(title: str, counts: Counter[str]) -> list[str]:
        rows = [f"## {title}", "", "| value | cases |", "|---|---|"]
        rows += [f"| {k} | {v} |" for k, v in sorted(counts.items())]
        return [*rows, ""]

    lines = [
        "# Gold build report",
        "",
        "Generated by `eval/gold/finalise.py` + `eval/gold/make_noisy_variants.py` "
        "from `input_A.jsonl` and `output_B.jsonl`. No web or LLM calls; labels were not edited.",
        "",
        f"- Total gold cases: **{len(cases)}** ({len(parents)} base, {len(noisy)} noisy variants)",
        f"- B outcomes: {dict(sorted(outcomes.items()))}",
        "",
        *table("By category", by_cat),
        *table("By gold bin", by_bin),
        *table("By split (variants follow their parent)", by_split),
        *table("By label basis", by_basis),
    ]
    promoted = [e for e in log if e.outcome == "promoted"]
    dropped = [e for e in log if e.outcome == "dropped"]
    rejected = [e for e in log if e.outcome in ("rejected", "skipped")]
    lines += [f"## Promoted to NONE_DOCUMENTED ({len(promoted)})", ""]
    lines += ["| case | agent | drug |", "|---|---|---|"]
    lines += [f"| {e.case_id} | {e.agent} | {e.drug} |" for e in promoted]
    lines += ["", f"## Dropped ({len(dropped)})", "", "| case | category | agent | drug | why |"]
    lines += ["|---|---|---|---|---|"]
    lines += [
        f"| {e.case_id} | {e.category} | {e.agent} | {e.drug} | {e.reason.replace('|', '/')} |"
        for e in dropped
    ]
    lines += ["", f"## Rejected or skipped ({len(rejected)})", ""]
    lines += [f"- {e.case_id}: {e.outcome} ({e.reason})" for e in rejected] or ["- none"]
    lines += [
        "",
        "## Caveats",
        "",
        "- Promotion rule: `found=false` was recorded for every search of a case that ended "
        "UNCLEAR with no citation, so it only means *no citation was kept*, not that PubMed "
        "returned nothing. Promoted labels therefore rest on weak negative evidence "
        "(`label_basis=pubmed_only`, confidence low).",
        "- Most dropped cases were UNCLEAR because mskcc.org pages could not be read (page not "
        "found at a guessed slug, or a bot challenge on later requests), not because sources "
        "conflicted.",
        "- gold-a-055 carries a logged MSK search for slug `sweet-orange` that was never actually "
        "requested; output_B was committed unedited.",
        "- Gold labels are LLM-assisted from PubMed/MSK lookups and are indicative, not "
        "clinical-grade.",
        "",
    ]
    return "\n".join(lines)


@app.command()
def build(
    a_path: Annotated[Path, typer.Option()] = Path("eval/gold/input_A.jsonl"),
    b_path: Annotated[Path, typer.Option()] = Path("eval/gold/output_B.jsonl"),
    scope_path: Annotated[Path, typer.Option()] = Path("configs/scope.yaml"),
    gold_path: Annotated[Path, typer.Option()] = Path("eval/gold/gold.jsonl"),
    log_path: Annotated[Path, typer.Option()] = Path("eval/gold/build_log.json"),
) -> None:
    """Write gold.jsonl (base cases only) and build_log.json."""
    result = build_gold(a_path, b_path, scope_path)
    write_gold(result.cases, gold_path)
    log_path.write_text(
        json.dumps([e.model_dump() for e in result.log], indent=1) + "\n", encoding="utf-8"
    )
    counts = Counter(e.outcome for e in result.log)
    typer.echo(f"gold cases: {len(result.cases)} | outcomes: {dict(sorted(counts.items()))}")


@app.command()
def report(
    gold_path: Annotated[Path, typer.Option()] = Path("eval/gold/gold.jsonl"),
    log_path: Annotated[Path, typer.Option()] = Path("eval/gold/build_log.json"),
    report_path: Annotated[Path, typer.Option()] = Path("eval/gold/BUILD_REPORT.md"),
    pmids_path: Annotated[Path, typer.Option()] = Path("eval/gold/gold_cited_pmids.txt"),
    seed: Annotated[str, typer.Option()] = "herbrx-gold-v1",
) -> None:
    """Write BUILD_REPORT.md and gold_cited_pmids.txt from the current gold.jsonl."""
    cases = read_gold(gold_path)
    log = [LogEntry.model_validate(e) for e in json.loads(log_path.read_text(encoding="utf-8"))]
    report_path.write_text(render_report(cases, log, seed), encoding="utf-8")
    pmids = cited_pmids(cases)
    pmids_path.write_text("".join(f"{p}\n" for p in pmids), encoding="utf-8")
    typer.echo(f"report -> {report_path} | {len(pmids)} cited PMIDs -> {pmids_path}")


if __name__ == "__main__":
    app()
