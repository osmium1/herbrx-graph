# Preflight evaluation report

Date: 2026-12-30 · Branch: `preflight-eval` · Result: **stopped after step 2 (graph partial, vector index empty); `herbrx ask` was not run.**

## 1. Branches

All phase and gold branches are now merged into `main` (`e048cc8`, pushed).

| Branch | State before this run | Action |
|---|---|---|
| phase-1a-entities, phase-1b-gold, phase-2-graph, phase-3-vectors, phase-4-grading | ancestors of `main` (already merged) | none |
| gold-input-a | 1 commit ahead, contained in gold-finalise | merged via gold-finalise |
| gold-finalise | 7 commits ahead of `main`, 0 behind | fast-forwarded, pushed (`5ef5711`) |
| phase-5-pipeline | 5 commits ahead, branched before the fast-forward | merged with a merge commit (`e048cc8`), not a fast-forward |

- `phase-5-pipeline` conflicted with `main` in `Makefile` only (both sides added targets). Resolved by keeping both `gold-finalise` and `demo-live`.
- `make lint typecheck test` on the merged tree: ruff clean, mypy clean (52 files), **144 passed, 14 skipped**.
- `git branch -a --no-merged main` is now empty.

## 2. Services and data

`make up` required starting Docker Desktop first (the daemon was not running). `herbrx doctor`: Neo4j OK (`bolt://localhost:7687`), Qdrant OK (`http://localhost:6333`).

### Neo4j (read-only queries; matches the committed `docs/reports/graph_stats.md`)

| Label | Nodes |
|---|---:|
| Drug | 161 |
| Evidence | 67 |
| Botanical | 49 |
| Food | 9 |
| Supplement | 9 |
| Protein | 9 |
| DrugClass | 8 |
| Phytochemical | 7 |
| **Total** | **319** |

| Relationship | Edges | With `evidence_id` |
|---|---:|---:|
| BELONGS_TO | 49 | 49 |
| CONTAINS | 7 | 7 |
| INHIBITS | 6 | 6 |
| INTERACTS_WITH | 2 | 2 |
| ACTIVATES | 1 | 1 |
| UPREGULATES | 1 | 1 |
| **Total** | **66** | **66 (100%)** |

- All 66 edges also carry `source`.
- **INTERACTS_WITH edges: 2.** They correspond to the 2 data rows in `data/curated/clinical_interactions.csv` (green tea / rosuvastatin, St John's wort / warfarin). The multi-hop holdout test needs at least 20, so it would run only as a qualitative case study.
- Per `graph_stats.md`, 245 of 319 nodes have no edges (mostly Drug nodes).

### Qdrant

Collection `herbrx_chunks` exists but holds **0 chunks** (no source has any).

## 3. Missing inputs (why the graph is partial and the index is empty)

Checked against `docs/MANUAL_STEPS.md` and `data/raw/`:

| # | Download | Expected path | State |
|---|---|---|---|
| 1 | FooDB CSVs | `data/raw/foodb/` | present |
| 2 | FDA CYP/transporter substrate table | `data/raw/fda_tables/fda_substrates.csv` | **missing** |
| 3 | IMPPAT | `data/raw/imppat/imppat_phytochemicals.csv` | **missing** |
| 4 | Dr. Duke's | `data/raw/dr_dukes/dr_dukes_phytochemicals.csv` | **missing** |
| 5 | BindingDB | `data/raw/bindingdb/BindingDB_All.tsv` | **missing** |

Also missing and not listed in `MANUAL_STEPS.md`: the literature corpus `data/raw/corpus/*.jsonl` that `herbrx build-index` reads. I found no CLI command or Makefile target that produces it (the NCCIH, PMC OA, CAERS and DailyMed modules in `src/herbrx/ingest/` have no entry point), so this step is undocumented.

Only the 2 curated interaction rows and the FooDB-derived composition are in the graph. That is why INTERACTS_WITH is 2 and no document is indexed.

## 4. `herbrx ask` on the five inputs

**Not run**, per the stop rule: with an empty index and 2 interaction edges, results would not be meaningful. Inputs deferred:

1. warfarin and St John's wort
2. simvastatin with grapefruit juice
3. I take warfarin, haldi capsules and some brahmi
4. metformin with chamomile tea
5. tacrolimus and ginkgo

Not checked either: whether an LLM key is configured (no `.env` exists in the repo root).

## 5. Next steps (not done here)

1. Complete downloads 2 to 5 in `docs/MANUAL_STEPS.md`, then `herbrx graph build` and `herbrx graph stats`.
2. Produce the corpus under `data/raw/corpus/` (document how in `MANUAL_STEPS.md`), then `herbrx build-index`.
3. Re-run this preflight, including the five `herbrx ask` inputs.

---

# Re-run after `data-completion` (2026-12-30)

Commands: `herbrx graph init` / `graph build` / `graph stats`, `herbrx ingest corpus`,
`herbrx build-index`. Counts read directly from Neo4j and Qdrant.

## 1. Neo4j

| Nodes | before | after |
| --- | --- | --- |
| Botanical | 49 | 49 |
| Drug | 161 | 161 |
| DrugClass | 8 | 8 |
| Food | 9 | 9 |
| Supplement | 9 | 9 |
| Protein | 9 | 9 |
| Phytochemical | 7 | 33 |
| Evidence | 67 | 151 |
| **total** | **319** | **429** |

| Edges | before | after | source of the gain |
| --- | --- | --- | --- |
| BELONGS_TO | 49 | 49 | — |
| CONTAINS | 7 | 33 | `ingest constituents` (PubChem + PubMed-confirmed) |
| INHIBITS | 6 | 48 | `ingest chembl` (+42) |
| ACTIVATES | 1 | 3 | `ingest chembl` (+2, EC50/AC50 on NR1I2/AHR) |
| UPREGULATES | 1 | 1 | — |
| SUBSTRATE_OF | 0 | 14 | `ingest fda-tables` |
| INTERACTS_WITH | 2 | 2 | unchanged — see §4 |
| **total** | **66** | **150** | |

Edges carrying both `source` and `evidence_id`: **150 / 150 (100%)**.

## 2. Qdrant `herbrx_chunks`

| source | documents | chunks |
| --- | --- | --- |
| pmc_oa | 315 | 12,798 |
| dailymed | 128 | 367 |
| nccih | 27 | 352 |
| caers | 237 | 238 |
| **total** | **707** | **13,755** |

2,970 parent sections; children are the indexed vectors. Chunks were 0 before.
No document carries a PMID from `eval/gold/gold_cited_pmids.txt` (checked across all four files;
47 PMIDs excluded at fetch time).

## 3. Two PMC bugs found and fixed

The first corpus run returned **0** PMC documents. Two independent bugs in
`src/herbrx/ingest/pmc_oa.py`, each enough to drop every article:

1. PMC serves the accession as `pub-id-type="pmcid"` (value already `PMC…`); the parser accepted
   only `"pmc"`, so `if not pmcid: continue` discarded all articles.
2. The NonCommercial test was `"nc" in license_text`, which matches ordinary words — it rejected a
   genuine CC-BY Frontiers paper on the word **"accordance"**.

Both are covered by regression tests in `tests/unit/test_corpus_orchestration.py`.

## 4. INTERACTS_WITH is still 2 — no LLM key

`herbrx ingest interactions` fetches and selects passages without a model
(**155 documents -> 208 candidate passages**), but the extraction and critic steps need one. No
`.env` exists and no `OPENAI_API_KEY` is set, so the command exits with code 2 and writes nothing.
`data/curated/clinical_interactions_extracted.csv` was therefore **not** produced and
**0** triples were accepted, against the target of 30. This is the sole reason the count is below
20; the pipeline, its prompts and the loader merge are implemented and unit-tested.

## 5. `herbrx ask` — not run

Per the stop rule, work stopped before the five inputs because no LLM key is configured.

## 6. Remaining data limitations

- The FDA page lists *example* substrates only, so 14 SUBSTRATE_OF edges cover a fraction of the
  161 drugs; simvastatin, for one, has none.
- The 2 curated INTERACTS_WITH rows (SJW-warfarin, green tea-rosuvastatin) predate the gold set but
  coincide with two gold pairs. They are curated inputs, not copied labels; the holdout filter in
  the clinical loader exists for exactly this.
- Constituent citations are confirmed by a mechanical sentence-level text match (plant + compound +
  containment phrase in one abstract sentence), not a semantic review.
- IMPPAT, Dr. Duke's and BindingDB remain absent; each is now skipped with a log line.
