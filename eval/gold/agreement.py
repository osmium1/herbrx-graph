"""Inter-annotator agreement (Cohen's kappa) for HerbRx gold evaluation cases."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, TypeVar

import typer

from eval.gold.schema import SEVERITY_ORDER, GoldCase, SeverityTier

T = TypeVar("T")
app = typer.Typer(help="Compute Cohen's kappa between labeler_a and labeler_b.")


def cohens_kappa_unweighted(y_a: Sequence[T | None], y_b: Sequence[T | None]) -> float | None:
    """Compute unweighted Cohen's kappa ignoring pairs with None."""
    pairs = [(a, b) for a, b in zip(y_a, y_b, strict=True) if a is not None and b is not None]
    n = len(pairs)
    if n == 0:
        return None

    labels = sorted({lbl for pair in pairs for lbl in pair}, key=str)
    if len(labels) <= 1:
        return 1.0

    po = sum(1 for a, b in pairs if a == b) / n
    pe = 0.0
    for lbl in labels:
        pa = sum(1 for a, _ in pairs if a == lbl) / n
        pb = sum(1 for _, b in pairs if b == lbl) / n
        pe += pa * pb

    if pe >= 1.0:
        return 1.0
    return (po - pe) / (1.0 - pe)


def cohens_kappa_linear_weighted(
    y_a: Sequence[T | None],
    y_b: Sequence[T | None],
    levels: Sequence[T],
) -> float | None:
    """Compute linear-weighted Cohen's kappa over ordered levels, ignoring None."""
    pairs = [(a, b) for a, b in zip(y_a, y_b, strict=True) if a is not None and b is not None]
    n = len(pairs)
    if n == 0:
        return None

    k = len(levels)
    if k <= 1:
        return 1.0

    idx_map = {lvl: i for i, lvl in enumerate(levels)}
    observed = [[0.0] * k for _ in range(k)]
    row_totals = [0.0] * k
    col_totals = [0.0] * k

    for a, b in pairs:
        i = idx_map[a]
        j = idx_map[b]
        observed[i][j] += 1.0
        row_totals[i] += 1.0
        col_totals[j] += 1.0

    num = 0.0
    den = 0.0
    for i in range(k):
        for j in range(k):
            weight = abs(i - j) / (k - 1)
            expected = (row_totals[i] * col_totals[j]) / n
            num += weight * observed[i][j]
            den += weight * expected

    if den == 0.0:
        return 1.0
    return 1.0 - (num / den)


@dataclass(frozen=True)
class AgreementReport:
    """Summary of inter-annotator agreement across gold cases."""

    n_interaction_pairs: int
    kappa_interaction_exists: float | None
    n_severity_pairs: int
    kappa_severity_linear: float | None


def compute_gold_agreement(cases: Sequence[GoldCase]) -> AgreementReport:
    """Compute unweighted interaction_exists and linear-weighted severity_tier kappa."""
    int_a: list[bool | None] = []
    int_b: list[bool | None] = []
    sev_a: list[SeverityTier | None] = []
    sev_b: list[SeverityTier | None] = []

    for case in cases:
        if case.labeler_a is None or case.labeler_b is None:
            continue
        int_a.append(case.labeler_a.interaction_exists)
        int_b.append(case.labeler_b.interaction_exists)
        sev_a.append(case.labeler_a.severity_tier)
        sev_b.append(case.labeler_b.severity_tier)

    n_int = sum(1 for a, b in zip(int_a, int_b, strict=True) if a is not None and b is not None)
    n_sev = sum(1 for a, b in zip(sev_a, sev_b, strict=True) if a is not None and b is not None)

    return AgreementReport(
        n_interaction_pairs=n_int,
        kappa_interaction_exists=cohens_kappa_unweighted(int_a, int_b),
        n_severity_pairs=n_sev,
        kappa_severity_linear=cohens_kappa_linear_weighted(sev_a, sev_b, SEVERITY_ORDER),
    )


@app.command()
def main(
    gold_path: Annotated[Path, typer.Option(help="Path to gold.jsonl")] = Path(
        "eval/gold/gold.jsonl"
    ),
) -> None:
    """Compute and print Cohen's kappa for gold.jsonl."""
    cases: list[GoldCase] = []
    if gold_path.exists():
        for line in gold_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                cases.append(GoldCase.model_validate_json(line))
    report = compute_gold_agreement(cases)
    typer.echo(
        f"interaction_exists kappa (n={report.n_interaction_pairs}): "
        f"{report.kappa_interaction_exists}"
    )
    typer.echo(
        f"severity_tier linear-weighted kappa (n={report.n_severity_pairs}): "
        f"{report.kappa_severity_linear}"
    )


if __name__ == "__main__":
    app()
