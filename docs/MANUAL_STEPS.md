# Manual Download & Human Judgment Steps

This file documents any external datasets or verification steps that cannot be automated cleanly and must be performed manually.

## 1. FooDB (`Food.csv`, `Content.csv`, `Compound.csv`)

- **Source**: FooDB Downloads
- **Exact URL**: `https://foodb.ca/downloads` (download the CSV archive, e.g., `foodb_2020_04_07_csv.tar.gz`)
- **Expected filenames**: `Food.csv`, `Content.csv`, `Compound.csv` (already extracted in `data/raw/foodb/`)
- **Target path**: `data/raw/foodb/`
- **Notes**: Used by `herbrx build-entities` and `herbrx graph build` (composition loader, filtered to `quantified` / `detected` status).

## 2. FDA CYP & Transporter Substrate Tables

- **Source**: FDA Drug Development and Drug Interactions: Table of Substrates, Inhibitors and Inducers
- **Exact URL**: `https://www.fda.gov/drugs/drug-interactions-labeling/drug-development-and-drug-interactions-table-substrates-inhibitors-and-inducers`
- **Expected filename**: `fda_substrates.csv` (exported/prepared CSV with columns `drug_name,protein_symbol,role,fm,citation`)
- **Target path**: `data/raw/fda_tables/fda_substrates.csv`
- **Notes**: `role` should be `major` (sensitive/moderate sensitive index substrate) or `minor`; leave `fm` blank if not stated by the FDA table.

## 3. IMPPAT (Indian Medicinal Plants, Phytochemistry And Therapeutics)

- **Source**: IMPPAT 2.0
- **Exact URL**: `https://cb.imsc.res.in/imppat/`
- **Expected filename**: `imppat_phytochemicals.csv` (columns `botanical_name,phytochemical_name,smiles,inchikey,citation`)
- **Target path**: `data/raw/imppat/imppat_phytochemicals.csv`

## 4. Dr. Duke's Phytochemical and Ethnobotanical Databases

- **Source**: USDA ARS Dr. Duke's Database
- **Exact URL**: `https://phytochem.nal.usda.gov/`
- **Expected filename**: `dr_dukes_phytochemicals.csv` (columns `botanical_name,phytochemical_name,smiles,inchikey,citation`)
- **Target path**: `data/raw/dr_dukes/dr_dukes_phytochemicals.csv`

## 5. BindingDB

- **Source**: BindingDB Downloads (Human / All TSV)
- **Exact URL**: `https://www.bindingdb.org/rwd/bind/chemsearch/marvin/Download.jsp`
- **Expected filename**: `BindingDB_All.tsv` (or a filtered subset TSV)
- **Target path**: `data/raw/bindingdb/BindingDB_All.tsv`
- **Notes**: Parsed for human targets matching `configs/scope.yaml` proteins (`Ki`/`IC50` in nM -> µM, dropping `>` relations and missing units).
