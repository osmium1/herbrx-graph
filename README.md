# herbrx-graph

[![CI](https://github.com/osmium1/herbrx-graph/actions/workflows/ci.yml/badge.svg)](https://github.com/osmium1/herbrx-graph/actions/workflows/ci.yml)

Herb/food/supplement-drug interaction checker using mechanistic GraphRAG (Neo4j + Qdrant + LangGraph) with rule-based evidence grading.

> **Notice:** Educational research prototype, not medical advice. Always consult a qualified healthcare professional before making clinical or medication decisions.

> **Gold set:** Gold labels are LLM-assisted from PubMed/MSK lookups and are indicative, not clinical-grade; unclear pairs were dropped, so the set skews to well-documented interactions.

## Architecture

HerbRx combines a Neo4j mechanistic knowledge graph, a Qdrant literature/label vector index, deterministic rule-based grading, and a 7-step LangGraph workflow:

1. `parse_input` — Extract candidate herbs, foods, supplements, and drugs from user input.
2. `link_entities` — Normalize mentions to canonical IDs (RxNorm, NCBI Taxonomy, InChIKey, UniProt).
3. `graph_retrieve` — Query Neo4j for mechanistic paths (entity -> phytochemical -> ADME protein/transporter -> drug -> clinical effect).
4. `literature_retrieve` — Retrieve and rerank supporting abstracts/snippets from Qdrant.
5. `grade` — Compute interaction severity and evidence tier deterministically via rules in `src/herbrx/grading/` (never by an LLM).
6. `explain` — Generate a grounded mechanistic explanation referencing retrieved evidence IDs, without dosing advice or safety claims.
7. `verify` — Validate citations, schema compliance, and guardrail constraints before returning the response.

See [docs/](docs/) for architecture details, data licensing, limitations, and model cards.

## Quickstart

```bash
uv sync
cp .env.example .env
make up
make doctor
make test
```

## Repository Layout

```text
herbrx-graph/
├── configs/                # Scope, grading thresholds, and model configuration
├── data/
│   ├── raw/                # Git-ignored raw downloaded datasets
│   ├── interim/            # Git-ignored intermediate normalized artifacts
│   ├── processed/          # Git-ignored processed graph/index inputs
│   └── manifests/          # Tracked dataset manifests and checksums
├── docs/                   # Architecture, data licenses, limitations, model card
├── eval/
│   ├── gold/               # Gold-standard evaluation sets
│   ├── metrics/            # Evaluation metric definitions
│   ├── reports/            # Evaluation output reports
│   └── runners/            # Evaluation harness scripts
├── notebooks/              # Exploratory notebooks
├── src/herbrx/
│   ├── api/                # FastAPI service
│   ├── common/             # Shared settings and utilities
│   ├── grading/            # Deterministic rule-based evidence & severity grading
│   ├── graph/              # Neo4j schema, builders, and Cypher queries
│   ├── ingest/             # Data source ingestion pipelines
│   ├── llm/                # LiteLLM wrappers and prompt templates
│   ├── normalize/          # Entity linking and synonym resolution
│   ├── pipeline/           # 7-step LangGraph orchestration
│   ├── ui/                 # Streamlit application
│   └── vector/             # Qdrant indexing, embedding, and reranking
└── tests/
    ├── unit/               # Fast unit tests
    └── integration/        # Integration tests against Neo4j/Qdrant
```

## Roadmap

- [x] Phase 0: Scaffold, tooling, configuration, and CI
- [ ] Phase 1: Entity catalogs and synonym tables
- [ ] Phase 2: Mechanistic knowledge graph ingestion and Neo4j build
- [ ] Phase 3: Literature corpus ingestion and Qdrant hybrid index
- [ ] Phase 4: Deterministic rule-based evidence & severity grading
- [ ] Phase 5: 7-step LangGraph pipeline and guardrails
- [ ] Phase 6: Evaluation suite (gold set, retrieval, grading, faithfulness)
- [ ] Phase 7: FastAPI backend and Streamlit UI
- [ ] Phase 8: Demo and polish
