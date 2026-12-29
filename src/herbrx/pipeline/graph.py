"""Assemble the 7-step LangGraph StateGraph for HerbRx."""

from __future__ import annotations

from typing import Any

from langgraph.graph import END, START, StateGraph

from herbrx.graph.client import GraphClient
from herbrx.llm.client import LLMClient
from herbrx.normalize.linker import EntityLinker
from herbrx.pipeline.nodes.explain import explain_node
from herbrx.pipeline.nodes.grade import grade_node
from herbrx.pipeline.nodes.graph_retrieve import graph_retrieve_node
from herbrx.pipeline.nodes.link_entities import link_entities_node
from herbrx.pipeline.nodes.literature_retrieve import literature_retrieve_node
from herbrx.pipeline.nodes.parse_input import parse_input_node
from herbrx.pipeline.nodes.verify import verify_node
from herbrx.pipeline.state import PipelineState
from herbrx.vector.search import HybridSearcher


def _route_after_link(state: PipelineState) -> str:
    return "explain" if state.early_exit else "graph_retrieve"


def build_pipeline(
    *,
    llm: LLMClient,
    linker: EntityLinker,
    graph_client: GraphClient | None = None,
    searcher: HybridSearcher | None = None,
    max_verify_retries: int = 2,
) -> Any:
    """Compile and return the 7-step HerbRx LangGraph workflow."""
    builder = StateGraph(PipelineState)

    builder.add_node("parse_input", lambda s: parse_input_node(s, llm))
    builder.add_node("link_entities", lambda s: link_entities_node(s, linker))
    builder.add_node("graph_retrieve", lambda s: graph_retrieve_node(s, graph_client))
    builder.add_node("literature_retrieve", lambda s: literature_retrieve_node(s, searcher))
    builder.add_node("grade", grade_node)
    builder.add_node("explain", lambda s: explain_node(s, llm))
    builder.add_node("verify", lambda s: verify_node(s, llm, max_retries=max_verify_retries))

    builder.add_edge(START, "parse_input")
    builder.add_edge("parse_input", "link_entities")
    builder.add_conditional_edges(
        "link_entities",
        _route_after_link,
        {"explain": "explain", "graph_retrieve": "graph_retrieve"},
    )
    builder.add_edge("graph_retrieve", "literature_retrieve")
    builder.add_edge("literature_retrieve", "grade")
    builder.add_edge("grade", "explain")
    builder.add_edge("explain", "verify")
    builder.add_edge("verify", END)

    return builder.compile()
