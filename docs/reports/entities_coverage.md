# Entity Catalog Coverage Report

- **Total entities**: 245
- **Total normalized synonyms**: 541
- **FooDB enrichment**: pending manual download (see docs/MANUAL_STEPS.md)

## Counts by Entity Type

| Entity Type | Count |
| --- | ---: |
| drug | 161 |
| botanical | 49 |
| food | 9 |
| supplement | 9 |
| protein | 9 |
| drug_class | 8 |

## Identifier Coverage

| Entity Type | ID Field | Resolved | Total | % |
| --- | --- | ---: | ---: | ---: |
| drug | `rxcui` | 161 | 161 | 100.0% |
| drug | `atc_codes` | 159 | 161 | 98.8% |
| botanical | `ncbi_tax_id` | 49 | 49 | 100.0% |
| food | `ncbi_tax_id` | 9 | 9 | 100.0% |
| food | `foodb_id` | 0 | 9 | 0.0% |
| protein | `uniprot_id` | 9 | 9 | 100.0% |
| protein | `hgnc_symbol` | 9 | 9 | 100.0% |

## Unresolved Entities

None — all attempted external IDs resolved.
