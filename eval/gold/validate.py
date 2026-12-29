"""Validation, deterministic split assignment, and test-split freezing for gold.jsonl."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

import typer
import yaml

from eval.gold.schema import GoldBin, GoldCase, GoldCategory, LabelStatus, SplitType

app = typer.Typer(help="Validate and freeze the HerbRx gold evaluation set.")


def _load_yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def assign_split(case_id: str, seed: str = "herbrx-gold-v1") -> SplitType:
    """Deterministically assign dev (1/3) or test (2/3) via SHA-256 of seed:case_id."""
    digest = hashlib.sha256(f"{seed}:{case_id}".encode()).hexdigest()
    bucket = int(digest[:8], 16) % 3
    return SplitType.DEV if bucket == 0 else SplitType.TEST


def split_for(case: GoldCase, seed: str = "herbrx-gold-v1") -> SplitType:
    """Split of a case; noisy variants follow their parent so they never straddle dev/test."""
    return assign_split(case.inherits_from or case.case_id, seed=seed)


def compute_test_split_hash(cases: list[GoldCase], seed: str) -> str:
    """Compute canonical SHA-256 hash of all test-split cases."""
    test_records = []
    for case in sorted(cases, key=lambda c: c.case_id):
        split = case.split or split_for(case, seed=seed)
        if split == SplitType.TEST:
            normalized = case.model_copy(update={"split": split})
            test_records.append(normalized.model_dump(mode="json"))
    canonical = json.dumps(test_records, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def load_scope_mentions(
    scope_path: Path = Path("configs/scope.yaml"),
    synonyms_path: Path = Path("configs/synonyms_seed.yaml"),
) -> set[str]:
    """Collect all known canonical names and seed synonyms (lowercased)."""
    scope = _load_yaml(scope_path)
    allowed: set[str] = set()
    for section in ("botanicals", "foods", "supplements", "drugs", "drug_classes"):
        for item in scope.get(section, []):
            name = str(item.get("name", "")).strip().lower()
            if name:
                allowed.add(name)
            common = str(item.get("common_name", "")).strip().lower()
            if common:
                allowed.add(common)
    for item in scope.get("proteins", []):
        for key in ("symbol", "hgnc_symbol", "uniprot_id", "name"):
            val = str(item.get(key, "")).strip().lower()
            if val:
                allowed.add(val)

    if synonyms_path.exists():
        syn_cfg = _load_yaml(synonyms_path)
        for syn_list in (syn_cfg.get("synonyms") or {}).values():
            for syn in syn_list or []:
                allowed.add(str(syn).strip().lower())
        for amb_term in (syn_cfg.get("ambiguous") or {}).keys():
            allowed.add(str(amb_term).strip().lower())
    return allowed


@dataclass
class ValidationReport:
    """Result of validating gold.jsonl."""

    total_cases: int
    category_counts: dict[str, int]
    split_counts: dict[str, int]
    test_hash: str
    errors: list[str]


def validate_gold(
    gold_path: Path = Path("eval/gold/gold.jsonl"),
    scope_path: Path = Path("configs/scope.yaml"),
    eval_cfg_path: Path = Path("configs/eval.yaml"),
    synonyms_path: Path = Path("configs/synonyms_seed.yaml"),
    freeze_path: Path = Path("eval/gold/FROZEN.sha256"),
    strict_quotas: bool = False,
    unfreeze: bool = False,
) -> ValidationReport:
    """Validate gold.jsonl against schema, uniqueness, citations, scope, and freeze hash."""
    eval_cfg = _load_yaml(eval_cfg_path)
    seed = str(eval_cfg.get("split_seed", "herbrx-gold-v1"))
    quotas: dict[str, int] = eval_cfg.get("category_quotas", {})
    allowed_mentions = load_scope_mentions(scope_path=scope_path, synonyms_path=synonyms_path)

    errors: list[str] = []
    cases: list[GoldCase] = []
    seen_ids: set[str] = set()

    if gold_path.exists():
        raw_lines = gold_path.read_text(encoding="utf-8").splitlines()
    else:
        raw_lines = []

    for lineno, line in enumerate(raw_lines, start=1):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            case = GoldCase.model_validate_json(stripped)
        except Exception as exc:
            errors.append(f"Line {lineno}: schema validation failed: {exc}")
            continue

        if case.case_id in seen_ids:
            errors.append(f"Line {lineno}: duplicate case_id '{case.case_id}'")
        seen_ids.add(case.case_id)

        needs_citation = case.expected.gold_bin != GoldBin.NONE_DOCUMENTED
        if case.label_status != LabelStatus.UNLABELED and needs_citation and not case.citations:
            errors.append(
                f"Case '{case.case_id}': labeled case ({case.label_status.value}) "
                "must have at least 1 citation"
            )

        if case.category != GoldCategory.NOISY_INPUT:
            for agent in case.agents:
                if agent.mention.strip().lower() not in allowed_mentions:
                    errors.append(
                        f"Case '{case.case_id}': agent mention '{agent.mention}' "
                        "is outside scope.yaml"
                    )

        expected_split = split_for(case, seed=seed)
        if case.split is not None and case.split != expected_split:
            errors.append(
                f"Case '{case.case_id}': split '{case.split.value}' does not match "
                f"deterministic hash split '{expected_split.value}'"
            )
        cases.append(case.model_copy(update={"split": expected_split}))

    cat_counts: dict[str, int] = {cat.value: 0 for cat in GoldCategory}
    split_counts: dict[str, int] = {SplitType.DEV.value: 0, SplitType.TEST.value: 0}
    for case in cases:
        cat_counts[case.category.value] = cat_counts.get(case.category.value, 0) + 1
        assert case.split is not None
        split_counts[case.split.value] = split_counts.get(case.split.value, 0) + 1

    if strict_quotas:
        for cat_name, quota in quotas.items():
            actual = cat_counts.get(cat_name, 0)
            if actual < int(quota):
                errors.append(f"Category '{cat_name}' has {actual} cases, below quota {int(quota)}")

    test_hash = compute_test_split_hash(cases, seed=seed)
    if freeze_path.exists() and not unfreeze:
        frozen_hash = freeze_path.read_text(encoding="utf-8").strip()
        if test_hash != frozen_hash:
            errors.append(
                f"Test split hash {test_hash} does not match FROZEN.sha256 ({frozen_hash}). "
                "Pass --unfreeze to override."
            )

    return ValidationReport(
        total_cases=len(cases),
        category_counts=cat_counts,
        split_counts=split_counts,
        test_hash=test_hash,
        errors=errors,
    )


def freeze_test_split(
    gold_path: Path = Path("eval/gold/gold.jsonl"),
    eval_cfg_path: Path = Path("configs/eval.yaml"),
    freeze_path: Path = Path("eval/gold/FROZEN.sha256"),
) -> str:
    """Compute and write FROZEN.sha256 for the test split."""
    eval_cfg = _load_yaml(eval_cfg_path)
    seed = str(eval_cfg.get("split_seed", "herbrx-gold-v1"))
    cases: list[GoldCase] = []
    if gold_path.exists():
        for line in gold_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                cases.append(GoldCase.model_validate_json(line))
    test_hash = compute_test_split_hash(cases, seed=seed)
    freeze_path.parent.mkdir(parents=True, exist_ok=True)
    freeze_path.write_text(test_hash + "\n", encoding="utf-8")
    return test_hash


@app.command()
def validate(
    gold_path: Annotated[Path, typer.Option(help="Path to gold.jsonl")] = Path(
        "eval/gold/gold.jsonl"
    ),
    scope_path: Annotated[Path, typer.Option(help="Path to scope.yaml")] = Path(
        "configs/scope.yaml"
    ),
    eval_cfg_path: Annotated[Path, typer.Option(help="Path to eval.yaml")] = Path(
        "configs/eval.yaml"
    ),
    synonyms_path: Annotated[Path, typer.Option(help="Path to synonyms_seed.yaml")] = Path(
        "configs/synonyms_seed.yaml"
    ),
    freeze_path: Annotated[Path, typer.Option(help="Path to FROZEN.sha256")] = Path(
        "eval/gold/FROZEN.sha256"
    ),
    strict_quotas: Annotated[
        bool, typer.Option("--strict-quotas", help="Enforce category quotas")
    ] = False,
    unfreeze: Annotated[
        bool, typer.Option("--unfreeze", help="Allow test-split changes when frozen")
    ] = False,
) -> None:
    """Validate gold.jsonl."""
    report = validate_gold(
        gold_path=gold_path,
        scope_path=scope_path,
        eval_cfg_path=eval_cfg_path,
        synonyms_path=synonyms_path,
        freeze_path=freeze_path,
        strict_quotas=strict_quotas,
        unfreeze=unfreeze,
    )
    typer.echo(
        f"Gold cases: {report.total_cases} | Splits: {report.split_counts} | "
        f"Categories: {report.category_counts}"
    )
    if report.errors:
        for err in report.errors:
            typer.echo(f"ERROR: {err}", err=True)
        raise typer.Exit(code=1)
    typer.echo("Gold validation OK.")


@app.command()
def freeze(
    gold_path: Annotated[Path, typer.Option(help="Path to gold.jsonl")] = Path(
        "eval/gold/gold.jsonl"
    ),
    eval_cfg_path: Annotated[Path, typer.Option(help="Path to eval.yaml")] = Path(
        "configs/eval.yaml"
    ),
    freeze_path: Annotated[Path, typer.Option(help="Path to FROZEN.sha256")] = Path(
        "eval/gold/FROZEN.sha256"
    ),
) -> None:
    """Freeze the test split by writing eval/gold/FROZEN.sha256."""
    test_hash = freeze_test_split(
        gold_path=gold_path,
        eval_cfg_path=eval_cfg_path,
        freeze_path=freeze_path,
    )
    typer.echo(f"Froze test split hash {test_hash} -> {freeze_path}")


if __name__ == "__main__":
    app()
