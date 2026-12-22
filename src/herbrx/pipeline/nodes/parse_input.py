"""parse_input node: LLM extracts typed mentions with no IDs."""

from __future__ import annotations

import json
import time
from typing import Any

from herbrx.llm.client import LLMClient, load_prompt
from herbrx.pipeline.state import ParsedMention, PipelineState, TraceEvent


def parse_input_node(state: PipelineState, llm: LLMClient) -> dict[str, Any]:
    """Extract candidate drug/botanical/food/supplement mentions from raw_input."""
    t0 = time.perf_counter()
    _, system_prompt = load_prompt("parse_input")
    resp = llm.complete(system_prompt=system_prompt, user_prompt=state.raw_input, json_mode=True)
    data = json.loads(resp.content)
    raw_mentions = data.get("mentions", []) if isinstance(data, dict) else []
    mentions = [ParsedMention.model_validate(m) for m in raw_mentions]
    dt = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "mentions": mentions,
        "trace": [
            TraceEvent(node="parse_input", duration_ms=dt, detail=f"mentions={len(mentions)}")
        ],
    }
