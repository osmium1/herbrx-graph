"""Command-line interface for HerbRx."""

from __future__ import annotations

from pathlib import Path

import httpx
import typer
import yaml
from neo4j import GraphDatabase

from herbrx import __version__
from herbrx.common.settings import get_settings
from herbrx.normalize.linker import EntityLinker
from herbrx.normalize.synonyms import build_entity_catalog

app = typer.Typer(
    name="herbrx",
    help="Herb/food/supplement-drug interaction checker using mechanistic GraphRAG.",
    no_args_is_help=True,
)


@app.command()
def version() -> None:
    """Print the installed herbrx version."""
    typer.echo(f"herbrx {__version__}")


def _check_neo4j(uri: str, user: str, password: str) -> tuple[bool, str]:
    try:
        driver = GraphDatabase.driver(uri, auth=(user, password))
        try:
            driver.verify_connectivity()
        finally:
            driver.close()
        return True, uri
    except Exception as exc:
        return False, f"{uri} ({exc})"


def _check_qdrant(url: str) -> tuple[bool, str]:
    endpoint = f"{url.rstrip('/')}/healthz"
    try:
        response = httpx.get(endpoint, timeout=5.0)
        response.raise_for_status()
        return True, url
    except Exception as exc:
        return False, f"{url} ({exc})"


@app.command()
def doctor() -> None:
    """Verify connectivity to Neo4j and Qdrant."""
    settings = get_settings()

    neo4j_ok, neo4j_detail = _check_neo4j(
        settings.NEO4J_URI,
        settings.NEO4J_USER,
        settings.NEO4J_PASSWORD,
    )
    qdrant_ok, qdrant_detail = _check_qdrant(settings.QDRANT_URL)

    typer.echo(f"Neo4j:  {'OK' if neo4j_ok else 'FAIL'} - {neo4j_detail}")
    typer.echo(f"Qdrant: {'OK' if qdrant_ok else 'FAIL'} - {qdrant_detail}")

    if not (neo4j_ok and qdrant_ok):
        raise typer.Exit(code=1)


@app.command("build-entities")
def build_entities(
    offline: bool = typer.Option(
        False,
        "--offline",
        help="Skip external RxNorm and NCBI Taxonomy API calls.",
    ),
) -> None:
    """Build entities.parquet, synonyms.parquet, unresolved.csv, and coverage report."""
    result = build_entity_catalog(resolve_external=not offline)
    typer.echo(f"Entities written to {result.entities_path}: {result.entity_counts}")
    typer.echo(f"Synonyms written to {result.synonyms_path}: {result.synonym_count} rows")
    typer.echo(f"Unresolved logged to {result.unresolved_path}: {result.unresolved_count} rows")
    typer.echo(f"Coverage report written to {result.coverage_report_path}")
    if not result.foodb_loaded:
        typer.echo("Manual step remaining: FooDB Food.csv not found. See docs/MANUAL_STEPS.md.")


def _load_fuzzy_threshold(models_cfg_path: Path = Path("configs/models.yaml")) -> float:
    if models_cfg_path.exists():
        cfg = yaml.safe_load(models_cfg_path.read_text(encoding="utf-8")) or {}
        return float(cfg.get("linker", {}).get("fuzzy_threshold", 80.0))
    return 80.0


@app.command()
def link(
    text: str = typer.Argument(..., help="Entity mention text to link."),
    type_hint: str | None = typer.Option(None, "--type", help="Optional entity_type filter."),
) -> None:
    """Link a mention to canonical HerbRx entities."""
    settings = get_settings()
    linker = EntityLinker.from_parquet(
        fuzzy_threshold=_load_fuzzy_threshold(),
        embedding_model_name=settings.EMBEDDING_MODEL,
        enable_embeddings=False,
    )
    result = linker.link(text, type_hint=type_hint)
    typer.echo(f"Status: {result.status} (normalized: '{result.normalized}')")
    for cand in result.candidates:
        typer.echo(
            f"  - {cand.entity_id} | {cand.canonical_name} "
            f"({cand.entity_type}) | score={cand.score:.4f} | method={cand.method}"
        )
