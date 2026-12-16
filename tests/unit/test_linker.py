"""Offline unit tests for normalization, synonym table, and EntityLinker."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest
import yaml

from herbrx.normalize.linker import EntityLinker
from herbrx.normalize.synonyms import build_entity_catalog, normalize_text


@pytest.fixture(scope="module")
def built_linker(tmp_path_factory: pytest.TempPathFactory) -> tuple[EntityLinker, Path]:
    out_dir = tmp_path_factory.mktemp("entities")
    report_path = out_dir / "entities_coverage.md"
    result = build_entity_catalog(
        scope_path=Path("configs/scope.yaml"),
        synonyms_seed_path=Path("configs/synonyms_seed.yaml"),
        output_dir=out_dir,
        coverage_report_path=report_path,
        foodb_path=out_dir / "nonexistent_foodb.csv",
        resolve_external=False,
    )
    linker = EntityLinker.from_parquet(
        entities_path=result.entities_path,
        synonyms_path=result.synonyms_path,
        fuzzy_threshold=80.0,
        enable_embeddings=False,
    )
    return linker, out_dir


def test_normalize_text_strips_dosage_and_punctuation() -> None:
    assert normalize_text("St. John's wort 300mg capsule") == "st john s wort"
    assert normalize_text("Curcuma longa root powder 500 mg tablet") == "curcuma longa"
    assert normalize_text("Ginkgo biloba extract 120mg") == "ginkgo biloba"
    assert normalize_text("Grapefruit juice") == "grapefruit juice"


def test_no_duplicate_synonyms(built_linker: tuple[EntityLinker, Path]) -> None:
    _, out_dir = built_linker
    syn_df = pd.read_parquet(out_dir / "synonyms.parquet")
    assert not syn_df.duplicated(subset=["synonym_norm", "entity_id"]).any()


def test_every_canonical_name_links(built_linker: tuple[EntityLinker, Path]) -> None:
    linker, _ = built_linker
    scope = yaml.safe_load(Path("configs/scope.yaml").read_text(encoding="utf-8"))

    for section in ("botanicals", "foods", "supplements", "drugs", "drug_classes"):
        for item in scope.get(section, []):
            name = item["name"]
            res = linker.link(name)
            assert res.status == "LINKED", f"Failed to link canonical {section}: {name} -> {res}"
            assert res.candidates[0].score == 1.0
            assert res.candidates[0].canonical_name == name

    for item in scope.get("proteins", []):
        sym = item["symbol"]
        res = linker.link(sym)
        assert res.status == "LINKED", f"Failed to link protein: {sym} -> {res}"
        assert res.candidates[0].score == 1.0
        assert res.candidates[0].canonical_name == sym


def test_turmeric_and_ashwagandha_synonyms(built_linker: tuple[EntityLinker, Path]) -> None:
    linker, _ = built_linker

    turmeric_ids = {
        linker.link(m).candidates[0].entity_id for m in ("haldi", "turmeric", "Curcuma longa")
    }
    assert turmeric_ids == {"botanical:curcuma_longa"}

    ashwa_ids = {
        linker.link(m).candidates[0].entity_id
        for m in ("ashwagandha", "Indian ginseng", "Withania somnifera")
    }
    assert ashwa_ids == {"botanical:withania_somnifera"}


def test_ambiguous_brahmi_and_ginseng(built_linker: tuple[EntityLinker, Path]) -> None:
    linker, _ = built_linker

    brahmi = linker.link("brahmi")
    assert brahmi.status == "AMBIGUOUS"
    assert {c.canonical_name for c in brahmi.candidates} == {
        "Bacopa monnieri",
        "Centella asiatica",
    }

    ginseng = linker.link("ginseng")
    assert ginseng.status == "AMBIGUOUS"
    assert {c.canonical_name for c in ginseng.candidates} == {
        "Panax ginseng",
        "Panax quinquefolius",
        "Eleutherococcus senticosus",
    }


NOISY_MENTIONS: list[tuple[str, str, bool]] = [
    ("tumeric", "Curcuma longa", True),
    ("tumeric 500mg capsule", "Curcuma longa", True),
    ("St Johns wort 300mg capsule", "Hypericum perforatum", False),
    ("St. John wort extract", "Hypericum perforatum", True),
    ("grapefruit juice", "Citrus paradisi", False),
    ("grapefriut juice", "Citrus paradisi", True),
    ("ashwaganda 500mg", "Withania somnifera", True),
    ("ashwagandha root powder", "Withania somnifera", False),
    ("ginko biloba 120mg", "Ginkgo biloba", True),
    ("milk thistel extract", "Silybum marianum", True),
    ("echinacia capsule", "Echinacea purpurea", True),
    ("valerian root 400mg", "Valeriana officinalis", False),
    ("valeriann", "Valeriana officinalis", True),
    ("kava kava extract", "Piper methysticum", False),
    ("licorice root powder", "Glycyrrhiza glabra", False),
    ("saw palmeto 320mg", "Serenoa repens", True),
    ("black cohoshh", "Cimicifuga racemosa", True),
    ("fenugrek seed", "Trigonella foenum-graecum", True),
    ("black peper extract", "Piper nigrum", True),
    ("boswelia serrata", "Boswellia serrata", True),
    ("chamomille tea", "Matricaria chamomilla", True),
    ("elderbery extract", "Sambucus nigra", True),
    ("cranbery juice", "Vaccinium macrocarpon", True),
    ("rhodiola roseaa", "Rhodiola rosea", True),
    ("warfarine 5mg tablet", "warfarin", True),
    ("atorvastatine 20mg", "atorvastatin", True),
    ("omeprazol 20mg capsule", "omeprazole", True),
    ("metformine 500mg tablet", "metformin", True),
    ("sertralin 50mg", "sertraline", True),
    ("fluoxetin 20mg capsule", "fluoxetine", True),
]


@pytest.mark.parametrize("mention,expected_canonical,expect_fuzzy", NOISY_MENTIONS)
def test_noisy_mentions_link(
    built_linker: tuple[EntityLinker, Path],
    mention: str,
    expected_canonical: str,
    expect_fuzzy: bool,
) -> None:
    linker, _ = built_linker
    res = linker.link(mention)
    assert res.status == "LINKED", f"Mention '{mention}' returned {res}"
    assert res.candidates[0].canonical_name == expected_canonical
    if expect_fuzzy:
        assert res.candidates[0].method == "fuzzy"


def test_gibberish_returns_unlinked(built_linker: tuple[EntityLinker, Path]) -> None:
    linker, _ = built_linker
    res = linker.link("xyzzyqwerty123")
    assert res.status == "UNLINKED"
    assert res.candidates == []
