"""Typed Neo4j client, schema initializer, graph builder, and stats reporter."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from neo4j import Driver, GraphDatabase
from pydantic import BaseModel, Field

from herbrx.common.settings import get_settings
from herbrx.graph.loaders.bioactivity import load_bioactivity
from herbrx.graph.loaders.chembl import load_chembl
from herbrx.graph.loaders.clinical import (
    HOLDOUT_DEFAULT,
    load_clinical_interactions,
    load_holdout_keys,
)
from herbrx.graph.loaders.composition import load_composition
from herbrx.graph.loaders.entities import load_entities
from herbrx.graph.loaders.nuclear_receptors import load_nuclear_receptors
from herbrx.graph.loaders.substrates import load_substrates

SCHEMA_PATH_DEFAULT = Path(__file__).parent / "schema.cypher"
QUERIES_DIR_DEFAULT = Path(__file__).parent / "queries"
STATS_REPORT_DEFAULT = Path("docs/reports/graph_stats.md")


class PKInhibitionPath(BaseModel):
    """Typed result for pk_inhibition_path.cypher."""

    source_entity_id: str
    source_name: str
    phytochemical_inchikey: str
    phytochemical_name: str | None = None
    protein_uniprot_id: str
    protein_symbol: str
    drug_id: str
    drug_name: str
    mechanism: str | None = None
    value_um: float | None = None
    assay_count: int | None = None
    substrate_role: str | None = None
    fm: float | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    evidence_levels: list[str] = Field(default_factory=list)


class PKInductionNRPath(BaseModel):
    """Typed result for pk_induction_via_nr.cypher."""

    source_entity_id: str
    source_name: str
    phytochemical_inchikey: str
    phytochemical_name: str | None = None
    nr_uniprot_id: str
    nr_symbol: str
    protein_uniprot_id: str
    protein_symbol: str
    drug_id: str
    drug_name: str
    mechanism: str | None = None
    ec50_um: float | None = None
    substrate_role: str | None = None
    fm: float | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    evidence_levels: list[str] = Field(default_factory=list)


class PDOverlapPath(BaseModel):
    """Typed result for pd_overlap.cypher."""

    source_entity_id: str
    source_name: str
    effect_id: str
    effect_name: str
    drug_id: str
    drug_name: str
    evidence_ids: list[str] = Field(default_factory=list)
    evidence_levels: list[str] = Field(default_factory=list)


class DirectInteractionPath(BaseModel):
    """Typed result for direct_interaction.cypher."""

    source_entity_id: str
    source_name: str
    drug_id: str
    drug_name: str
    severity_hint: str | None = None
    mechanism_summary: str | None = None
    source: str
    evidence_id: str
    evidence_level: str


class ClassLevelPath(BaseModel):
    """Typed result for class_level.cypher."""

    source_entity_id: str
    source_name: str
    class_id: str
    class_name: str
    drug_id: str
    drug_name: str
    severity_hint: str | None = None
    mechanism_summary: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    evidence_levels: list[str] = Field(default_factory=list)


class GraphStats(BaseModel):
    """Summary statistics for the Neo4j knowledge graph."""

    node_counts: dict[str, int]
    edge_counts: dict[str, int]
    evidence_level_pct: dict[str, float]
    orphan_node_count: int
    edges_missing_evidence_id: int


def _split_cypher_statements(cypher_text: str) -> list[str]:
    cleaned_lines = [
        line for line in cypher_text.splitlines() if not line.lstrip().startswith("//")
    ]
    joined = "\n".join(cleaned_lines)
    return [stmt.strip() for stmt in joined.split(";") if stmt.strip()]


class GraphClient:
    """High-level typed Neo4j client for HerbRx."""

    def __init__(self, driver: Driver, queries_dir: Path = QUERIES_DIR_DEFAULT) -> None:
        self.driver = driver
        self.queries_dir = queries_dir
        self._owns_driver = False

    @classmethod
    def from_settings(cls) -> GraphClient:
        settings = get_settings()
        driver = GraphDatabase.driver(
            settings.NEO4J_URI,
            auth=(settings.NEO4J_USER, settings.NEO4J_PASSWORD),
        )
        instance = cls(driver=driver)
        instance._owns_driver = True
        return instance

    def close(self) -> None:
        if self._owns_driver:
            self.driver.close()

    def __enter__(self) -> GraphClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def init_schema(self, schema_path: Path = SCHEMA_PATH_DEFAULT) -> int:
        """Apply constraints and indexes from schema.cypher."""
        statements = _split_cypher_statements(schema_path.read_text(encoding="utf-8"))
        with self.driver.session() as session:
            for stmt in statements:
                session.run(stmt)
        return len(statements)

    def build_graph(
        self,
        *,
        use_holdout: bool = False,
        holdout_file: Path = HOLDOUT_DEFAULT,
        allow_pubchem: bool = False,
    ) -> dict[str, Any]:
        """Run all idempotent graph loaders in sequence."""
        summary: dict[str, Any] = {}
        summary["entities"] = load_entities(self.driver)
        summary["substrates"] = load_substrates(self.driver)
        summary["bioactivity"] = load_bioactivity(self.driver)
        summary["composition"] = load_composition(self.driver, allow_pubchem=allow_pubchem)
        summary["chembl"] = load_chembl(self.driver)
        summary["nuclear_receptors"] = load_nuclear_receptors(self.driver)
        holdout_keys = load_holdout_keys(holdout_file) if use_holdout else set()
        summary["clinical"] = load_clinical_interactions(self.driver, holdout_keys=holdout_keys)
        return summary

    def _run_query(self, filename: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        cypher = (self.queries_dir / filename).read_text(encoding="utf-8")
        with self.driver.session() as session:
            return session.run(cypher, **params).data()

    def query_pk_inhibition(self, source_entity_id: str, drug_id: str) -> list[PKInhibitionPath]:
        rows = self._run_query(
            "pk_inhibition_path.cypher",
            {"source_entity_id": source_entity_id, "drug_id": drug_id},
        )
        return [PKInhibitionPath.model_validate(r) for r in rows]

    def query_pk_induction_nr(self, source_entity_id: str, drug_id: str) -> list[PKInductionNRPath]:
        rows = self._run_query(
            "pk_induction_via_nr.cypher",
            {"source_entity_id": source_entity_id, "drug_id": drug_id},
        )
        return [PKInductionNRPath.model_validate(r) for r in rows]

    def query_pd_overlap(self, source_entity_id: str, drug_id: str) -> list[PDOverlapPath]:
        rows = self._run_query(
            "pd_overlap.cypher",
            {"source_entity_id": source_entity_id, "drug_id": drug_id},
        )
        return [PDOverlapPath.model_validate(r) for r in rows]

    def query_direct_interaction(
        self, source_entity_id: str, drug_id: str
    ) -> list[DirectInteractionPath]:
        rows = self._run_query(
            "direct_interaction.cypher",
            {"source_entity_id": source_entity_id, "drug_id": drug_id},
        )
        return [DirectInteractionPath.model_validate(r) for r in rows]

    def query_class_level(self, source_entity_id: str, drug_id: str) -> list[ClassLevelPath]:
        rows = self._run_query(
            "class_level.cypher",
            {"source_entity_id": source_entity_id, "drug_id": drug_id},
        )
        return [ClassLevelPath.model_validate(r) for r in rows]

    def compute_stats(self, report_path: Path | None = STATS_REPORT_DEFAULT) -> GraphStats:
        """Compute node/edge counts, evidence_level breakdown, orphan nodes, and missing IDs."""
        with self.driver.session() as session:
            node_rows = session.run(
                "MATCH (n) UNWIND labels(n) AS label RETURN label, count(*) AS cnt ORDER BY label"
            ).data()
            edge_rows = session.run(
                "MATCH ()-[r]->() RETURN type(r) AS rel_type, count(*) AS cnt ORDER BY rel_type"
            ).data()
            ev_rows = session.run(
                "MATCH ()-[r]->() "
                "RETURN coalesce(r.evidence_level, 'MISSING') AS lvl, count(*) AS cnt"
            ).data()
            orphan_rec = session.run("MATCH (n) WHERE NOT (n)--() RETURN count(n) AS cnt").single()
            missing_ev_rec = session.run(
                "MATCH ()-[r]->() WHERE r.evidence_id IS NULL OR trim(r.evidence_id) = '' "
                "RETURN count(r) AS cnt"
            ).single()

        node_counts = {str(r["label"]): int(r["cnt"]) for r in node_rows}
        edge_counts = {str(r["rel_type"]): int(r["cnt"]) for r in edge_rows}
        total_edges = sum(edge_counts.values())
        ev_pct = {
            str(r["lvl"]): round((int(r["cnt"]) / total_edges) * 100.0, 2) if total_edges else 0.0
            for r in ev_rows
        }
        orphan_count = int(orphan_rec["cnt"]) if orphan_rec else 0
        missing_ev = int(missing_ev_rec["cnt"]) if missing_ev_rec else 0

        stats = GraphStats(
            node_counts=node_counts,
            edge_counts=edge_counts,
            evidence_level_pct=ev_pct,
            orphan_node_count=orphan_count,
            edges_missing_evidence_id=missing_ev,
        )

        if report_path is not None:
            _write_stats_report(stats, report_path)
        return stats


def _write_stats_report(stats: GraphStats, report_path: Path) -> None:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Knowledge Graph Statistics",
        "",
        f"- **Total nodes**: {sum(stats.node_counts.values())}",
        f"- **Total edges**: {sum(stats.edge_counts.values())}",
        f"- **Orphan nodes**: {stats.orphan_node_count}",
        f"- **Edges missing `evidence_id`**: {stats.edges_missing_evidence_id}",
        "",
        "## Node Counts by Label",
        "",
        "| Label | Count |",
        "| --- | ---: |",
    ]
    for lbl, cnt in stats.node_counts.items():
        lines.append(f"| `{lbl}` | {cnt} |")

    lines.extend(["", "## Edge Counts by Type", "", "| Relationship | Count |", "| --- | ---: |"])
    for rel, cnt in stats.edge_counts.items():
        lines.append(f"| `{rel}` | {cnt} |")

    lines.extend(
        [
            "",
            "## Edge `evidence_level` Distribution",
            "",
            "| `evidence_level` | % of Edges |",
            "| --- | ---: |",
        ]
    )
    for lvl, pct in stats.evidence_level_pct.items():
        lines.append(f"| `{lvl}` | {pct:.2f}% |")

    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
