"""ChEMBL ingestor (mocked HTTP) and loader parsing rules."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

import httpx

from herbrx.graph.loaders.chembl import parse_chembl_activities
from herbrx.ingest import chembl
from herbrx.ingest.chembl import (
    CSV_FIELDS,
    ChemblClient,
    Compound,
    document_pmids,
    find_molecules,
    find_target_ids,
    ingest_chembl,
)


def _mock(calls: list[httpx.URL]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url)
        path, q = request.url.path, dict(request.url.params)
        if path.endswith("/target.json"):
            kind = (
                "PROTEIN FAMILY"
                if q["target_components__accession"] == "P11712"
                else "SINGLE PROTEIN"
            )
            tid = "CHEMBL340" if q["target_components__accession"] == "P08684" else "CHEMBL3397"
            return httpx.Response(
                200,
                json={
                    "targets": [
                        {"target_chembl_id": tid, "target_type": kind, "organism": "Homo sapiens"}
                    ]
                },
            )
        if path.endswith("/molecule.json"):
            if "molecule_structures__standard_inchi_key" in q:  # exact: nothing for the stereo key
                return httpx.Response(200, json={"molecules": []})
            return httpx.Response(200, json={"molecules": [{"molecule_chembl_id": "CHEMBL9"}]})
        if path.endswith("/activity.json"):
            offset = int(q["offset"])
            acts = [
                {
                    "activity_id": 1,
                    "target_chembl_id": "CHEMBL340",
                    "standard_type": "IC50",
                    "standard_relation": "=",
                    "standard_value": "2000",
                    "standard_units": "nM",
                    "document_chembl_id": "CHEMBLD1",
                },
                {
                    "activity_id": 2,
                    "target_chembl_id": "CHEMBL340",
                    "standard_type": "Ki",
                    "standard_relation": "=",
                    "standard_value": None,
                    "standard_units": "nM",
                    "document_chembl_id": "CHEMBLD1",
                },
            ]
            nxt = "more" if offset == 0 else None
            return httpx.Response(
                200,
                json={"activities": acts if offset == 0 else acts[:1], "page_meta": {"next": nxt}},
            )
        if path.endswith("/document.json"):
            return httpx.Response(
                200, json={"documents": [{"document_chembl_id": "CHEMBLD1", "pubmed_id": 123}]}
            )
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


def _client(tmp_path: Path, calls: list[httpx.URL]) -> ChemblClient:
    return ChemblClient(cache_dir=tmp_path / "cache", min_interval=0, client=_mock(calls))


def test_targets_molecules_pagination_and_pmids(tmp_path: Path) -> None:
    calls: list[httpx.URL] = []
    c = _client(tmp_path, calls)
    # PROTEIN FAMILY results are not accepted as a target
    assert find_target_ids(c, {"P08684", "P11712", "P08183"}) == {
        "CHEMBL340": "P08684",
        "CHEMBL3397": "P08183",
    }
    assert find_molecules(c, "KGSZHKRKHXOAMG-HQKKAZOISA-N") == [("CHEMBL9", "connectivity")]
    assert document_pmids(c, {"CHEMBLD1"}) == {"CHEMBLD1": "123"}


def test_ingest_writes_csv_manifest_and_uses_cache(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(chembl.time, "sleep", lambda _s: None)
    calls: list[httpx.URL] = []
    c = _client(tmp_path, calls)
    csv_path, manifest = tmp_path / "act.csv", tmp_path / "chembl.json"
    comp = {Compound("KGSZHKRKHXOAMG-HQKKAZOISA-N", "hyperforin")}
    rows = ingest_chembl(comp, {"P08684"}, client=c, csv_path=csv_path, manifest_path=manifest)
    # activity without a value is dropped; page 2 contributes its own row (same id, kept as is)
    assert [r["activity_id"] for r in rows] == ["1", "1"]
    assert all(r["pmid"] == "123" and r["match"] == "connectivity" for r in rows)
    assert set(list(csv.DictReader(csv_path.open()))[0]) == set(CSV_FIELDS)
    assert '"row_count": 2' in manifest.read_text(encoding="utf-8")
    n_calls = len(calls)
    ingest_chembl(comp, {"P08684"}, client=c, csv_path=csv_path, manifest_path=manifest)
    assert len(calls) == n_calls  # second run served entirely from the disk cache


def _write_rows(path: Path, rows: list[dict[str, Any]]) -> None:
    base = dict.fromkeys(CSV_FIELDS, "")
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for i, r in enumerate(rows):
            writer.writerow(
                {**base, "inchikey": "KEY", "compound_name": "c", "activity_id": str(i), **r}
            )


def test_loader_parsing_rules(tmp_path: Path) -> None:
    path = tmp_path / "a.csv"
    _write_rows(
        path,
        [
            # enzyme: IC50 in nM -> µM, best (lowest) of two assays kept
            {
                "uniprot_id": "P08684",
                "standard_type": "IC50",
                "standard_relation": "=",
                "standard_value": "5000",
                "standard_units": "nM",
                "pmid": "1",
            },
            {
                "uniprot_id": "P08684",
                "standard_type": "IC50",
                "standard_relation": "=",
                "standard_value": "2000",
                "standard_units": "nM",
                "pmid": "2",
            },
            # dropped: inequality, bad unit, wrong type for target class
            {
                "uniprot_id": "P08684",
                "standard_type": "IC50",
                "standard_relation": ">",
                "standard_value": "1",
                "standard_units": "nM",
            },
            {
                "uniprot_id": "P08684",
                "standard_type": "Ki",
                "standard_relation": "=",
                "standard_value": "1",
                "standard_units": "%",
            },
            {
                "uniprot_id": "P08684",
                "standard_type": "EC50",
                "standard_relation": "=",
                "standard_value": "1",
                "standard_units": "nM",
            },
            {
                "uniprot_id": "O75469",
                "standard_type": "IC50",
                "standard_relation": "=",
                "standard_value": "1",
                "standard_units": "nM",
            },
            # nuclear receptor: AC50 -> ACTIVATES
            {
                "uniprot_id": "O75469",
                "standard_type": "AC50",
                "standard_relation": "=",
                "standard_value": "3",
                "standard_units": "uM",
                "document_chembl_id": "CHEMBLD7",
            },
        ],
    )
    inhibits, activates = parse_chembl_activities(path)
    assert len(inhibits) == 1 and inhibits[0]["value_um"] == 2.0
    assert inhibits[0]["assay_count"] == 2 and inhibits[0]["mechanism"] == "IC50_INHIBITION"
    assert inhibits[0]["citation"] == "PMID:2"
    assert len(activates) == 1 and activates[0]["mechanism"] == "AC50_ACTIVATION"
    assert activates[0]["citation"] == "ChEMBL:CHEMBLD7"  # no PMID known -> ChEMBL document id


def test_missing_file_is_skipped(tmp_path: Path) -> None:
    assert parse_chembl_activities(tmp_path / "none.csv") == ([], [])
