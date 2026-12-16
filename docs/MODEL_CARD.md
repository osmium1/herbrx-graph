# Model Card

*Stub — to be completed once retrieval, grading, and explanation models are benchmarked.*

## Intended Use

- Mechanistic exploration and evidence-graded lookup of herb/food/supplement–drug interactions in a research/educational setting.
- **Out of Scope**: Clinical decision-making without professional oversight, dosing recommendations, or automated patient triage.

## Models

- **Embeddings**: `BAAI/bge-m3`
- **Reranker**: `BAAI/bge-reranker-v2-m3`
- **Explanation / Extraction LLM**: Configured via `LLM_EXPLAIN_MODEL` and `LLM_EXTRACT_MODEL` (LiteLLM).
- **Severity Grading**: Deterministic rule engine in `src/herbrx/grading/` (no ML/LLM).
