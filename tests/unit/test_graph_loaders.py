"""Offline unit tests for Phase 2 graph loaders, canonicalization, and holdouts."""

from __future__ import annotations

from pathlib import Path

from herbrx.graph.loaders.bioactivity import (
    aggregate_best_bioactivity,
    is_valid_bioactivity_assay,
    normalize_to_micromolar,
    parse_bindingdb_tsv,
)
from herbrx.graph.loaders.clinical import load_holdout_keys, sample_holdout_edges
from herbrx.graph.loaders.composition import inchikey_from_smiles
from herbrx.graph.loaders.substrates import parse_fda_substrates_csv


def test_inchikey_canonicalization_merges_salt_and_equivalent_smiles() -> None:
    # Different SMILES representations + salt counterion (.Cl) for berberine
    smiles_1 = "COC1=C(OC)C2=C[N+]3=C(C=C2C=C1)C4=CC5=C(OCO5)C=C4CC3.[Cl-]"
    smiles_2 = "COc1ccc2cc3[n+](cc2c1OC)CCc1cc2c(cc1-3)OCO2"
    ik1 = inchikey_from_smiles(smiles_1)
    ik2 = inchikey_from_smiles(smiles_2)
    assert ik1 is not None
    assert ik1 == ik2


def test_unit_normalization_nm_to_um() -> None:
    assert normalize_to_micromolar(5000, "nM") == 5.0
    assert normalize_to_micromolar(2.5, "uM") == 2.5
    assert normalize_to_micromolar(2.5, "µM") == 2.5
    assert normalize_to_micromolar(0.01, "mM") == 10.0
    assert normalize_to_micromolar(1e-6, "M") == 1.0
    assert normalize_to_micromolar(100, None) is None
    assert normalize_to_micromolar(None, "nM") is None
    assert normalize_to_micromolar(-5, "nM") is None


def test_drop_greater_than_and_non_human_assays() -> None:
    assert not is_valid_bioactivity_assay(
        relation=">", value=10000, units="nM", organism="Homo sapiens"
    )
    assert not is_valid_bioactivity_assay(
        relation="=", value=100, units=None, organism="Homo sapiens"
    )
    assert not is_valid_bioactivity_assay(
        relation="=", value=100, units="nM", organism="Rattus norvegicus"
    )
    assert is_valid_bioactivity_assay(relation="=", value=5000, units="nM", organism="Homo sapiens")


def test_bindingdb_parser_filters_and_aggregates() -> None:
    records = parse_bindingdb_tsv(
        tsv_path=Path("tests/fixtures/bindingdb_sample.tsv"),
        scope_uniprot_ids={"P08684"},
    )
    assert len(records) == 1
    rec = records[0]
    assert rec["uniprot_id"] == "P08684"
    # Best (lowest) of 5000 nM (5 uM) and 2000 nM (2 uM); >10000 and rat rows dropped
    assert rec["value_um"] == 2.0
    assert rec["assay_count"] == 2


def test_aggregate_best_bioactivity() -> None:
    agg = aggregate_best_bioactivity(
        [
            {"inchikey": "IK1", "uniprot_id": "P08684", "mechanism": "IC50", "value_um": 12.0},
            {"inchikey": "IK1", "uniprot_id": "P08684", "mechanism": "IC50", "value_um": 1.5},
        ]
    )
    assert len(agg) == 1
    assert agg[0]["value_um"] == 1.5
    assert agg[0]["assay_count"] == 2


def test_parse_fda_substrates_fixture() -> None:
    rows = parse_fda_substrates_csv(Path("tests/fixtures/fda_substrates_sample.csv"))
    assert len(rows) == 4
    by_drug = {r["drug_name"]: r for r in rows}
    assert by_drug["midazolam"]["role"] == "major"
    assert by_drug["midazolam"]["fm"] == 0.9
    assert by_drug["simvastatin"]["role"] == "major"
    assert by_drug["simvastatin"]["fm"] is None
    assert by_drug["digoxin"]["role"] == "minor"


def test_holdout_sample_and_load(tmp_path: Path) -> None:
    clinical_csv = tmp_path / "clinical.csv"
    clinical_csv.write_text(
        "source_entity_id,target_entity_id,relationship_type,severity_hint,evidence_level,mechanism_summary,citation,notes\n"
        "botanical:a,drug:x,INTERACTS_WITH,major,CLINICAL_PK,m1,PMID:1,\n"
        "botanical:b,drug:y,INTERACTS_WITH,moderate,CLINICAL_PK,m2,PMID:2,\n"
        "botanical:c,drug:z,INTERACTS_WITH,minor,CLINICAL_PK,m3,PMID:3,\n",
        encoding="utf-8",
    )
    holdout_yaml = tmp_path / "holdout.yaml"
    sampled = sample_holdout_edges(
        clinical_path=clinical_csv,
        output_path=holdout_yaml,
        frac=0.34,
        seed=42,
    )
    assert len(sampled) == 1
    keys = load_holdout_keys(holdout_yaml)
    assert len(keys) == 1
