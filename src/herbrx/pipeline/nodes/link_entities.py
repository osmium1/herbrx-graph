"""link_entities node: deterministic/fuzzy EntityLinker with ambiguity surfacing."""

from __future__ import annotations

import time
from typing import Any

from herbrx.normalize.linker import EntityLinker
from herbrx.pipeline.state import AmbiguousMention, LinkedEntity, PipelineState, TraceEvent


def link_entities_node(state: PipelineState, linker: EntityLinker) -> dict[str, Any]:
    """Resolve parsed mentions; surface ambiguous ones as clarifying questions."""
    t0 = time.perf_counter()
    linked: list[LinkedEntity] = []
    unlinked: list[str] = []
    ambiguous: list[AmbiguousMention] = []
    seen_ids: set[str] = set()

    for m in state.mentions:
        res = linker.link(m.mention, type_hint=m.type)
        if res.status == "UNLINKED":
            # Retry without type_hint in case LLM misclassified botanical vs food/supplement
            res = linker.link(m.mention, type_hint=None)

        if res.status == "LINKED" and res.candidates:
            top = res.candidates[0]
            if top.entity_id not in seen_ids:
                seen_ids.add(top.entity_id)
                linked.append(
                    LinkedEntity(
                        mention=m.mention,
                        entity_id=top.entity_id,
                        canonical_name=top.canonical_name,
                        entity_type=top.entity_type,
                        score=top.score,
                        method=top.method,
                    )
                )
        elif res.status == "AMBIGUOUS":
            cands = [
                LinkedEntity(
                    mention=m.mention,
                    entity_id=c.entity_id,
                    canonical_name=c.canonical_name,
                    entity_type=c.entity_type,
                    score=c.score,
                    method=c.method,
                )
                for c in res.candidates
            ]
            names = ", ".join(c.canonical_name for c in cands)
            ambiguous.append(
                AmbiguousMention(
                    mention=m.mention,
                    candidates=cands,
                    clarifying_question=(
                        f"'{m.mention}' is ambiguous and could refer to: {names}. "
                        "Which specific one are you taking?"
                    ),
                )
            )
        else:
            unlinked.append(m.mention)

    agents = [e for e in linked if e.entity_type in {"botanical", "food", "supplement"}]
    drugs = [e for e in linked if e.entity_type == "drug"]
    early_exit = not (agents and drugs)

    dt = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "linked": linked,
        "unlinked": unlinked,
        "ambiguous": ambiguous,
        "early_exit": early_exit,
        "trace": [
            TraceEvent(
                node="link_entities",
                duration_ms=dt,
                detail=f"linked={len(linked)} ambiguous={len(ambiguous)} unlinked={len(unlinked)}",
            )
        ],
    }
