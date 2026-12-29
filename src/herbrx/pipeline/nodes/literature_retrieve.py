"""literature_retrieve node: hybrid Qdrant search filtered by resolved entity_ids."""

from __future__ import annotations

import time
from typing import Any

from herbrx.pipeline.state import PipelineState, TraceEvent
from herbrx.vector.search import HybridSearcher, SearchHit


def literature_retrieve_node(
    state: PipelineState,
    searcher: HybridSearcher | None = None,
    top_k: int = 5,
) -> dict[str, Any]:
    """Retrieve top-k hybrid literature hits per (agent, drug) pair."""
    t0 = time.perf_counter()
    agents = [e for e in state.linked if e.entity_type in {"botanical", "food", "supplement"}]
    drugs = [e for e in state.linked if e.entity_type == "drug"]

    hits_by_id: dict[str, SearchHit] = {}
    if searcher is not None and agents and drugs:
        for agent in agents:
            for drug in drugs:
                query = f"{agent.canonical_name} {drug.canonical_name} interaction"
                try:
                    hits = searcher.search(
                        query,
                        entity_ids=[agent.entity_id, drug.entity_id],
                        top_k=top_k,
                    )
                except Exception:
                    hits = []
                for hit in hits:
                    hits_by_id[hit.chunk_id] = hit

    all_hits = list(hits_by_id.values())
    dt = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "literature_hits": all_hits,
        "trace": [
            TraceEvent(
                node="literature_retrieve",
                duration_ms=dt,
                detail=f"hits={len(all_hits)}",
            )
        ],
    }
