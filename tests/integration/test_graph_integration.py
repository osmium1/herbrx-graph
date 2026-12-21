"""Integration tests against live Neo4j Docker service."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from neo4j import GraphDatabase

from herbrx.common.settings import get_settings
from herbrx.graph.client import GraphClient
from herbrx.graph.loaders.clinical import load_clinical_interactions
from herbrx.graph.loaders.common import make_evidence_id, merge_evidences, utc_now_iso
from herbrx.graph.loaders.entities import load_entities

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def neo4j_client() -> Iterator[GraphClient]:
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
    client.init_schema()
    yield client
    driver.close()


def test_constraints_exist(neo4j_client: GraphClient) -> None:
    with neo4j_client.driver.session() as session:
        rows = session.run("SHOW CONSTRAINTS").data()
    names = {r.get("name") for r in rows}
    assert "drug_id_unique" in names
    assert "phytochemical_inchikey_unique" in names
    assert "evidence_id_unique" in names


def test_idempotent_entity_load_and_provenance(neo4j_client: GraphClient) -> None:
    load_entities(neo4j_client.driver)
    stats1 = neo4j_client.compute_stats(report_path=None)

    load_entities(neo4j_client.driver)
    stats2 = neo4j_client.compute_stats(report_path=None)

    assert stats1.node_counts == stats2.node_counts
    assert stats1.edge_counts == stats2.edge_counts
    assert stats2.edges_missing_evidence_id == 0


def test_five_queries_and_holdout_on_fixture_graph(neo4j_client: GraphClient) -> None:
    load_entities(neo4j_client.driver)
    now = utc_now_iso()
    ev_id = make_evidence_id("test_fixture", "TEST:1", "fixture")
    merge_evidences(
        neo4j_client.driver,
        [
            {
                "evidence_id": ev_id,
                "source": "test_fixture",
                "evidence_level": "IN_VITRO",
                "citation": "TEST:1",
                "retrieved_at": now,
            }
        ],
    )

    with neo4j_client.driver.session() as session:
        session.run(
            """
            MATCH (b:Botanical {botanical_id: 'botanical:hypericum_perforatum'})
            MATCH (d:Drug {drug_id: 'drug:midazolam'})
            MATCH (nr:Protein {uniprot_id: 'O75469'})
            MATCH (cyp:Protein {uniprot_id: 'P08684'})
            MATCH (ssri:DrugClass {class_id: 'drug_class:ssri'})
            MATCH (ser:Drug {drug_id: 'drug:sertraline'})
            MERGE (p:Phytochemical {inchikey: 'TESTIK-HYPERFORIN'})
            SET p.name = 'test_hyperforin'
            MERGE (eff:ClinicalEffect {effect_id: 'effect:serotonin_toxicity'})
            SET eff.name = 'serotonin toxicity'
            MERGE (b)-[r1:CONTAINS]->(p)
            SET r1.source='test_fixture', r1.evidence_id=$ev,
                r1.evidence_level='IN_VITRO', r1.retrieved_at=$now
            MERGE (p)-[r2:INHIBITS {mechanism:'TEST'}]->(cyp)
            SET r2.value_um=1.0, r2.assay_count=1, r2.source='test_fixture',
                r2.evidence_id=$ev, r2.evidence_level='IN_VITRO', r2.retrieved_at=$now
            MERGE (d)-[r3:SUBSTRATE_OF]->(cyp)
            SET r3.role='major', r3.source='test_fixture', r3.evidence_id=$ev,
                r3.evidence_level='CURATED_AUTHORITATIVE', r3.retrieved_at=$now
            MERGE (p)-[r4:ACTIVATES]->(nr)
            SET r4.mechanism='PXR_AGONIST', r4.source='test_fixture',
                r4.evidence_id=$ev, r4.evidence_level='IN_VITRO', r4.retrieved_at=$now
            MERGE (nr)-[r5:UPREGULATES]->(cyp)
            SET r5.source='test_fixture', r5.evidence_id=$ev,
                r5.evidence_level='CURATED_SEED', r5.retrieved_at=$now
            MERGE (b)-[r6:ASSOCIATED_WITH]->(eff)
            SET r6.source='test_fixture', r6.evidence_id=$ev,
                r6.evidence_level='CASE_REPORT', r6.retrieved_at=$now
            MERGE (ser)-[r7:ASSOCIATED_WITH]->(eff)
            SET r7.source='test_fixture', r7.evidence_id=$ev,
                r7.evidence_level='CURATED_AUTHORITATIVE', r7.retrieved_at=$now
            MERGE (b)-[r8:INTERACTS_WITH]->(d)
            SET r8.severity_hint='major', r8.source='test_fixture',
                r8.evidence_id=$ev, r8.evidence_level='CLINICAL_PK', r8.retrieved_at=$now
            MERGE (b)-[r9:INTERACTS_WITH]->(ssri)
            SET r9.severity_hint='major', r9.source='test_fixture',
                r9.evidence_id=$ev, r9.evidence_level='CLINICAL_TRIAL', r9.retrieved_at=$now
            """,
            ev=ev_id,
            now=now,
        )

    sjw = "botanical:hypericum_perforatum"
    assert len(neo4j_client.query_pk_inhibition(sjw, "drug:midazolam")) >= 1
    assert len(neo4j_client.query_pk_induction_nr(sjw, "drug:midazolam")) >= 1
    assert len(neo4j_client.query_pd_overlap(sjw, "drug:sertraline")) >= 1
    assert len(neo4j_client.query_direct_interaction(sjw, "drug:midazolam")) >= 1
    assert len(neo4j_client.query_class_level(sjw, "drug:sertraline")) >= 1

    # Holdout removes exactly the listed INTERACTS_WITH edge
    load_clinical_interactions(
        neo4j_client.driver,
        holdout_keys={(sjw, "drug:midazolam")},
    )
    assert neo4j_client.query_direct_interaction(sjw, "drug:midazolam") == []

    # Clean up test fixture nodes/edges
    with neo4j_client.driver.session() as session:
        session.run("MATCH (p:Phytochemical {inchikey: 'TESTIK-HYPERFORIN'}) DETACH DELETE p")
        session.run(
            "MATCH (eff:ClinicalEffect {effect_id: 'effect:serotonin_toxicity'}) DETACH DELETE eff"
        )
        session.run("MATCH ()-[r {source: 'test_fixture'}]->() DELETE r")
