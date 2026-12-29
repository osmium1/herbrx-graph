"""Retrieval evaluation runner reporting Hit@5 and MRR for queries30.jsonl."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

import typer
from pydantic import BaseModel, Field

from eval.gold.finalise import load_cited_pmids
from herbrx.vector.search import HybridSearcher

app = typer.Typer(help="Run Hit@5 and MRR evaluation on eval/retrieval/queries30.jsonl.")


class RetrievalQuery(BaseModel):
    """Single retrieval benchmark query."""

    query_id: str
    query: str
    entity_ids: list[str] = Field(default_factory=list)
    expected_doc_ids: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class RetrievalMetrics:
    """Computed Hit@K and MRR metrics."""

    evaluated_queries: int
    skipped_unlabeled: int
    hit_at_5: float | None
    mrr: float | None


def compute_hit_at_k_and_mrr(
    rankings: list[tuple[list[str], list[str]]],
    k: int = 5,
) -> tuple[float | None, float | None]:
    """Compute Hit@k and MRR given [(retrieved_doc_ids, expected_doc_ids)]."""
    labeled = [(ret, exp) for ret, exp in rankings if exp]
    if not labeled:
        return None, None

    hits = 0
    rr_sum = 0.0
    for retrieved, expected in labeled:
        exp_set = set(expected)
        top_k = retrieved[:k]
        if any(doc_id in exp_set for doc_id in top_k):
            hits += 1
        for rank_idx, doc_id in enumerate(retrieved, start=1):
            if doc_id in exp_set:
                rr_sum += 1.0 / rank_idx
                break

    n = len(labeled)
    return hits / n, rr_sum / n


def evaluate_retrieval(
    queries_path: Path = Path("eval/retrieval/queries30.jsonl"),
    searcher: HybridSearcher | None = None,
    top_k: int = 5,
    exclude_pmids: set[int] | None = None,
) -> RetrievalMetrics:
    """Load queries30.jsonl, run HybridSearcher on labeled rows, and compute Hit@5 / MRR."""
    queries = [
        RetrievalQuery.model_validate_json(line)
        for line in queries_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    labeled = [q for q in queries if q.expected_doc_ids]
    skipped = len(queries) - len(labeled)
    if not labeled:
        return RetrievalMetrics(
            evaluated_queries=0,
            skipped_unlabeled=skipped,
            hit_at_5=None,
            mrr=None,
        )

    active_searcher = searcher or HybridSearcher.from_settings()
    excluded = load_cited_pmids() if exclude_pmids is None else exclude_pmids
    rankings: list[tuple[list[str], list[str]]] = []
    for q in labeled:
        hits = active_searcher.search(
            q.query,
            entity_ids=q.entity_ids or None,
            top_k=max(top_k, 10),
            exclude_pmids=excluded,
        )
        rankings.append(([h.doc_id for h in hits], q.expected_doc_ids))

    hit5, mrr = compute_hit_at_k_and_mrr(rankings, k=top_k)
    return RetrievalMetrics(
        evaluated_queries=len(labeled),
        skipped_unlabeled=skipped,
        hit_at_5=hit5,
        mrr=mrr,
    )


@app.command()
def main(
    queries_path: Annotated[Path, typer.Option(help="Path to queries30.jsonl")] = Path(
        "eval/retrieval/queries30.jsonl"
    ),
    top_k: Annotated[int, typer.Option(help="Cutoff k for Hit@k")] = 5,
) -> None:
    """Run retrieval evaluation and print Hit@5 and MRR."""
    metrics = evaluate_retrieval(queries_path=queries_path, top_k=top_k)
    typer.echo(
        f"Evaluated: {metrics.evaluated_queries} | Skipped (unlabeled): {metrics.skipped_unlabeled}"
    )
    if metrics.hit_at_5 is None:
        typer.echo("No expected_doc_ids populated yet in queries30.jsonl.")
        return
    typer.echo(f"Hit@{top_k}: {metrics.hit_at_5:.4f} | MRR: {metrics.mrr:.4f}")


if __name__ == "__main__":
    app()
