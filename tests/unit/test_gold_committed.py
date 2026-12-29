"""Checks on the committed gold.jsonl and its frozen test split."""

from __future__ import annotations

from eval.gold.validate import validate_gold


def test_committed_gold_is_consistent() -> None:
    """The committed gold.jsonl validates against the committed freeze hash."""
    report = validate_gold()
    assert report.errors == []
    assert report.category_counts["NOISY_INPUT"] == 25
