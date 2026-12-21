# Curation TODO Log

Rows below require human verification of a primary PMID or DOI before uncommenting in `data/curated/`.

## `data/curated/key_constituents.csv`
- `food:citrus_paradisi` -> `bergamottin` -> `CYP3A4` (`P08684`, time-dependent inhibition): needs verified primary CYP3A4 TDI PMID.
- `food:citrus_paradisi` -> `6',7'-dihydroxybergamottin` -> `CYP3A4` (`P08684`, time-dependent inhibition): needs verified primary CYP3A4 TDI PMID.
- `botanical:piper_nigrum` -> `piperine` -> `CYP3A4` (`P08684`) and `ABCB1` (`P08183`): needs verified primary PMIDs.
- `botanical:curcuma_longa` -> `curcumin` -> `CYP2C9` (`P11712`) and `CYP3A4` (`P08684`) (`IN_VITRO`): needs verified primary in vitro PMIDs.
- `botanical:cannabis_sativa` -> `cannabidiol` -> `CYP2C19` (`P33261`) and `CYP3A4` (`P08684`): needs verified primary PMIDs.

## `data/curated/nr_regulation.csv`
- `NR1I2` (`O75469`) -> `CYP3A4` (`P08684`), `ABCB1` (`P08183`), `CYP2C9` (`P11712`): needs verified PMIDs.
- `AHR` (`P35869`) -> `CYP1A2` (`P05177`): needs verified PMID.

## `data/curated/clinical_interactions.csv`
- `botanical:hypericum_perforatum` -> `drug:midazolam` (`INTERACTS_WITH`)
- `botanical:hypericum_perforatum` -> `drug:warfarin` (`INTERACTS_WITH`)
- `botanical:hypericum_perforatum` -> `drug_class:SSRI` (`INTERACTS_WITH`)
- `food:citrus_paradisi` -> `drug:simvastatin` (`INTERACTS_WITH`)
