"""key_constituents expansion: PubChem lookup, sentence-level PMID confirmation, CSV merge."""

from __future__ import annotations

import json
from pathlib import Path

import httpx

from herbrx.ingest import constituents
from herbrx.ingest.constituents import (
    Candidate,
    Resolved,
    Throttle,
    append_rows,
    blank_citation_rows,
    confirm_containment_pmid,
    existing_pairs,
    expand_key_constituents,
    select_rows,
    supports_containment,
    to_csv_row,
)

CAND = Candidate(
    "botanical:curcuma_longa", "curcumin", "curcumin", ("Curcuma longa", "turmeric"), ("curcumin",)
)
HEADER = (
    "source_entity_id,phytochemical_name,inchikey,smiles,target_uniprot_id,relationship_type,"
    "mechanism,evidence_level,citation,notes\n"
)


def test_supports_containment_needs_one_sentence_and_word_boundaries() -> None:
    yes = "Curcumin, an active component of turmeric, has many effects."
    assert supports_containment(yes, CAND)
    split = "Turmeric is a spice. Curcumin was measured in plasma."  # no single sentence
    assert not supports_containment(split, CAND)
    assert not supports_containment("Supercurcumin is a component of turmeric.", CAND)
    assert not supports_containment("Curcumin and turmeric were compared.", CAND)  # no containment


def _article(pmid: int, abstract: str) -> str:
    return (
        f"<PubmedArticle><MedlineCitation><PMID>{pmid}</PMID><Article>"
        f"<ArticleTitle>T{pmid}</ArticleTitle><Abstract><AbstractText>{abstract}</AbstractText>"
        "</Abstract></Article></MedlineCitation></PubmedArticle>"
    )


def _eutils(ids: list[str], articles: str) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("esearch.fcgi"):
            return httpx.Response(200, json={"esearchresult": {"idlist": ids}})
        return httpx.Response(200, text=f"<PubmedArticleSet>{articles}</PubmedArticleSet>")

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_confirmation_skips_excluded_pmids_and_unsupported_abstracts(monkeypatch) -> None:
    monkeypatch.setattr(constituents.time, "sleep", lambda _s: None)
    articles = (
        _article(1, "Curcumin was studied in rats.")
        + _article(2, "Curcumin is the main constituent of turmeric.")
        + _article(3, "Turmeric contains curcumin.")
    )
    client = _eutils(["1", "2", "3"], articles)
    assert confirm_containment_pmid(CAND, client, Throttle(0), exclude={2}) == 3
    assert confirm_containment_pmid(CAND, client, Throttle(0), exclude=set()) == 2
    only_bad = _eutils(["1"], _article(1, "Curcumin was studied in rats."))
    assert confirm_containment_pmid(CAND, only_bad, Throttle(0), exclude=set()) is None


def test_extras_need_a_citation_but_listed_compounds_do_not() -> None:
    listed = CAND
    extra = Candidate("food:x", "foo", "foo", ("x",), ("foo",), user_listed=False)
    resolved = [
        Resolved(listed, inchikey="AAAAAAAAAAAAAA-BBBBBBBBBB-N", cid=1),
        Resolved(extra, inchikey="CCCCCCCCCCCCCC-DDDDDDDDDD-N", cid=2),
        Resolved(Candidate("food:y", "bar", "bar", ("y",), ("bar",)), cid=3),  # no PubChem hit
    ]
    add, skipped = select_rows(resolved, present=set())
    assert [a.candidate.compound for a in add] == ["curcumin"]
    assert [s.candidate.compound for s in skipped] == ["foo", "bar"]
    assert to_csv_row(add[0])["citation"] == ""  # blank, not invented
    add[0].pmid = 26528921
    assert to_csv_row(add[0])["citation"] == "PMID:26528921"
    assert select_rows(resolved[:1], present={("botanical:curcuma_longa", "curcumin")}) == ([], [])


def test_append_keeps_comments_and_is_idempotent(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(constituents.time, "sleep", lambda _s: None)
    csv_path = tmp_path / "kc.csv"
    csv_path.write_text(HEADER + "# TODO: keep this comment\n", encoding="utf-8")
    todo = tmp_path / "todo.md"
    todo.write_text("# Curation TODO Log\n\nmanual text\n", encoding="utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        if "pubchem" in request.url.host:
            props = {"CID": 969516, "InChIKey": "VFLDPWHFBUODDF-FCXRPNKRSA-N", "SMILES": "COC"}
            return httpx.Response(200, json={"PropertyTable": {"Properties": [props]}})
        if request.url.path.endswith("esearch.fcgi"):
            return httpx.Response(200, json={"esearchresult": {"idlist": ["7"]}})
        return httpx.Response(200, text=f"<S>{_article(7, 'Turmeric contains curcumin.')}</S>")

    kwargs = {
        "csv_path": csv_path,
        "todo_path": todo,
        "client": httpx.Client(transport=httpx.MockTransport(handler)),
        "cache_path": tmp_path / "cache.json",
        "candidates": [CAND],
    }
    added, _ = expand_key_constituents(**kwargs)
    assert len(added) == 1
    text = csv_path.read_text(encoding="utf-8")
    assert "# TODO: keep this comment" in text and "PMID:7" in text
    assert existing_pairs(csv_path) == {("botanical:curcuma_longa", "curcumin")}
    assert json.loads((tmp_path / "cache.json").read_text())["curcumin"]["cid"] == 969516
    again, _ = expand_key_constituents(**kwargs)
    assert again == [] and text == csv_path.read_text(encoding="utf-8")
    assert "manual text" in todo.read_text(encoding="utf-8")
    assert blank_citation_rows(csv_path) == []


def test_append_rows_adds_trailing_newline(tmp_path: Path) -> None:
    path = tmp_path / "kc.csv"
    path.write_text(HEADER.rstrip("\n"), encoding="utf-8")
    append_rows(path, [to_csv_row(Resolved(CAND, inchikey="K", smiles="C,C", cid=1))])
    assert path.read_text(encoding="utf-8").count("\n") == 2
