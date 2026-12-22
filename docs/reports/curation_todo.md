# Curation TODO Log

Rows below require human verification of a primary PMID or DOI before uncommenting in `data/curated/`.

## `data/curated/key_constituents.csv`
- `botanical:piper_nigrum` -> `piperine` -> `CYP3A4` (`P08684`) and `ABCB1` (`P08183`): needs verified primary PMIDs.
- `botanical:curcuma_longa` -> `curcumin` -> `CYP2C9` (`P11712`) and `CYP3A4` (`P08684`) (`IN_VITRO`): needs verified primary in vitro PMIDs.

## `data/curated/nr_regulation.csv`
- `NR1I2` (`O75469`) -> `CYP3A4` (`P08684`), `CYP2C9` (`P11712`): needs verified PMIDs.
- `AHR` (`P35869`) -> `CYP1A2` (`P05177`): needs verified PMID.

## `data/curated/clinical_interactions.csv`
- `botanical:hypericum_perforatum` -> `drug:midazolam` (`INTERACTS_WITH`)
- `botanical:hypericum_perforatum` -> `drug_class:SSRI` (`INTERACTS_WITH`)
- `food:citrus_paradisi` -> `drug:simvastatin` (`INTERACTS_WITH`)
