"""Command-line interface for HerbRx."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import httpx
import typer
import yaml
from neo4j import GraphDatabase

from herbrx import __version__
from herbrx.common.settings import get_settings
from herbrx.grading.aggregate import aggregate_findings
from herbrx.grading.severity import InteractionFinding
from herbrx.graph.client import GraphClient
from herbrx.graph.loaders.clinical import (
    CLINICAL_INTERACTIONS_DEFAULT,
    HOLDOUT_DEFAULT,
    sample_holdout_edges,
)
from herbrx.ingest.cli import ingest_app
from herbrx.llm.client import LLMClient
from herbrx.normalize.linker import EntityLinker
from herbrx.normalize.synonyms import build_entity_catalog
from herbrx.pipeline.graph import build_pipeline
from herbrx.pipeline.state import PipelineState
from herbrx.vector.chunking import MentionTagger
from herbrx.vector.indexer import QdrantIndexer, load_all_corpus_documents
from herbrx.vector.search import HybridSearcher

app = typer.Typer(
    name="herbrx",
    help="Herb/food/supplement-drug interaction checker using mechanistic GraphRAG.",
    no_args_is_help=True,
)
graph_app = typer.Typer(help="Neo4j knowledge graph initialization, build, holdout, and stats.")
app.add_typer(graph_app, name="graph")
app.add_typer(ingest_app, name="ingest")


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
    offline: Annotated[
        bool,
        typer.Option("--offline", help="Skip external RxNorm and NCBI Taxonomy API calls."),
    ] = False,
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
    text: Annotated[str, typer.Argument(help="Entity mention text to link.")],
    type_hint: Annotated[
        str | None, typer.Option("--type", help="Optional entity_type filter.")
    ] = None,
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


@graph_app.command("init")
def graph_init() -> None:
    """Apply Neo4j constraints and indexes from schema.cypher."""
    with GraphClient.from_settings() as client:
        n_stmts = client.init_schema()
    typer.echo(f"Applied {n_stmts} schema statements to Neo4j.")


@graph_app.command("build")
def graph_build(
    holdout: Annotated[
        bool,
        typer.Option("--holdout", help="Exclude INTERACTS_WITH edges listed in holdout file."),
    ] = False,
    holdout_file: Annotated[
        Path,
        typer.Option("--holdout-file", help="Path to holdout YAML file."),
    ] = HOLDOUT_DEFAULT,
    allow_pubchem: Annotated[
        bool,
        typer.Option("--allow-pubchem", help="Enable PubChem PUG-REST fallback for InChIKey."),
    ] = False,
) -> None:
    """Build or update the Neo4j knowledge graph idempotently."""
    with GraphClient.from_settings() as client:
        summary = client.build_graph(
            use_holdout=holdout,
            holdout_file=holdout_file,
            allow_pubchem=allow_pubchem,
        )
    typer.echo(f"Graph build complete: {summary}")


@graph_app.command("holdout-sample")
def graph_holdout_sample(
    frac: Annotated[float, typer.Option("--frac", help="Fraction of edges to sample.")] = 0.3,
    seed: Annotated[int, typer.Option("--seed", help="Random seed.")] = 42,
    output: Annotated[
        Path, typer.Option("--output", help="Output holdout YAML.")
    ] = HOLDOUT_DEFAULT,
) -> None:
    """Sample holdout INTERACTS_WITH edges from clinical_interactions.csv."""
    sampled = sample_holdout_edges(
        clinical_path=CLINICAL_INTERACTIONS_DEFAULT,
        output_path=output,
        frac=frac,
        seed=seed,
    )
    typer.echo(f"Sampled {len(sampled)} holdout edge(s) -> {output}")


@graph_app.command("stats")
def graph_stats() -> None:
    """Compute Neo4j graph statistics and write docs/reports/graph_stats.md."""
    with GraphClient.from_settings() as client:
        stats = client.compute_stats()
    typer.echo(f"Nodes: {stats.node_counts}")
    typer.echo(f"Edges: {stats.edge_counts}")
    typer.echo(f"Orphans: {stats.orphan_node_count}")
    typer.echo(f"Edges missing evidence_id: {stats.edges_missing_evidence_id}")
    if stats.edges_missing_evidence_id > 0:
        raise typer.Exit(code=1)


@app.command("build-index")
def build_index(
    corpus_dir: Annotated[
        Path, typer.Option("--corpus-dir", help="Directory with corpus *.jsonl files.")
    ] = Path("data/raw/corpus"),
    max_tokens: Annotated[
        int, typer.Option("--max-tokens", help="Maximum tokens per child chunk.")
    ] = 200,
) -> None:
    """Chunk local corpus documents and upsert hybrid vectors into Qdrant."""
    docs = load_all_corpus_documents(corpus_dir)
    tagger = MentionTagger.from_parquet()
    indexer = QdrantIndexer.from_settings()
    summary = indexer.build_from_documents(docs, tagger=tagger, max_tokens=max_tokens)
    typer.echo(f"Index build complete: {summary}")


@app.command("search")
def search_cmd(
    query: Annotated[str, typer.Argument(help="Search query text.")],
    entities: Annotated[
        list[str] | None,
        typer.Option("--entities", "-e", help="Filter by entity_id (repeatable)."),
    ] = None,
    top_k: Annotated[int, typer.Option("--top-k", "-k", help="Number of results.")] = 5,
    no_rerank: Annotated[bool, typer.Option("--no-rerank", help="Skip BGE reranker.")] = False,
) -> None:
    """Run hybrid Qdrant search with entity filtering and BGE reranking."""
    searcher = HybridSearcher.from_settings()
    hits = searcher.search(
        query,
        entity_ids=entities or None,
        top_k=top_k,
        rerank=not no_rerank,
    )
    if not hits:
        typer.echo("No results found.")
        return
    for rank, hit in enumerate(hits, start=1):
        rr = f"{hit.rerank_score:.4f}" if hit.rerank_score is not None else "n/a"
        typer.echo(
            f"[{rank}] {hit.doc_id} ({hit.source} | {hit.section}) "
            f"rrf={hit.score:.4f} rerank={rr} entities={hit.entity_ids}"
        )
        typer.echo(f"    {hit.text[:160].replace(chr(10), ' ')}...")


@app.command("grade")
def grade_cmd(
    input_path: Annotated[
        Path,
        typer.Option("--input", "-i", help="Path to JSON file of InteractionFinding list."),
    ],
) -> None:
    """Deterministically grade InteractionFinding records from a JSON file."""
    raw = json.loads(input_path.read_text(encoding="utf-8"))
    items = raw if isinstance(raw, list) else [raw]
    findings = [InteractionFinding.model_validate(item) for item in items]
    graded = aggregate_findings(findings)
    typer.echo(json.dumps([g.model_dump(mode="json") for g in graded], indent=2))


@app.command("ask")
def ask_cmd(
    query: Annotated[str, typer.Argument(help="Free-text question or regimen.")],
    as_json: Annotated[bool, typer.Option("--json", help="Print full JSON state.")] = False,
) -> None:
    """Check herb/food/supplement-drug interactions using the 7-step LangGraph pipeline."""
    settings = get_settings()
    llm = LLMClient(model=settings.LLM_EXPLAIN_MODEL)
    linker = EntityLinker.from_parquet(
        fuzzy_threshold=_load_fuzzy_threshold(),
        embedding_model_name=settings.EMBEDDING_MODEL,
        enable_embeddings=False,
    )

    graph_client: GraphClient | None = None
    try:
        gc = GraphClient.from_settings()
        gc.driver.verify_connectivity()
        graph_client = gc
    except Exception:
        graph_client = None

    searcher: HybridSearcher | None = None
    try:
        sr = HybridSearcher.from_settings()
        sr.client.get_collections()
        searcher = sr
    except Exception:
        searcher = None

    try:
        workflow = build_pipeline(
            llm=llm,
            linker=linker,
            graph_client=graph_client,
            searcher=searcher,
        )
        raw_state = workflow.invoke(PipelineState(raw_input=query))
        final_state = PipelineState.model_validate(raw_state)
    finally:
        if graph_client is not None:
            graph_client.close()

    if as_json:
        typer.echo(final_state.model_dump_json(indent=2))
        return

    ans = final_state.answer
    if ans is None:
        typer.echo("No answer produced.")
        return

    typer.echo(f"Notice: {ans.notice}\n")
    if ans.clarifying_questions:
        typer.echo("Clarifying questions:")
        for q in ans.clarifying_questions:
            typer.echo(f"  ? {q}")
        typer.echo("")
    for pair in ans.pairs:
        typer.echo(f"[{pair.stated_severity}] {pair.agent_id} + {pair.drug_id}")
        typer.echo(f"  {pair.summary}")
        if pair.cited_ids:
            typer.echo(f"  Citations: {', '.join(pair.cited_ids)}")
    if ans.questions_to_ask_pharmacist:
        typer.echo("\nQuestions to ask your pharmacist:")
        for q in ans.questions_to_ask_pharmacist:
            typer.echo(f"  - {q}")
