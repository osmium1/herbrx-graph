"""Generate candidate (herb/food/supplement, drug) pairs for gold labeling."""

from __future__ import annotations

import csv
import random
from pathlib import Path
from typing import Annotated, Any

import typer
import yaml

from eval.gold.schema import GoldCategory

app = typer.Typer(help="Generate candidate pairs for gold labeling from configs/scope.yaml.")


def _load_yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def generate_candidates(
    scope_path: Path = Path("configs/scope.yaml"),
    eval_cfg_path: Path = Path("configs/eval.yaml"),
    synonyms_path: Path = Path("configs/synonyms_seed.yaml"),
    output_path: Path = Path("eval/gold/candidates.csv"),
    seed: int = 42,
) -> list[dict[str, str]]:
    """Sample stratified candidate pairs from configs/scope.yaml with empty labels."""
    scope = _load_yaml(scope_path)
    eval_cfg = _load_yaml(eval_cfg_path)
    syn_cfg = _load_yaml(synonyms_path)
    quotas: dict[str, int] = eval_cfg.get(
        "category_quotas",
        {
            GoldCategory.HIGH_RISK.value: 40,
            GoldCategory.MULTI_HOP_NOVEL.value: 30,
            GoldCategory.NO_DOC_INTERACTION.value: 40,
            GoldCategory.NOISY_INPUT.value: 40,
            GoldCategory.PD_CLASS.value: 30,
        },
    )

    rng = random.Random(seed)

    herbs_foods: list[tuple[str, str]] = []
    for section, etype in (
        ("botanicals", "botanical"),
        ("foods", "food"),
        ("supplements", "supplement"),
    ):
        for item in scope.get(section, []):
            herbs_foods.append((str(item["name"]), etype))

    drugs_all: list[tuple[str, bool]] = [
        (str(item["name"]), bool(item.get("is_nti", False))) for item in scope.get("drugs", [])
    ]
    nti_drugs = [name for name, is_nti in drugs_all if is_nti]
    non_nti_drugs = [name for name, is_nti in drugs_all if not is_nti]
    drug_classes = [str(item["name"]) for item in scope.get("drug_classes", [])]
    synonyms_map: dict[str, list[str]] = syn_cfg.get("synonyms", {})

    rows: list[dict[str, str]] = []
    seen_pairs: set[tuple[str, str, str]] = set()
    counter = 1

    def add_row(
        category: str,
        a_mention: str,
        a_type: str,
        b_mention: str,
        b_type: str,
        is_nti: bool,
    ) -> bool:
        nonlocal counter
        key = (category, a_mention.lower(), b_mention.lower())
        if key in seen_pairs:
            return False
        seen_pairs.add(key)
        rows.append(
            {
                "case_id": f"cand-{counter:04d}",
                "category": category,
                "agent_a_mention": a_mention,
                "agent_a_type": a_type,
                "agent_b_mention": b_mention,
                "agent_b_type": b_type,
                "is_nti": "true" if is_nti else "false",
                "label_status": "unlabeled",
                "interaction_exists": "",
                "severity_tier": "",
                "notes": "",
            }
        )
        counter += 1
        return True

    def sample_category(category: str, target: int, drug_pool: list[str], b_type: str) -> None:
        attempts = 0
        added = 0
        nti_set = set(nti_drugs)
        while added < target and attempts < target * 20 and herbs_foods and drug_pool:
            attempts += 1
            a_name, a_type = rng.choice(herbs_foods)
            b_name = rng.choice(drug_pool)
            a_mention = a_name
            b_mention = b_name
            if category == GoldCategory.NOISY_INPUT.value:
                syns = synonyms_map.get(a_name, [])
                if syns:
                    a_mention = f"{rng.choice(syns)} 300mg capsule"
                else:
                    a_mention = f"{a_name} extract"
            if add_row(category, a_mention, a_type, b_mention, b_type, b_name in nti_set):
                added += 1

    sample_category(
        GoldCategory.HIGH_RISK.value,
        int(quotas.get(GoldCategory.HIGH_RISK.value, 40)),
        nti_drugs or [d for d, _ in drugs_all],
        "drug",
    )
    sample_category(
        GoldCategory.MULTI_HOP_NOVEL.value,
        int(quotas.get(GoldCategory.MULTI_HOP_NOVEL.value, 30)),
        [d for d, _ in drugs_all],
        "drug",
    )
    sample_category(
        GoldCategory.NO_DOC_INTERACTION.value,
        int(quotas.get(GoldCategory.NO_DOC_INTERACTION.value, 40)),
        non_nti_drugs or [d for d, _ in drugs_all],
        "drug",
    )
    sample_category(
        GoldCategory.NOISY_INPUT.value,
        int(quotas.get(GoldCategory.NOISY_INPUT.value, 40)),
        [d for d, _ in drugs_all],
        "drug",
    )
    sample_category(
        GoldCategory.PD_CLASS.value,
        int(quotas.get(GoldCategory.PD_CLASS.value, 30)),
        drug_classes or [d for d, _ in drugs_all],
        "drug_class" if drug_classes else "drug",
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "case_id",
        "category",
        "agent_a_mention",
        "agent_a_type",
        "agent_b_mention",
        "agent_b_type",
        "is_nti",
        "label_status",
        "interaction_exists",
        "severity_tier",
        "notes",
    ]
    with output_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    return rows


@app.command()
def main(
    scope_path: Annotated[Path, typer.Option(help="Path to scope.yaml")] = Path(
        "configs/scope.yaml"
    ),
    eval_cfg_path: Annotated[Path, typer.Option(help="Path to eval.yaml")] = Path(
        "configs/eval.yaml"
    ),
    synonyms_path: Annotated[Path, typer.Option(help="Path to synonyms_seed.yaml")] = Path(
        "configs/synonyms_seed.yaml"
    ),
    output_path: Annotated[Path, typer.Option(help="Output candidates CSV path")] = Path(
        "eval/gold/candidates.csv"
    ),
    seed: Annotated[int, typer.Option(help="Random seed for candidate sampling")] = 42,
) -> None:
    """Generate candidate pairs for gold evaluation labeling."""
    rows = generate_candidates(
        scope_path=scope_path,
        eval_cfg_path=eval_cfg_path,
        synonyms_path=synonyms_path,
        output_path=output_path,
        seed=seed,
    )
    typer.echo(f"Generated {len(rows)} candidate pairs at {output_path}")


if __name__ == "__main__":
    app()
