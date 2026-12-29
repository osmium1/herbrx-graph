"""Gold validation of the 3-bin fields (NONE_DOCUMENTED needs no citation)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from eval.gold.validate import validate_gold

SCOPE = Path("configs/scope.yaml")


def _gold_line(bin_: str, citations: list[dict[str, Any]]) -> str:
    return json.dumps(
        {
            "case_id": "g1",
            "category": "HIGH_RISK",
            "input_text": "i take warfarin and some turmeric",
            "agents": [
                {"mention": "turmeric", "type": "botanical"},
                {"mention": "warfarin", "type": "drug"},
            ],
            "expected": {"gold_bin": bin_, "interaction_exists": bin_ != "NONE_DOCUMENTED"},
            "citations": citations,
            "label_status": "llm_labeled",
        }
    )


def test_validate_requires_citation_except_none_documented(tmp_path: Path) -> None:
    gold = tmp_path / "gold.jsonl"
    kwargs = {
        "gold_path": gold,
        "scope_path": SCOPE,
        "freeze_path": tmp_path / "nofreeze.sha256",
    }
    gold.write_text(_gold_line("NONE_DOCUMENTED", []) + "\n")
    assert validate_gold(**kwargs).errors == []
    gold.write_text(_gold_line("SEVERE", []) + "\n")
    assert any("at least 1 citation" in e for e in validate_gold(**kwargs).errors)
    cite = {"source": "PubMed", "id_or_url": "PMID:1", "retrieved_date": "2026-12-29", "pmid": 1}
    gold.write_text(_gold_line("SEVERE", [cite]) + "\n")
    assert validate_gold(**kwargs).errors == []
