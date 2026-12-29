"""Optional raw sources (IMPPAT, Dr. Duke's, BindingDB) are skipped with a clear log line."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from herbrx.graph.loaders.bioactivity import parse_bindingdb_tsv
from herbrx.graph.loaders.composition import _parse_botanical_csv
from herbrx.graph.loaders.substrates import parse_fda_substrates_csv


def test_missing_optional_sources_log_and_return_empty(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        assert _parse_botanical_csv(tmp_path / "imppat.csv", "imppat") == []
        assert _parse_botanical_csv(tmp_path / "duke.csv", "dr_dukes") == []
        assert parse_bindingdb_tsv(tmp_path / "BindingDB_All.tsv") == []
    text = caplog.text
    assert "optional source 'imppat' not found" in text
    assert "optional source 'dr_dukes' not found" in text
    assert "optional source 'bindingdb' not found" in text
    assert "docs/MANUAL_STEPS.md" in text


def test_missing_fda_table_is_logged_as_required(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        assert parse_fda_substrates_csv(tmp_path / "nope.csv") == []
    assert "required source 'fda_ddi_table' not found" in caplog.text


def test_present_source_is_not_skipped(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    path = tmp_path / "imppat.csv"
    path.write_text(
        "botanical_name,phytochemical_name,smiles,inchikey,citation\n", encoding="utf-8"
    )
    with caplog.at_level(logging.WARNING):
        assert _parse_botanical_csv(path, "imppat") == []
    assert "not found" not in caplog.text
