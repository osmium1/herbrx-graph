"""PMID exclusion list shared by the ingestors (gold-cited PMIDs must not enter the corpus)."""

from __future__ import annotations

from pathlib import Path

GOLD_CITED_PMIDS = Path("eval/gold/gold_cited_pmids.txt")


def load_excluded_pmids(path: Path = GOLD_CITED_PMIDS) -> set[int]:
    """PMIDs listed one per line in the exclusion file (empty set if the file is absent)."""
    if not path.exists():
        return set()
    return {int(x) for x in path.read_text(encoding="utf-8").split() if x.strip()}
