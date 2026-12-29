"""Generate NOISY_INPUT variants that inherit the label of a labeled parent (deterministic).

Variant kinds, chosen round-robin over parents ordered by hash of case_id:
- ``synonym``: the agent is replaced by an unambiguous seed synonym (Hindi, brand, common name).
- ``agent_typo`` / ``drug_typo``: one adjacent-letter swap in the longest word of the mention.
Promoted (``pubmed_only``) parents are skipped because their labels are low confidence.
Ambiguous aliases (e.g. "brahmi", "ginseng", "orange") are never used: no single label fits.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Annotated, Any

import typer
import yaml

from eval.gold.finalise import read_gold, write_gold
from eval.gold.schema import AgentType, GoldAgent, GoldCase, GoldCategory

app = typer.Typer(help="Generate NOISY_INPUT variants for gold.jsonl.")

KINDS: tuple[str, ...] = ("synonym", "agent_typo", "drug_typo")
DEFAULT_TARGET = 25


def _h(text: str) -> int:
    return int(hashlib.sha256(text.encode("utf-8")).hexdigest()[:12], 16)


def typo(mention: str, salt: str) -> str | None:
    """Swap two adjacent differing letters inside the longest word; None if impossible."""
    words = mention.split(" ")
    idx = max(range(len(words)), key=lambda i: len(words[i]))
    word = words[idx]
    if len(word) < 5:
        return None
    positions = [i for i in range(1, len(word) - 2) if word[i].isalpha() and word[i] != word[i + 1]]
    if not positions:
        return None
    i = positions[_h(salt + mention) % len(positions)]
    swapped = word[:i] + word[i + 1] + word[i] + word[i + 2 :]
    words[idx] = swapped
    return " ".join(words)


def load_synonym_pool(path: Path) -> dict[str, list[str]]:
    """Map lowercase key (latin name or synonym) -> usable synonyms for that entity."""
    cfg: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    syn: dict[str, list[str]] = {k: [str(s) for s in (v or [])] for k, v in cfg["synonyms"].items()}
    ambiguous = {str(k).lower() for k in (cfg.get("ambiguous") or {})}
    owners: dict[str, int] = {}
    for key, values in syn.items():
        for s in {key, *values}:
            owners[s.lower()] = owners.get(s.lower(), 0) + 1
    pool: dict[str, list[str]] = {}
    for key, values in syn.items():
        usable = [s for s in values if s.lower() not in ambiguous and owners[s.lower()] == 1]
        for name in {key, *values}:
            pool.setdefault(name.lower(), usable)
    return pool


def _variant_mentions(
    parent: GoldCase, kind: str, pool: dict[str, list[str]]
) -> tuple[str, str] | None:
    agent, drug = parent.agents[0].mention, parent.agents[1].mention
    if kind == "synonym":
        options = [s for s in pool.get(agent.lower(), []) if s.lower() != agent.lower()]
        if not options:
            return None
        return options[_h(parent.case_id) % len(options)], drug
    if kind == "agent_typo":
        t = typo(agent, parent.case_id)
        return (t, drug) if t else None
    t = typo(drug, parent.case_id)
    return (agent, t) if t else None


def make_variants(
    cases: list[GoldCase], pool: dict[str, list[str]], target: int = DEFAULT_TARGET
) -> list[GoldCase]:
    """Build up to ``target`` variants, at most one per eligible parent."""
    parents = sorted(
        (
            c
            for c in cases
            if c.inherits_from is None and c.label_basis != "pubmed_only" and len(c.agents) == 2
        ),
        key=lambda c: _h(c.case_id),
    )
    variants: list[GoldCase] = []
    for parent in parents:
        if len(variants) >= target:
            break
        start = len(variants) % len(KINDS)
        for offset in range(len(KINDS)):
            kind = KINDS[(start + offset) % len(KINDS)]
            mentions = _variant_mentions(parent, kind, pool)
            if mentions is None:
                continue
            agent_m, drug_m = mentions
            variants.append(
                parent.model_copy(
                    deep=True,
                    update={
                        "case_id": f"{parent.case_id}-n1",
                        "category": GoldCategory.NOISY_INPUT,
                        "input_text": f"i take {drug_m.lower()} and some {agent_m.lower()}",
                        "agents": [
                            GoldAgent(mention=agent_m, type=parent.agents[0].type),
                            GoldAgent(mention=drug_m, type=AgentType.DRUG),
                        ],
                        "notes": f"Noisy {kind} variant of {parent.case_id}; label inherited.",
                        "inherits_from": parent.case_id,
                        "split": None,
                    },
                )
            )
            break
    return variants


@app.command()
def generate(
    gold_path: Annotated[Path, typer.Option()] = Path("eval/gold/gold.jsonl"),
    synonyms_path: Annotated[Path, typer.Option()] = Path("configs/synonyms_seed.yaml"),
    target: Annotated[int, typer.Option()] = DEFAULT_TARGET,
) -> None:
    """Replace any existing variants in gold.jsonl with freshly generated ones."""
    base = [c for c in read_gold(gold_path) if c.inherits_from is None]
    variants = make_variants(base, load_synonym_pool(synonyms_path), target)
    write_gold([*base, *variants], gold_path)
    typer.echo(f"base: {len(base)} | noisy variants: {len(variants)} (target {target})")


if __name__ == "__main__":
    app()
