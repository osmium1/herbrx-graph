# Architecture

HerbRx is a mechanistic GraphRAG system for herb, food, and supplement–drug interaction checking.

## 7-Step LangGraph Workflow

1. **`parse_input`**: Parses free-text or structured regimens into candidate botanical, food, supplement, and drug mentions.
2. **`link_entities`**: Resolves mentions to canonical identifiers using synonym tables and fuzzy/chemical matching (`RxNorm`, `NCBI Taxonomy`, `InChIKey`, `UniProt`).
3. **`graph_retrieve`**: Queries Neo4j for mechanistic interaction paths connecting botanicals/foods/products to phytochemicals, ADME proteins/transporters/nuclear receptors, drugs, and clinical effects.
4. **`literature_retrieve`**: Queries Qdrant (`BAAI/bge-m3` embeddings + `BAAI/bge-reranker-v2-m3` reranking) for supporting literature and label excerpts.
5. **`grade`**: Applies deterministic rules from `src/herbrx/grading/` (configured in `configs/grading.yaml`) to assign evidence tier and interaction severity. LLMs are never used for severity scoring.
6. **`explain`**: Synthesizes a mechanistic summary grounded strictly in retrieved graph edges and literature `evidence_id`s, subject to guardrails (no dosing advice, never outputs `"safe"`).
7. **`verify`**: Checks that all cited `evidence_id`s exist in the retrieved context and that output guardrails hold.

## Knowledge Graph Schema Summary

Uniqueness constraints are defined in [schema.cypher](../src/herbrx/graph/schema.cypher):

- `Drug` (`drug_id`)
- `DrugClass` (`class_id`)
- `Botanical` (`botanical_id`)
- `Food` (`food_id`)
- `Phytochemical` (`inchikey`)
- `Protein` (`uniprot_id`)
- `ClinicalEffect` (`effect_id`)
- `Evidence` (`evidence_id`)
- `Product` (`dsld_id`)

Every relationship in the graph must include `source` and `evidence_id` properties for full provenance.
