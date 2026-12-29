"""`herbrx ingest ...` command group (network ingestors that feed the graph and the index)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
import yaml

from herbrx.graph.loaders.composition import parse_curated_key_constituents
from herbrx.ingest import constituents
from herbrx.ingest.chembl import CHEMBL_ACTIVITIES_CSV, Compound, ingest_chembl
from herbrx.ingest.fda_tables import FDA_SUBSTRATES_CSV, FDAFetchError, ingest_fda_tables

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
    added, skipped = constituents.expand_key_constituents(
        exclude_pmids=constituents.load_excluded_pmids()
    )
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
