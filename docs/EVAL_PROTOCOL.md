# Evaluation Protocol

> **Strict Separation Rule:** Gold evaluation cases in `eval/gold/` must **never** be used to populate the Neo4j knowledge graph or Qdrant vector index.

## How to Label

1. **Label in batches**: Work in small batches (e.g., 20–30 cases per session) drawn from `eval/gold/candidates.csv`, consulting only allowed independent clinical/regulatory sources (see [LABELING_GUIDE.md](../eval/gold/LABELING_GUIDE.md)).
2. **Independent dual annotation & second pass after 2 weeks**:
   - Record `labeler_a` and `labeler_b` independently (or perform a blinded second pass after at least **2 weeks** to reduce anchoring bias).
   - Measure inter-annotator agreement with `uv run python -m eval.gold.agreement`.
   - Adjudicate disagreements into `expected` and set `label_status` to `adjudicated`.
3. **Record structured citations only**: Every labeled case must include at least one citation (`source`, `id_or_url`, `retrieved_date`) with **no copied text**.
4. **No safety claims**: For `NO_DOC_INTERACTION`, use the exact wording `"no documented interaction found"` and never use the word `"safe"`.
5. **Never tune on `test`**:
   - Use `make gold-validate` to assign deterministic `dev` (1/3) and `test` (2/3) splits.
   - Freeze the `test` split via `uv run python -m eval.gold.validate freeze` (`eval/gold/FROZEN.sha256`).
   - All prompt, threshold, and retrieval tuning must use `dev` only; evaluate `test` only as a held-out benchmark.
