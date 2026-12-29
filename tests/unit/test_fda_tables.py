"""FDA substrate table ingestor: parser (on a saved fixture), resolver, fetcher, CSV format."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from herbrx.graph.loaders.substrates import parse_fda_substrates_csv
from herbrx.ingest import fda_tables
from herbrx.ingest.fda_tables import (
    DrugResolver,
    FDAFetchError,
    FDAParseError,
    build_substrate_records,
    fetch_fda_html,
    parse_substrate_item,
    parse_substrate_tables,
    split_top_level,
    write_substrates_csv,
)

FIXTURE = Path("tests/fixtures/fda_ddi_tables_sample.html")
SCOPE_PROTEINS = {"CYP1A2", "CYP2C9", "CYP2C19", "CYP2D6", "CYP3A4", "ABCB1", "SLCO1B1"}


def _rows() -> dict[tuple[str, str], str]:
    parsed = parse_substrate_tables(FIXTURE.read_text(encoding="utf-8"), SCOPE_PROTEINS)
    return {(r.drug_raw, r.protein_symbol): r.role for r in parsed}


def test_split_and_marker_parsing() -> None:
    assert split_top_level("a (x,y), b[4,5-c], c") == ["a (x,y)", "b[4,5-c]", "c"]
    assert parse_substrate_item("lansoprazole (c,d)") == ("lansoprazole", {"c", "d"})
    assert parse_substrate_item("estrone (a,b,d,,h,i)")[1] == {"a", "b", "d", "h", "i"}
    assert parse_substrate_item("N-methylquinidine (NMQ) (h)") == (
        "N-methylquinidine (NMQ)",
        {"h"},
    )
    assert parse_substrate_item("omeprazole") == ("omeprazole", set())


def test_roles_come_from_footnotes_and_cyp3a_maps_to_cyp3a4() -> None:
    rows = _rows()
    assert rows[("midazolam", "CYP3A4")] == "sensitive"
    assert rows[("omeprazole", "CYP2C19")] == "sensitive"
    assert rows[("tolbutamide", "CYP2C9")] == "moderate sensitive"  # footnote c
    assert rows[("S-warfarin", "CYP2C9")] == "moderate sensitive"
    assert rows[("lansoprazole", "CYP2C19")] == "moderate sensitive"
    assert rows[("digoxin", "ABCB1")] == "other"
    assert not any(protein == "CYP2B6" for _, protein in rows)  # out of scope, and '-' anyway


def test_out_of_scope_proteins_and_group_row_footnote_g() -> None:
    rows = _rows()
    assert not any(p in {"ABCG2", "SLC22A2", "SLCO1B3"} for _, p in rows)
    assert ("pravastatin", "SLCO1B1") in rows
    narrowed = parse_substrate_tables(FIXTURE.read_text(encoding="utf-8"), {"SLCO1B1", "SLCO1B3"})
    assert ("telmisartan", "SLCO1B1") not in {(r.drug_raw, r.protein_symbol) for r in narrowed}


def test_layout_change_raises_instead_of_guessing() -> None:
    with pytest.raises(FDAParseError):
        parse_substrate_tables(
            "<html><body><table><tr><td>x</td></tr></table></body></html>", set()
        )
    no_footnote = FIXTURE.read_text(encoding="utf-8").replace("Moderately sensitive", "Other kind")
    with pytest.raises(FDAParseError):
        parse_substrate_tables(no_footnote, SCOPE_PROTEINS)


def test_resolver_exact_match_and_csv_round_trips_through_the_loader(tmp_path: Path) -> None:
    resolver = DrugResolver(
        {"warfarin": "warfarin", "coumadin": "warfarin", "midazolam": "midazolam"}
    )
    assert resolver.resolve("S-warfarin") == "warfarin"
    assert resolver.resolve("Coumadin") == "warfarin"
    assert resolver.resolve("warfarine") is None  # no fuzzy matching

    parsed = parse_substrate_tables(FIXTURE.read_text(encoding="utf-8"), SCOPE_PROTEINS)
    records, unresolved = build_substrate_records(parsed, resolver)
    assert {(r["drug_name"], r["protein_symbol"]) for r in records} == {
        ("warfarin", "CYP2C9"),
        ("midazolam", "CYP3A4"),
    }
    assert "digoxin" in unresolved and all(r["fm"] == "" for r in records)

    csv_path = write_substrates_csv(records, tmp_path / "fda_substrates.csv")
    loaded = parse_fda_substrates_csv(csv_path)  # the existing loader's own parser
    assert {(r["drug_name"], r["role"]) for r in loaded} == {
        ("warfarin", "major"),
        ("midazolam", "major"),
    }
    assert all(r["fm"] is None for r in loaded)


def _client(handler: httpx.MockTransport) -> httpx.Client:
    return httpx.Client(transport=handler, follow_redirects=True)


def test_fetch_uses_cache_and_respects_robots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fda_tables.time, "sleep", lambda _s: None)
    seen: list[str] = []

    def ok(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nCrawl-delay: 30\nAllow: /")
        return httpx.Response(200, text="<html>page</html>")

    cache = tmp_path / "page.html"
    assert fetch_fda_html(cache, client=_client(httpx.MockTransport(ok))) == "<html>page</html>"
    assert seen == ["/robots.txt", fda_tables.FDA_PAGE_URL.split(".gov")[1]]
    seen.clear()
    assert fetch_fda_html(cache, client=_client(httpx.MockTransport(ok))) == "<html>page</html>"
    assert seen == []  # served from cache, no request

    def disallowed(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="User-agent: *\nDisallow: /drugs/")

    with pytest.raises(FDAFetchError, match="robots"):
        fetch_fda_html(tmp_path / "x.html", client=_client(httpx.MockTransport(disallowed)))

    def broken(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(503)

    with pytest.raises(FDAFetchError, match="503"):
        fetch_fda_html(tmp_path / "y.html", client=_client(httpx.MockTransport(broken)))
