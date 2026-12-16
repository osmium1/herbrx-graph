# Gold Evaluation Set Labeling Guide

> **Strict Separation Rule:** Gold evaluation cases are for **evaluation only**. Never use any gold data, labels, or citations from `eval/gold/` to populate the Neo4j knowledge graph or Qdrant index.

## 1. Severity Tiers

Each labeled case assigns a `severity_tier` from the ordered scale below:

1. **`contraindicated`**: Co-administration is explicitly contraindicated or poses life-threatening / severe toxicity risk (e.g., narrow-therapeutic-index drug with large documented exposure change or fatal clinical outcome).
2. **`major`**: Clinically significant interaction likely requiring therapy modification, close monitoring, or avoidance (e.g., ≥2-fold AUC change or documented major bleeding, serotonin toxicity, or graft rejection risk).
3. **`moderate`**: Moderate pharmacokinetic or pharmacodynamic effect where clinical monitoring or caution is warranted (e.g., 1.25–2.0-fold AUC change or reproducible moderate clinical effect).
4. **`minor`**: Minimal or clinically unlikely-to-require-intervention effect (e.g., <1.25-fold change or weak/inconsistent clinical evidence).
5. **`no_documented_interaction`**: No documented interaction found in the allowed reference sources.

## 2. Rules for `NO_DOC_INTERACTION`

- Use the exact phrasing **"no documented interaction found"** in notes and explanations.
- **Never** use the word `"safe"` anywhere in labels, notes, or expected outputs. Absence of evidence is not evidence of safety.
- `interaction_exists` must be `false` and `severity_tier` must be `no_documented_interaction`.

## 3. Allowed Label Sources

Labels must be grounded in independent, authoritative clinical/regulatory references—**not** the databases ingested into the HerbRx graph:

- **Allowed**:
  - **LiverTox** (NLM)
  - **FDA Drug Labels** (DailyMed / Drugs@FDA)
  - **Published human PK / clinical DDI studies** (PubMed / PMC)
  - **NaPDI-related lists** (Natural Product-Drug Interaction Center)
- **Disallowed (graph-ingested / circular sources)**:
  - Do **not** label from DDInter, ChEMBL, BindingDB, FooDB, Dr. Duke's, or HerbRx's own graph/pipeline outputs.

## 4. What Counts as Evidence

- **Human clinical / PK DDI studies** (controlled crossover trials, steady-state PK studies, FDA label DDI sections) take precedence over case reports and in vitro assays.
- **Case reports** alone may support `minor`/`moderate` or `major` only when clinically well-documented (e.g., dechallenge/rechallenge or therapeutic drug monitoring).
- **In vitro-only** data (e.g., isolated CYP inhibition IC50 without human PK confirmation) is insufficient by itself to label a `major` or `contraindicated` clinical interaction unless corroborated by human data or an FDA label.

## 5. Recording Citations Without Copying Text

Every labeled case (`label_status != "unlabeled"`) must have at least one citation in `citations[]`:

- `source`: Short source name (e.g., `"FDA Label"`, `"LiverTox"`, `"PubMed"`, `"NaPDI"`).
- `id_or_url`: Identifier or canonical URL (e.g., `"PMID:12345678"`, `"https://dailymed.nlm.nih.gov/..."`).
- `retrieved_date`: ISO date `YYYY-MM-DD`.
- **Never copy or paste** full paragraphs, abstracts, or label prose into `gold.jsonl`. Record only structured identifiers and concise paraphrases in `notes` if needed.
