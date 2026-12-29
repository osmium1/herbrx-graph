"""PMC exclusion and cap, entity lists, and the leak check used by `herbrx ingest corpus`."""

from __future__ import annotations

from pathlib import Path

import httpx
import pandas as pd

from herbrx.ingest import pmc_oa
from herbrx.ingest.corpus import leaked_pmids, load_entity_lists
from herbrx.ingest.documents import RawDocument
from herbrx.ingest.exclusions import load_excluded_pmids
from herbrx.ingest.pmc_oa import PMCOAIngestor


def _jats(pmcid: int, pmid: int) -> str:
    return (
        "<article xmlns:xlink='http://www.w3.org/1999/xlink'><front><article-meta>"
        f"<article-id pub-id-type='pmc'>PMC{pmcid}</article-id>"
        f"<article-id pub-id-type='pmid'>{pmid}</article-id>"
        "<title-group><article-title>Paper</article-title></title-group>"
        "<abstract><p>Abstract text.</p></abstract>"
        "<permissions><license xlink:href='https://creativecommons.org/licenses/by/4.0/'>"
        "CC BY 4.0</license></permissions></article-meta></front>"
        "<body><sec><title>Results</title><p>Body text.</p></sec></body></article>"
    )


def _client(calls: list[dict[str, str]]) -> httpx.Client:
    pmcids = [101, 102, 103, 104]

    def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        calls.append(params)
        if request.url.path.endswith("esearch.fcgi"):
            return httpx.Response(
                200,
                json={
                    "esearchresult": {"idlist": [str(i) for i in pmcids[: int(params["retmax"])]]}
                },
            )
        body = "".join(_jats(i, i * 10) for i in pmcids)  # PMID = 10 x PMCID
        return httpx.Response(200, text=f"<pmc-articleset>{body}</pmc-articleset>")

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_pmc_drops_excluded_pmids_and_caps_per_entity(tmp_path: Path) -> None:
    calls: list[dict[str, str]] = []
    ingestor = PMCOAIngestor(
        output_path=tmp_path / "pmc.jsonl",
        manifest_path=tmp_path / "pmc.json",
        min_interval_seconds=0,
        http_client=_client(calls),
    )
    docs = ingestor.ingest_botanicals(
        [{"entity_id": "botanical:x", "name": "Hypericum perforatum"}],
        max_per_botanical=2,
        exclude_pmids={1010, "1020"},  # PMIDs of PMC101 and PMC102 (int and str both accepted)
    )
    assert [d.pmid for d in docs] == ["1030", "1040"]
    assert calls[0]["retmax"] == "7"  # 2 wanted + 5 over-fetched to absorb exclusions
    assert not leaked_pmids(docs, {1010, 1020})
    assert leaked_pmids(docs, {1030}) == ["1030"]
    assert pmc_oa.logger.name == "herbrx.ingest.pmc_oa"


def test_exclusion_file_and_entity_lists(tmp_path: Path) -> None:
    assert load_excluded_pmids(tmp_path / "missing.txt") == set()
    f = tmp_path / "p.txt"
    f.write_text("5\n7\n\n", encoding="utf-8")
    assert load_excluded_pmids(f) == {5, 7}

    entities = tmp_path / "entities.parquet"
    pd.DataFrame(
        [
            ("botanical:hypericum_perforatum", "botanical", "Hypericum perforatum", "{}"),
            ("food:citrus_paradisi", "food", "Citrus paradisi", "{}"),
            ("drug:warfarin", "drug", "warfarin", "{}"),
            ("protein:cyp3a4", "protein", "CYP3A4", "{}"),
        ],
        columns=["entity_id", "entity_type", "canonical_name", "ids"],
    ).to_parquet(entities)
    scope = tmp_path / "scope.yaml"
    scope.write_text(
        "botanicals:\n  - {name: Hypericum perforatum, common_name: St. John's wort}\n"
        "foods:\n  - {name: Citrus paradisi, common_name: grapefruit}\n",
        encoding="utf-8",
    )
    agents, drugs = load_entity_lists(entities, scope)
    assert {a["entity_id"]: a["common_name"] for a in agents} == {
        "botanical:hypericum_perforatum": "St. John's wort",
        "food:citrus_paradisi": "grapefruit",
    }
    assert drugs == [{"entity_id": "drug:warfarin", "name": "warfarin"}]


def test_leak_check_ignores_documents_without_pmid() -> None:
    doc = RawDocument(doc_id="d", source="nccih", evidence_level_hint="x")
    assert leaked_pmids([doc], {1}) == []
