# Curated Seed Data (`data/curated/`)

Human-verified seed tables checked into git. Every active row **must** have a verified `citation` (PMID or DOI). Rows without a verified citation are commented out with `# TODO` and tracked in [curation_todo.md](../../docs/reports/curation_todo.md).

## 1. `key_constituents.csv`
Maps in-scope botanicals/foods to key phytochemicals (and optional bioactivity/NR seed links) so composition loaders keep the graph focused on mechanistically relevant compounds.

Columns:
- `source_entity_id`: Canonical entity ID (e.g., `botanical:hypericum_perforatum`, `food:citrus_paradisi`)
- `phytochemical_name`: Common name of phytochemical
- `inchikey`: Canonical InChIKey
- `smiles`: SMILES string (optional)
- `target_uniprot_id`: Target protein UniProt ID (optional, for curated bioactivity/NR seed)
- `relationship_type`: `CONTAINS` | `INHIBITS` | `ACTIVATES`
- `mechanism`: Mechanism note (e.g., `PXR_AGONIST`, `TIME_DEPENDENT_INHIBITION`, `INHIBITION`)
- `evidence_level`: `CLINICAL_PK` | `IN_VITRO` | `CURATED_SEED`
- `citation`: Verified PMID or DOI (required for active rows)
- `notes`: Free-text provenance notes

`CONTAINS` rows for the ~26 compounds beyond the original seed were added by `herbrx ingest constituents`: InChIKey/SMILES from PubChem PUG-REST, and a citation only when one sentence of a fetched PubMed abstract names the plant, the compound and a containment phrase (gold-cited PMIDs are never used). Rows without a confirmed citation would be listed in `docs/reports/curation_todo.md`.

## 2. `nr_regulation.csv`
Nuclear receptor (`NR1I2`/PXR, `AHR`) transcriptional upregulation of ADME enzymes and transporters (`UPREGULATES` edges).

Columns:
- `nr_uniprot_id`: Nuclear receptor UniProt ID (`O75469` for NR1I2/PXR, `P35869` for AHR)
- `nr_symbol`: `NR1I2` or `AHR`
- `target_uniprot_id`: Regulated protein UniProt ID
- `target_symbol`: Regulated protein HGNC symbol
- `evidence_level`: `CURATED_SEED` | `LITERATURE`
- `citation`: Verified PMID or DOI
- `notes`: Notes

## 3. `clinical_interactions.csv`
Curated clinical or class-level `INTERACTS_WITH` and `ASSOCIATED_WITH` edges.

Columns:
- `source_entity_id`: Botanical, food, or supplement entity ID
- `target_entity_id`: Drug, drug_class, or clinical_effect entity ID
- `relationship_type`: `INTERACTS_WITH` | `ASSOCIATED_WITH`
- `severity_hint`: `contraindicated` | `major` | `moderate` | `minor` | ``
- `evidence_level`: `CLINICAL_TRIAL` | `CLINICAL_PK` | `CASE_REPORT` | `IN_VITRO`
- `mechanism_summary`: Short mechanistic summary
- `citation`: Verified PMID or DOI
- `notes`: Notes
