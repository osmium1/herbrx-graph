"""Extract documented herb/food/supplement-drug interactions from NCCIH pages and drug labels.

Pipeline (no severity is decided here; the grading engine does that later):

1. ``build_windows``: split fetched NCCIH / DailyMed sections into passages and keep the ones that
   mention an in-scope agent (found by the deterministic synonym tagger).
2. ``extract``: an LLM (temperature 0, disk-cached) proposes triples as *surface text* plus a
   verbatim quote. It never supplies IDs.
3. ``check_triple``: deterministic gates (guardrail regexes, quote is a substring of the passage and
   contains both names, entity linker resolves both names to unambiguous in-scope entities) and a
   second LLM critic that must confirm the quote supports the triple.
4. ``write_extracted_csv``: accepted triples become ``INTERACTS_WITH`` rows with evidence level
   LABEL and a deterministic ``evidence_id``.
"""

from __future__ import annotations

import csv
import json
import os
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from herbrx.graph.loaders.common import make_evidence_id
from herbrx.ingest.documents import RawDocument
from herbrx.llm.client import LLMClient, load_prompt
from herbrx.normalize.linker import LinkResult
from herbrx.normalize.synonyms import normalize_text
from herbrx.vector.chunking import MentionTagger

EXTRACTED_CSV = Path("data/curated/clinical_interactions_extracted.csv")
AGENT_PREFIXES = ("botanical:", "food:", "supplement:")
TARGET_PREFIXES = ("drug:", "drug_class:")
DIRECTIONS = {
    "increases_effect",
    "decreases_effect",
    "increases_exposure",
    "decreases_exposure",
    "additive_effect",
    "unspecified",
}
CSV_FIELDS = [
    "source_entity_id",
    "target_entity_id",
    "relationship_type",
    "severity_hint",
    "evidence_level",
    "mechanism_summary",
    "citation",
    "notes",
    "source",
    "source_url",
    "evidence_id",
    "direction",
    "supporting_quote",
]
_DOSE_RE = re.compile(r"\b\d+(?:\.\d+)?\s*(?:mg|mcg|µg|g|ml|iu|units?|tablets?|capsules?)\b", re.I)
_SAFE_RE = re.compile(r"\bsafe(?:ly)?\b", re.I)
_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")
_PROVIDER_KEYS = (
    ("gpt", "OPENAI_API_KEY"),
    ("o1", "OPENAI_API_KEY"),
    ("claude", "ANTHROPIC_API_KEY"),
    ("gemini", "GEMINI_API_KEY"),
)


class Linker(Protocol):
    """The slice of EntityLinker used here."""

    def link(self, mention: str, type_hint: str | None = None) -> LinkResult: ...


@dataclass(frozen=True)
class Window:
    """One passage sent to the LLM."""

    doc_id: str
    source: str
    url: str
    section: str
    title: str
    text: str


@dataclass(frozen=True)
class RawTriple:
    """A triple as proposed by the LLM (surface text only)."""

    agent: str
    target: str
    effect: str
    direction: str
    quote: str


@dataclass(frozen=True)
class Accepted:
    """A triple that passed every gate."""

    source_entity_id: str
    target_entity_id: str
    triple: RawTriple
    window: Window


def missing_api_key(model: str) -> str | None:
    """Name of the API-key environment variable still needed for ``model`` (None if set)."""
    from dotenv import load_dotenv

    load_dotenv()
    lowered = model.lower()
    for marker, var in _PROVIDER_KEYS:
        if marker in lowered:
            return None if os.environ.get(var) else var
    return None  # unknown provider: let LiteLLM decide


def _split_text(text: str, max_chars: int) -> list[str]:
    parts: list[str] = []
    buf = ""
    for sentence in _SENTENCE_RE.split(text):
        if buf and len(buf) + len(sentence) + 1 > max_chars:
            parts.append(buf)
            buf = sentence
        else:
            buf = f"{buf} {sentence}".strip()
    if buf:
        parts.append(buf)
    return parts


def build_windows(
    docs: list[RawDocument], tagger: MentionTagger, max_chars: int = 2500
) -> list[Window]:
    """Passages that mention an in-scope agent; for NCCIH also passages that name a drug/class."""
    windows: list[Window] = []
    for doc in docs:
        page_is_agent = any(h.startswith(AGENT_PREFIXES) for h in doc.entity_ids_hint)
        for section in doc.sections:
            for part in _split_text(section.text, max_chars):
                ids = tagger.extract_entity_ids(part)
                has_agent = any(i.startswith(AGENT_PREFIXES) for i in ids)
                has_target = any(i.startswith(TARGET_PREFIXES) for i in ids)
                if has_agent or (doc.source == "nccih" and page_is_agent and has_target):
                    windows.append(
                        Window(
                            doc.doc_id,
                            doc.source,
                            doc.url or "",
                            section.section,
                            doc.title,
                            part,
                        )
                    )
    return windows


def _parse_json(content: str) -> dict[str, Any]:
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def extract(llm: LLMClient, window: Window) -> list[RawTriple]:
    """Ask the LLM for candidate triples in one passage."""
    _, system = load_prompt("extract_interactions")
    user = (
        f"Drug label for: {window.title}\n"
        if window.source == "dailymed"
        else f"Page: {window.title}\n"
    ) + f"Section: {window.section}\n\nPassage:\n{window.text}"
    data = _parse_json(llm.complete(system_prompt=system, user_prompt=user).content)
    out: list[RawTriple] = []
    for item in data.get("triples") or []:
        if not isinstance(item, dict):
            continue
        fields = {k: str(item.get(k) or "").strip() for k in ("agent", "target", "effect", "quote")}
        if not all(fields.values()):
            continue
        direction = str(item.get("direction") or "unspecified").strip()
        out.append(
            RawTriple(
                fields["agent"],
                fields["target"],
                fields["effect"],
                direction if direction in DIRECTIONS else "unspecified",
                fields["quote"],
            )
        )
    return out


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("’", "'").replace("“", '"').replace("”", '"')).lower()


def _contains(haystack: str, needle: str) -> bool:
    return _norm(needle) in _norm(haystack)


def _link(linker: Linker, mention: str, prefixes: tuple[str, ...]) -> str | None:
    result = linker.link(mention)
    if result.status != "LINKED" or len(result.candidates) != 1:
        return None
    entity_id = result.candidates[0].entity_id
    return entity_id if entity_id.startswith(prefixes) else None


def check_triple(
    triple: RawTriple, window: Window, linker: Linker, llm: LLMClient
) -> tuple[Accepted | None, str]:
    """Run every gate; returns (accepted, reason). ``reason`` is 'ok' when accepted."""
    if _SAFE_RE.search(triple.effect) or _DOSE_RE.search(triple.effect):
        return None, "effect violates guardrails (dose or 'safe')"
    if len(triple.quote.split()) > 60:
        return None, "quote too long"
    if not _contains(window.text, triple.quote):
        return None, "quote not found in passage"
    own_drug = window.source == "dailymed" and normalize_text(triple.target) == normalize_text(
        window.title
    )
    if not _contains(triple.quote, triple.agent):
        return None, "agent not in quote"
    if not own_drug and not _contains(triple.quote, triple.target):
        return None, "target not in quote"
    agent_id = _link(linker, triple.agent, AGENT_PREFIXES)
    if agent_id is None:
        return None, "agent not linked to a unique in-scope agent"
    target_id = _link(linker, triple.target, TARGET_PREFIXES)
    if target_id is None:
        return None, "target not linked to a unique in-scope drug/class"
    _, system = load_prompt("verify_triple")
    user = json.dumps(
        {
            "quote": triple.quote,
            "agent": triple.agent,
            "target": triple.target,
            "effect": triple.effect,
        }
    )
    verdict = _parse_json(llm.complete(system_prompt=system, user_prompt=user).content)
    if verdict.get("supports") is not True:
        return None, "critic: quote does not support the triple"
    return Accepted(agent_id, target_id, triple, window), "ok"


def run_pipeline(
    windows: list[Window], llm: LLMClient, linker: Linker
) -> tuple[list[Accepted], Counter[str]]:
    """Extract and check every window; one accepted triple per (agent, target) pair."""
    accepted: dict[tuple[str, str], Accepted] = {}
    reasons: Counter[str] = Counter()
    for window in windows:
        for triple in extract(llm, window):
            result, reason = check_triple(triple, window, linker, llm)
            reasons[reason] += 1
            if result is not None:
                accepted.setdefault((result.source_entity_id, result.target_entity_id), result)
    return list(accepted.values()), reasons


def to_row(item: Accepted) -> dict[str, str]:
    pair = f"{item.source_entity_id}->INTERACTS_WITH->{item.target_entity_id}"
    return {
        "source_entity_id": item.source_entity_id,
        "target_entity_id": item.target_entity_id,
        "relationship_type": "INTERACTS_WITH",
        "severity_hint": "",  # severity is graded deterministically, never extracted
        "evidence_level": "LABEL",
        "mechanism_summary": item.triple.effect,
        "citation": item.window.url,
        "notes": f"Extracted from {item.window.source} section '{item.window.section}'.",
        "source": item.window.source,
        "source_url": item.window.url,
        "evidence_id": make_evidence_id("label_extracted", item.window.url, pair),
        "direction": item.triple.direction,
        "supporting_quote": item.triple.quote,
    }


def write_extracted_csv(accepted: list[Accepted], path: Path = EXTRACTED_CSV) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = sorted(
        (to_row(a) for a in accepted),
        key=lambda r: (r["source_entity_id"], r["target_entity_id"]),
    )
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)
