"""`herbrx ingest ...` command group (network ingestors that feed the graph and the index)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
import yaml

from herbrx.common.settings import get_settings
from herbrx.graph.loaders.composition import parse_curated_key_constituents
from herbrx.ingest import constituents
from herbrx.ingest.chembl import CHEMBL_ACTIVITIES_CSV, Compound, ingest_chembl
from herbrx.ingest.corpus import ALL_SOURCES, ingest_corpus
from herbrx.ingest.documents import load_documents_jsonl
from herbrx.ingest.exclusions import load_excluded_pmids
from herbrx.ingest.fda_tables import FDA_SUBSTRATES_CSV, FDAFetchError, ingest_fda_tables
from herbrx.ingest.interactions import (
    build_windows,
    missing_api_key,
    run_pipeline,
    write_extracted_csv,
)
from herbrx.llm.client import LLMClient
from herbrx.normalize.linker import EntityLinker
from herbrx.vector.chunking import MentionTagger

ingest_app = typer.Typer(help="Download and parse external sources into data/raw and data/curated.")


@ingest_app.command("fda-tables")
def fda_tables_cmd(
    refresh: Annotated[bool, typer.Option("--refresh", help="Ignore the cached FDA page.")] = False,
) -> None:
    """Fetch the FDA substrate/inhibitor/inducer page and write fda_substrates.csv."""
    try:
        records, unresolved = ingest_fda_tables(refresh=refresh)
    except FDAFetchError as exc:
        typer.echo(
            f"FDA page could not be fetched ({exc}). Follow 'FDA CYP & Transporter Substrate "
            "Tables' in docs/MANUAL_STEPS.md instead.",
            err=True,
        )
        raise typer.Exit(code=1) from exc
    typer.echo(f"Wrote {len(records)} scope substrate rows -> {FDA_SUBSTRATES_CSV}")
    typer.echo(f"Not in scope (ignored): {len(unresolved)} drug names")


@ingest_app.command("constituents")
def constituents_cmd() -> None:
    """Add PubChem-resolved plant -> compound rows to data/curated/key_constituents.csv."""
    added, skipped = constituents.expand_key_constituents(exclude_pmids=load_excluded_pmids())
    with_pmid = sum(1 for a in added if a.pmid)
    typer.echo(
        f"Added {len(added)} rows ({with_pmid} with a confirmed PMID, "
        f"{len(added) - with_pmid} blank)."
    )
    typer.echo(f"Skipped {len(skipped)} candidates; see docs/reports/curation_todo.md")


@ingest_app.command("chembl")
def chembl_cmd() -> None:
    """Fetch ChEMBL activities for curated constituents against the scope proteins."""
    curated = parse_curated_key_constituents()
    compounds = {Compound(c["inchikey"], c["phytochemical_name"]) for c in curated}
    scope = yaml.safe_load(Path("configs/scope.yaml").read_text(encoding="utf-8"))
    uniprots = {str(p["uniprot_id"]) for p in scope["proteins"]}
    rows = ingest_chembl(compounds, uniprots)
    typer.echo(
        f"{len(compounds)} compounds -> {len(rows)} activity rows -> {CHEMBL_ACTIVITIES_CSV}"
    )


@ingest_app.command("corpus")
def corpus_cmd(
    sources: Annotated[
        str, typer.Option(help="Comma-separated: nccih,dailymed,pmc_oa,caers.")
    ] = ",".join(ALL_SOURCES),
    max_pmc_per_entity: Annotated[
        int, typer.Option(help="Open-access PMC papers per botanical/food.")
    ] = 15,
    limit: Annotated[int | None, typer.Option(help="Dev only: cap entities per source.")] = None,
) -> None:
    """Build data/raw/corpus/*.jsonl (gold-cited PMIDs are excluded)."""
    excluded = load_excluded_pmids()
    counts = ingest_corpus(
        [s.strip() for s in sources.split(",") if s.strip()],
        exclude_pmids=excluded,
        max_pmc_per_entity=max_pmc_per_entity,
        limit=limit,
    )
    typer.echo(f"Documents per source: {counts} (excluded {len(excluded)} gold-cited PMIDs)")


@ingest_app.command("interactions")
def interactions_cmd(
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Count passages that would go to the LLM; no calls.")
    ] = False,
    max_windows: Annotated[
        int | None, typer.Option(help="Dev only: cap the number of passages sent.")
    ] = None,
    corpus_dir: Annotated[Path, typer.Option(help="Directory with nccih/dailymed jsonl.")] = Path(
        "data/raw/corpus"
    ),
) -> None:
    """Extract label/NCCIH-documented interactions into clinical_interactions_extracted.csv."""
    settings = get_settings()
    wanted = ("nccih", "dailymed")
    if any(not (corpus_dir / f"{name}.jsonl").exists() for name in wanted):
        ingest_corpus(wanted, corpus_dir=corpus_dir)
    docs = [d for name in wanted for d in load_documents_jsonl(corpus_dir / f"{name}.jsonl")]
    windows = build_windows(docs, MentionTagger.from_parquet())
    if max_windows is not None:
        windows = windows[:max_windows]
    typer.echo(f"{len(docs)} documents -> {len(windows)} passages mention an in-scope agent")
    if dry_run:
        return
    missing = missing_api_key(settings.LLM_EXTRACT_MODEL)
    if missing:
        typer.echo(
            f"No LLM key: {missing} is not set (checked the environment and .env). The extraction "
            "and critic steps need the model '" + settings.LLM_EXTRACT_MODEL + "'; nothing was "
            "written. Re-run once the key is available.",
            err=True,
        )
        raise typer.Exit(code=2)
    llm = LLMClient(model=settings.LLM_EXTRACT_MODEL)
    linker = EntityLinker.from_parquet(enable_embeddings=False)
    accepted, reasons = run_pipeline(windows, llm, linker)
    n = write_extracted_csv(accepted)
    typer.echo(f"Accepted {n} triples -> data/curated/clinical_interactions_extracted.csv")
    for reason, count in reasons.most_common():
        typer.echo(f"  {count:5d}  {reason}")
