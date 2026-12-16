# AGENTS.md

Rules and conventions for coding agents working in `herbrx-graph`:

1. **Python & Typing**: Target Python 3.11+ with full type hints across `src/`.
2. **Commits**: Make small, focused commits using [Conventional Commits](https://www.conventionalcommits.org/) (e.g., `feat:`, `fix:`, `docs:`, `chore:`, `test:`, `refactor:`).
3. **Secrets & Data Hygiene**: Never commit secrets, `.env` files, API keys, or raw/interim/processed data files. Only commit manifests in `data/manifests/`.
4. **Deterministic Grading**: Interaction severity and evidence tiers **must** be computed by deterministic rules in `src/herbrx/grading/`, never by an LLM.
5. **LLM Output Guardrails**: The LLM must never output dosing advice or the word `"safe"`.
6. **Graph Provenance**: Every knowledge graph edge must carry both `source` and `evidence_id` properties.
7. **Testing**: Add or update unit/integration tests with every code change.
8. **Pre-commit Verification**: Run `make lint typecheck test` before committing, and ensure all checks pass.
9. **Scope Discipline**: Keep the v1 entity scope defined in `configs/scope.yaml` (~60 botanicals/foods, ~150 drugs, core CYP/transporter/nuclear-receptor proteins). Do not expand the scope without asking first.
