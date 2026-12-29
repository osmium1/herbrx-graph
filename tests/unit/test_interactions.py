"""Interaction extraction pipeline (fake LLM, fake linker) and clinical-loader merge."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from herbrx.graph.loaders.clinical import load_clinical_interactions
from herbrx.ingest.documents import DocumentSection, RawDocument
from herbrx.ingest.interactions import (
    CSV_FIELDS,
    RawTriple,
    Window,
    build_windows,
    check_triple,
    extract,
    missing_api_key,
    run_pipeline,
    to_row,
    write_extracted_csv,
)
from herbrx.llm.client import LLMClient
from herbrx.normalize.linker import Candidate, LinkResult
from herbrx.vector.chunking import MentionTagger

PASSAGE = (
    "St. John's wort may decrease warfarin concentrations. "
    "Garlic supplements were also discussed in an unrelated context."
)
QUOTE = "St. John's wort may decrease warfarin concentrations."


def _window(source: str = "nccih", title: str = "St John's wort") -> Window:
    return Window("nccih:sjw", source, "https://example.org/sjw", "Interactions", title, PASSAGE)


def _triple(**kw: str) -> RawTriple:
    base = {
        "agent": "St. John's wort",
        "target": "warfarin",
        "effect": "May lower warfarin concentrations.",
        "direction": "decreases_exposure",
        "quote": QUOTE,
    }
    return RawTriple(**{**base, **kw})


class FakeLinker:
    """Links a fixed table of mentions; unknown mentions are UNLINKED, 'ginseng' AMBIGUOUS."""

    TABLE = {
        "st. john's wort": ("botanical:hypericum_perforatum", "botanical"),
        "warfarin": ("drug:warfarin", "drug"),
        "this drug": ("drug:nothing", "drug"),
        "ssri": ("drug_class:ssri", "drug_class"),
        "calcium": ("supplement:calcium", "supplement"),
    }

    def link(self, mention: str, type_hint: str | None = None) -> LinkResult:
        key = mention.lower()
        if key == "ginseng":
            cands = [Candidate("botanical:a", "a", "botanical", 1.0, "x")] * 2
            return LinkResult(mention, key, "AMBIGUOUS", cands)
        if key not in self.TABLE:
            return LinkResult(mention, key, "UNLINKED", [])
        eid, etype = self.TABLE[key]
        return LinkResult(mention, key, "LINKED", [Candidate(eid, key, etype, 1.0, "exact")])


def _llm(tmp_path: Path, extraction: Any, supports: bool = True) -> LLMClient:
    def completion(**kwargs: Any) -> Any:
        system = kwargs["messages"][0]["content"]
        body = extraction if "extract" in system.lower() else {"supports": supports, "reason": "x"}
        content = json.dumps(body)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))], usage=None
        )

    return LLMClient(cache_dir=tmp_path / "cache", completion_fn=completion)


def test_build_windows_keeps_only_passages_that_mention_an_agent() -> None:
    tagger = MentionTagger(
        {"st john s wort": {"botanical:hypericum_perforatum"}, "warfarin": {"drug:warfarin"}}
    )
    doc = RawDocument(
        doc_id="dailymed:1",
        source="dailymed",
        title="warfarin",
        url="https://dm/1",
        evidence_level_hint="CURATED_AUTHORITATIVE",
        sections=[
            DocumentSection(section="Drug Interactions", text="St. John's wort lowers it."),
            DocumentSection(section="Contraindications", text="Only warfarin is mentioned."),
        ],
    )
    windows = build_windows([doc], tagger)
    assert [w.section for w in windows] == ["Drug Interactions"]


def test_accepts_a_fully_supported_triple(tmp_path: Path) -> None:
    llm = _llm(tmp_path, {"triples": [_triple().__dict__]})
    assert [t.agent for t in extract(llm, _window())] == ["St. John's wort"]
    accepted, reason = check_triple(_triple(), _window(), FakeLinker(), llm)
    assert reason == "ok" and accepted is not None
    assert (accepted.source_entity_id, accepted.target_entity_id) == (
        "botanical:hypericum_perforatum",
        "drug:warfarin",
    )


@pytest.mark.parametrize(
    ("triple_kw", "expected"),
    [
        ({"quote": "St. John's wort strongly lowers warfarin."}, "quote not found"),
        ({"agent": "turmeric"}, "agent not in quote"),
        ({"target": "digoxin"}, "target not in quote"),
        ({"effect": "Take 300 mg daily."}, "guardrails"),
        ({"effect": "It is safe to combine."}, "guardrails"),
        ({"quote": " ".join(["word"] * 61)}, "quote too long"),
    ],
)
def test_deterministic_gates_reject(
    tmp_path: Path, triple_kw: dict[str, str], expected: str
) -> None:
    llm = _llm(tmp_path, {"triples": []})
    accepted, reason = check_triple(_triple(**triple_kw), _window(), FakeLinker(), llm)
    assert accepted is None and expected in reason


def test_linker_and_critic_gates(tmp_path: Path) -> None:
    window = Window("d", "nccih", "u", "s", "t", "Ginseng may decrease warfarin effects. Plus.")
    amb = RawTriple(
        "Ginseng", "warfarin", "e", "unspecified", "Ginseng may decrease warfarin effects."
    )
    assert "agent not linked" in check_triple(amb, window, FakeLinker(), _llm(tmp_path, {}))[1]
    unknown = _triple(target="warfarin")
    window2 = Window(
        "d", "nccih", "u", "s", "t", "St. John's wort may decrease warfarin concentrations."
    )
    ok_llm = _llm(tmp_path, {}, supports=False)
    assert "critic" in check_triple(unknown, window2, FakeLinker(), ok_llm)[1]


def test_label_may_refer_to_its_own_drug(tmp_path: Path) -> None:
    window = Window(
        "dailymed:1",
        "dailymed",
        "https://dm/1",
        "Drug Interactions",
        "warfarin",
        "St. John's wort may decrease the effect of this drug.",
    )
    t = RawTriple(
        "St. John's wort",
        "warfarin",
        "May lower effect.",
        "decreases_effect",
        "St. John's wort may decrease the effect of this drug.",
    )
    accepted, reason = check_triple(t, window, FakeLinker(), _llm(tmp_path, {}))
    assert reason == "ok" and accepted is not None and accepted.target_entity_id == "drug:warfarin"


def test_pipeline_dedupes_pairs_and_writes_csv_without_severity(tmp_path: Path) -> None:
    llm = _llm(tmp_path, {"triples": [_triple().__dict__, _triple().__dict__, {"agent": ""}]})
    accepted, reasons = run_pipeline([_window()], llm, FakeLinker())
    assert len(accepted) == 1 and reasons["ok"] == 2
    path = tmp_path / "extracted.csv"
    assert write_extracted_csv(accepted, path) == 1
    row = next(csv.DictReader(path.open()))
    assert list(row) == CSV_FIELDS
    assert row["severity_hint"] == "" and row["evidence_level"] == "LABEL"
    assert row["evidence_id"].startswith("ev:label_extracted:")
    assert (
        row["source_url"] == "https://example.org/sjw" and row["direction"] == "decreases_exposure"
    )
    assert to_row(accepted[0])["evidence_id"] == row["evidence_id"]  # deterministic


def test_missing_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **k: False)
    assert missing_api_key("gpt-4o-mini") == "OPENAI_API_KEY"
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    assert missing_api_key("gpt-4o-mini") is None
    assert missing_api_key("some-local-model") is None


class _Session:
    def __init__(self, calls: list[tuple[str, dict[str, Any]]]) -> None:
        self.calls = calls

    def __enter__(self) -> _Session:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def run(self, query: str, **params: Any) -> Any:
        self.calls.append((query, params))
        return SimpleNamespace(single=lambda: None)


class _Driver:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def session(self) -> _Session:
        return _Session(self.calls)


def _write_clinical(path: Path, rows: list[dict[str, str]]) -> None:
    fields = sorted({k for r in rows for k in r})
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def test_loader_merges_extracted_rows_with_precedence_and_holdout(tmp_path: Path) -> None:
    base = {"relationship_type": "INTERACTS_WITH", "evidence_level": "CLINICAL_PK"}
    curated = tmp_path / "curated.csv"
    _write_clinical(
        curated,
        [
            {
                **base,
                "source_entity_id": "botanical:a",
                "target_entity_id": "drug:x",
                "citation": "PMID:1",
            }
        ],
    )
    extracted = tmp_path / "extracted.csv"
    ext = {**base, "evidence_level": "LABEL", "source": "dailymed", "citation": "https://dm/1"}
    _write_clinical(
        extracted,
        [
            {
                **ext,
                "source_entity_id": "botanical:a",
                "target_entity_id": "drug:x",
                "evidence_id": "ev:dup",
            },
            {
                **ext,
                "source_entity_id": "botanical:b",
                "target_entity_id": "drug:y",
                "evidence_id": "ev:keep",
            },
            {
                **ext,
                "source_entity_id": "botanical:c",
                "target_entity_id": "drug:z",
                "evidence_id": "ev:held",
            },
        ],
    )
    driver = _Driver()
    counts = load_clinical_interactions(
        driver,  # type: ignore[arg-type]
        clinical_path=curated,
        extracted_path=extracted,
        holdout_keys={("botanical:c", "drug:z")},
    )
    assert counts == {"INTERACTS_WITH": 2, "ASSOCIATED_WITH": 0}
    rel_rows = [
        r for q, p in driver.calls if "MERGE (a)-[r:INTERACTS_WITH]" in q for r in p["rows"]
    ]
    by_pair = {(r["source_entity_id"], r["target_entity_id"]): r for r in rel_rows}
    assert set(by_pair) == {("botanical:a", "drug:x"), ("botanical:b", "drug:y")}
    assert by_pair[("botanical:a", "drug:x")]["source"] == "curated_clinical"  # curated wins
    assert by_pair[("botanical:b", "drug:y")]["source"] == "dailymed"
    assert by_pair[("botanical:b", "drug:y")]["evidence_id"] == "ev:keep"
    assert all(r["evidence_id"] and r["source"] for r in rel_rows)  # provenance rule
