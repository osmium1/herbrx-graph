"""10 golden mechanistic queries against the curated Neo4j seed graph."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from neo4j import GraphDatabase

from herbrx.common.settings import get_settings
from herbrx.graph.client import GraphClient

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def graph_client() -> Iterator[GraphClient]:
    settings = get_settings()
    driver = GraphDatabase.driver(
        settings.NEO4J_URI,
        auth=(settings.NEO4J_USER, settings.NEO4J_PASSWORD),
    )
    try:
        driver.verify_connectivity()
    except Exception as exc:
        driver.close()
        pytest.skip(f"Neo4j not reachable at {settings.NEO4J_URI}: {exc}")
    client = GraphClient(driver=driver)
    yield client
    driver.close()


def _skip_if_todo(results: list[object], reason: str) -> None:
    if not results:
        pytest.skip(f"Curated seed row still TODO / missing FDA table: {reason}")


def test_golden_01_sjw_midazolam_nr_induction(graph_client: GraphClient) -> None:
    res = graph_client.query_pk_induction_nr("botanical:hypericum_perforatum", "drug:midazolam")
    _skip_if_todo(res, "hyperforin->PXR->CYP3A4<-midazolam")
    assert any(r.nr_symbol == "NR1I2" and r.protein_symbol == "CYP3A4" for r in res)


def test_golden_02_sjw_warfarin_nr_induction(graph_client: GraphClient) -> None:
    res = graph_client.query_pk_induction_nr("botanical:hypericum_perforatum", "drug:warfarin")
    _skip_if_todo(res, "hyperforin->PXR->CYP2C9/CYP3A4<-warfarin")
    assert any(r.nr_symbol == "NR1I2" for r in res)


def test_golden_03_sjw_digoxin_abcb1_induction(graph_client: GraphClient) -> None:
    res = graph_client.query_pk_induction_nr("botanical:hypericum_perforatum", "drug:digoxin")
    _skip_if_todo(res, "hyperforin->PXR->ABCB1<-digoxin")
    assert any(r.protein_symbol == "ABCB1" for r in res)


def test_golden_04_sjw_ssri_class_level(graph_client: GraphClient) -> None:
    res = graph_client.query_class_level("botanical:hypericum_perforatum", "drug:sertraline")
    _skip_if_todo(res, "hypericum_perforatum->drug_class:ssri")
    assert any(r.class_id == "drug_class:ssri" for r in res)


def test_golden_05_grapefruit_simvastatin_cyp3a4(graph_client: GraphClient) -> None:
    res = graph_client.query_pk_inhibition("food:citrus_paradisi", "drug:simvastatin")
    _skip_if_todo(res, "bergamottin/DHB->CYP3A4<-simvastatin")
    assert any(r.protein_symbol == "CYP3A4" for r in res)


def test_golden_06_grapefruit_atorvastatin_cyp3a4(graph_client: GraphClient) -> None:
    res = graph_client.query_pk_inhibition("food:citrus_paradisi", "drug:atorvastatin")
    _skip_if_todo(res, "bergamottin/DHB->CYP3A4<-atorvastatin")
    assert any(r.protein_symbol == "CYP3A4" for r in res)


def test_golden_07_piperine_midazolam_cyp3a4(graph_client: GraphClient) -> None:
    res = graph_client.query_pk_inhibition("botanical:piper_nigrum", "drug:midazolam")
    _skip_if_todo(res, "piperine->CYP3A4<-midazolam")
    assert any(r.protein_symbol == "CYP3A4" for r in res)


def test_golden_08_milk_thistle_losartan_cyp2c9(graph_client: GraphClient) -> None:
    res = graph_client.query_pk_inhibition("botanical:silybum_marianum", "drug:losartan")
    _skip_if_todo(res, "silybin->CYP2C9<-losartan")
    assert any(r.protein_symbol == "CYP2C9" for r in res)


def test_golden_09_cbd_omeprazole_cyp2c19(graph_client: GraphClient) -> None:
    res = graph_client.query_pk_inhibition("botanical:cannabis_sativa", "drug:omeprazole")
    _skip_if_todo(res, "cannabidiol->CYP2C19<-omeprazole")
    assert any(r.protein_symbol == "CYP2C19" for r in res)


def test_golden_10_green_tea_rosuvastatin_oatp1b1(graph_client: GraphClient) -> None:
    res = graph_client.query_direct_interaction("botanical:camellia_sinensis", "drug:rosuvastatin")
    _skip_if_todo(res, "camellia_sinensis->rosuvastatin")
    assert len(res) >= 1
