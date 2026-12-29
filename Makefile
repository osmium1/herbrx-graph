.PHONY: help install up down lint format typecheck test doctor ingest build-graph build-index eval gold-validate gold-finalise demo demo-live all

help:
	@echo "Available targets:"
	@echo "  install      Install dependencies with uv sync"
	@echo "  up           Start Neo4j and Qdrant containers"
	@echo "  down         Stop Neo4j and Qdrant containers"
	@echo "  lint         Run ruff check"
	@echo "  format       Run ruff format"
	@echo "  typecheck    Run mypy on src"
	@echo "  test         Run pytest"
	@echo "  doctor       Check Neo4j and Qdrant connectivity"
	@echo "  ingest       Run offline-safe entity catalog build and show manual steps"
	@echo "  build-graph    Initialize Neo4j schema and build knowledge graph"
	@echo "  build-index    Chunk local corpus and build Qdrant hybrid index"
	@echo "  eval           Run evaluation suite (not implemented yet)"
	@echo "  gold-validate  Validate eval/gold/gold.jsonl"
	@echo "  gold-finalise  Rebuild gold.jsonl from input_A + output_B (offline), validate, report"
	@echo "  demo           Launch demo UI (not implemented yet)"
	@echo "  demo-live      Run live LLM pipeline query (manual)"
	@echo "  all          Run full pipeline (not implemented yet)"

install:
	uv sync

up:
	docker compose up -d

down:
	docker compose down

lint:
	uv run ruff check .

format:
	uv run ruff format .

typecheck:
	uv run mypy src

test:
	uv run pytest

doctor:
	uv run herbrx doctor

ingest:
	uv run herbrx build-entities --offline
	@echo "Pending manual steps: see docs/MANUAL_STEPS.md"

build-graph:
	uv run herbrx graph init
	uv run herbrx graph build

build-index:
	uv run herbrx build-index

eval:
	@echo "not implemented yet"

gold-validate:
	uv run python -m eval.gold.validate validate

gold-finalise:
	uv run python -m eval.gold.finalise build
	uv run python -m eval.gold.make_noisy_variants
	uv run python -m eval.gold.validate validate
	uv run python -m eval.gold.finalise report

demo:
	@echo "not implemented yet"

demo-live:
	uv run herbrx ask "I take warfarin and St John's wort"

all:
	@echo "not implemented yet"
