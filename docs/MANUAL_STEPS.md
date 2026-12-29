# Manual Download & Human Judgment Steps

This file documents any external datasets or verification steps that cannot be automated cleanly and must be performed manually.

## 1. FooDB (`Food.csv`, `Content.csv`, `Compound.csv`)

- **Source**: FooDB Downloads
- **Exact URL**: `https://foodb.ca/downloads` (download the CSV archive, e.g., `foodb_2020_04_07_csv.tar.gz`)
- **Expected filenames**: `Food.csv`, `Content.csv`, `Compound.csv` (already extracted in `data/raw/foodb/`)
- **Target path**: `data/raw/foodb/`
- **Notes**: Used by `herbrx build-entities` and `herbrx graph build` (composition loader, filtered to `quantified` / `detected` status).

## 2. FDA CYP & Transporter Substrate Tables (automatic; manual fallback below)

- **Command**: `uv run herbrx ingest fda-tables` downloads the FDA page (robots.txt respected, one request, cached in `data/raw/fda_tables/`), parses the clinical CYP index-substrate table (Table 2-1) and the in vitro transporter substrate table (Table 3-1), keeps scope proteins and scope drugs only, and writes `data/raw/fda_tables/fda_substrates.csv` plus `data/manifests/fda_tables.json`.
- **Coverage note**: the page lists *examples* only (about 14 rows fall in scope), so many scope drugs have no `SUBSTRATE_OF` edge. This is a data limitation, not a parsing bug.
- **Manual fallback** (only if the command prints "FDA page could not be fetched"):
  1. Open `https://www.fda.gov/drugs/drug-interactions-labeling/drug-development-and-drug-interactions-table-substrates-inhibitors-and-inducers` in a browser.
  2. Save the page as HTML to `data/raw/fda_tables/substrates_inhibitors_inducers.html`.
  3. Re-run `uv run herbrx ingest fda-tables` (it reads the saved file instead of fetching).

## 3. IMPPAT (Indian Medicinal Plants, Phytochemistry And Therapeutics) — optional

- **Source**: IMPPAT 2.0, `https://cb.imsc.res.in/imppat/`
- **Expected file**: `data/raw/imppat/imppat_phytochemicals.csv` (columns `botanical_name,phytochemical_name,smiles,inchikey,citation`)
- **If missing**: `herbrx graph build` logs `optional source 'imppat' not found ...; skipping` and continues.

## 4. Dr. Duke's Phytochemical and Ethnobotanical Databases — optional

- **Source**: USDA ARS Dr. Duke's Database, `https://phytochem.nal.usda.gov/`
- **Expected file**: `data/raw/dr_dukes/dr_dukes_phytochemicals.csv` (columns `botanical_name,phytochemical_name,smiles,inchikey,citation`)
- **If missing**: logged and skipped, as above.

## 5. BindingDB — optional

- **Source**: BindingDB Downloads (Human / All TSV), `https://www.bindingdb.org/rwd/bind/chemsearch/marvin/Download.jsp`
- **Expected file**: `data/raw/bindingdb/BindingDB_All.tsv` (or a filtered subset TSV)
- **Notes**: Parsed for human targets matching `configs/scope.yaml` proteins (`Ki`/`IC50` in nM -> µM, dropping `>` relations and missing units).
- **If missing**: logged and skipped. ChEMBL (fetched automatically, see below) is the primary bioactivity source.

## 6. Automatic ingestion commands (no manual step)

These fetch from public sources with an honest user agent (`herbrx-research-bot/0.1`), robots.txt
checks, rate limiting and an on-disk cache under `data/raw/`. Only manifests under
`data/manifests/` are committed.

- `uv run herbrx ingest fda-tables` — FDA substrate tables (see section 2).
- `uv run herbrx ingest constituents` — expands `data/curated/key_constituents.csv` via PubChem;
  a citation is written only when a PubMed abstract sentence confirms it. Blank citations are
  listed in `docs/reports/curation_todo.md`.
- `uv run herbrx ingest chembl` — Ki/IC50/EC50/AC50 for curated constituents against scope proteins.
  Values are copied from ChEMBL only; nothing is estimated.
- `uv run herbrx ingest corpus` — **automatic.** Writes `data/raw/corpus/*.jsonl` from NCCIH pages,
  DailyMed "Drug Interactions"/"Contraindications" sections, PMC Open Access papers (about 15 per
  botanical/food) and CAERS (optional; skipped on failure). Every PMID listed in
  `eval/gold/gold_cited_pmids.txt` is excluded from PMC results (exclusion list only).
  Then run `uv run herbrx build-index`.
- `uv run herbrx ingest interactions` — **needs an LLM key** (`OPENAI_API_KEY` etc. in `.env`).
  Extracts candidate triples from the corpus with a verbatim quote, then runs deterministic gates
  and a critic. Accepted rows go to `data/curated/clinical_interactions_extracted.csv`
  (`evidence_level=LABEL`) and are merged by `herbrx graph build`. Severity is never extracted;
  it is graded by `src/herbrx/grading/`. Without a key the command exits with code 2;
  `--dry-run` reports the passage count without calling an LLM.
