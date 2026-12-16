"""Command-line interface for HerbRx."""

from __future__ import annotations

import httpx
import typer
from neo4j import GraphDatabase

from herbrx import __version__
from herbrx.common.settings import get_settings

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
