"""Offline unit tests for RxNorm, NCBI Taxonomy, and FooDB ingest modules."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from herbrx.ingest.foodb import parse_foodb_foods
from herbrx.ingest.ncbi_taxonomy import NCBITaxonomyClient
from herbrx.ingest.rxnorm import RxNormClient


def test_rxnorm_client_resolve_and_cache(tmp_path: Path) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path.endswith("/rxcui.json"):
            return httpx.Response(200, json={"idGroup": {"rxnormId": ["11289"]}})
        if request.url.path.endswith("/rxclass/class/byRxcui.json"):
            return httpx.Response(
                200,
                json={
                    "rxclassDrugInfoList": {
                        "rxclassDrugInfo": [
                            {
                                "rxclassMinConceptItem": {
                                    "classId": "B01AA03",
                                    "className": "warfarin",
                                }
                            }
                        ]
                    }
                },
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    cache_path = tmp_path / "rxnorm_cache.json"
    manifest_path = tmp_path / "rxnorm_manifest.json"

    with httpx.Client(transport=transport) as http:
        client = RxNormClient(
            cache_path=cache_path,
            manifest_path=manifest_path,
            http_client=http,
        )
        rxcui, atc = client.resolve_drug("warfarin")
        assert rxcui == "11289"
        assert atc == [{"class_id": "B01AA03", "class_name": "warfarin"}]

        # Second call should hit in-memory cache without additional HTTP requests
        count_before = len(calls)
        rxcui2, _ = client.resolve_drug("warfarin")
        assert rxcui2 == "11289"
        assert len(calls) == count_before

        client.save_cache()

    assert cache_path.exists()
    assert manifest_path.exists()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["source"] == "rxnorm_rxclass"
    assert manifest["sha256"]


def test_ncbi_taxonomy_client_resolve_and_cache(tmp_path: Path) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path.endswith("/esearch.fcgi"):
            return httpx.Response(200, json={"esearchresult": {"idlist": ["136217"]}})
        if request.url.path.endswith("/esummary.fcgi"):
            return httpx.Response(
                200,
                json={
                    "result": {
                        "136217": {
                            "scientificname": "Curcuma longa",
                            "rank": "species",
                        }
                    }
                },
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    cache_path = tmp_path / "ncbi_cache.json"
    manifest_path = tmp_path / "ncbi_manifest.json"

    with httpx.Client(transport=transport) as http:
        client = NCBITaxonomyClient(
            cache_path=cache_path,
            manifest_path=manifest_path,
            min_interval_seconds=0.0,
            http_client=http,
        )
        res = client.resolve_taxid("Curcuma longa")
        assert res == {
            "tax_id": "136217",
            "scientific_name": "Curcuma longa",
            "rank": "species",
        }

        count_before = len(calls)
        res2 = client.resolve_taxid("Curcuma longa")
        assert res2 == res
        assert len(calls) == count_before

        client.save_cache()

    assert cache_path.exists()
    assert manifest_path.exists()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["source"] == "ncbi_taxonomy"


def test_parse_foodb_fixture(tmp_path: Path) -> None:
    fixture = Path("tests/fixtures/foodb_sample.csv")
    manifest_path = tmp_path / "foodb.json"
    records = parse_foodb_foods(
        csv_path=fixture,
        in_scope_names={"Citrus paradisi", "Curcuma longa"},
        manifest_path=manifest_path,
    )
    assert len(records) == 2
    assert {r["foodb_public_id"] for r in records} == {"FOOD00001", "FOOD00002"}
    assert manifest_path.exists()


def test_parse_foodb_missing_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="MANUAL_STEPS.md"):
        parse_foodb_foods(csv_path=tmp_path / "missing.csv", manifest_path=None)
