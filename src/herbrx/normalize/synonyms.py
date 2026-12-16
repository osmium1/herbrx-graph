"""Entity catalog builder and text normalizer for HerbRx."""

from __future__ import annotations

import csv
import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

from herbrx.ingest.foodb import FOODB_DEFAULT_PATH, parse_foodb_foods
from herbrx.ingest.ncbi_taxonomy import NCBITaxonomyClient
from herbrx.ingest.rxnorm import RxNormClient

_DOSAGE_QUANTITY_RE = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:mg|mcg|ug|g|kg|ml|l|iu|units?|%)\b",
    flags=re.IGNORECASE,
)
_DOSAGE_TOKENS = frozenset(
    {
        "mg",
        "mcg",
        "ug",
        "iu",
        "capsule",
        "capsules",
        "cap",
        "caps",
        "tablet",
        "tablets",
        "tab",
        "tabs",
        "extract",
        "root",
        "powder",
        "softgel",
        "softgels",
        "standardized",
        "std",
    }
)
_PUNCT_RE = re.compile(r"[^\w\s]", flags=re.UNICODE)
_WHITESPACE_RE = re.compile(r"\s+")


def normalize_text(text: str) -> str:
    """Normalize a mention or synonym: NFKC, lowercase, strip punctuation & dosage tokens."""
    norm = unicodedata.normalize("NFKC", text).lower()
    norm = _DOSAGE_QUANTITY_RE.sub(" ", norm)
    norm = _PUNCT_RE.sub(" ", norm)
    tokens = [
        tok for tok in _WHITESPACE_RE.split(norm.strip()) if tok and tok not in _DOSAGE_TOKENS
    ]
    return " ".join(tokens)


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")
    return slug


@dataclass
class BuildResult:
    """Summary of an entity catalog build."""

    entities_path: Path
    synonyms_path: Path
    unresolved_path: Path
    coverage_report_path: Path
    entity_counts: dict[str, int]
    synonym_count: int
    unresolved_count: int
    foodb_loaded: bool


def _load_yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def build_entity_catalog(
    scope_path: Path = Path("configs/scope.yaml"),
    synonyms_seed_path: Path = Path("configs/synonyms_seed.yaml"),
    output_dir: Path = Path("data/processed"),
    coverage_report_path: Path = Path("docs/reports/entities_coverage.md"),
    foodb_path: Path = FOODB_DEFAULT_PATH,
    resolve_external: bool = True,
    rxnorm_client: RxNormClient | None = None,
    ncbi_client: NCBITaxonomyClient | None = None,
) -> BuildResult:
    """Build entities.parquet, synonyms.parquet, unresolved.csv, and coverage report."""
    scope = _load_yaml(scope_path)
    seed = _load_yaml(synonyms_seed_path)

    output_dir.mkdir(parents=True, exist_ok=True)
    coverage_report_path.parent.mkdir(parents=True, exist_ok=True)

    own_rxnorm = resolve_external and rxnorm_client is None
    own_ncbi = resolve_external and ncbi_client is None
    rx_client = rxnorm_client or (RxNormClient() if resolve_external else None)
    tax_client = ncbi_client or (NCBITaxonomyClient() if resolve_external else None)

    entities: list[dict[str, Any]] = []
    unresolved_rows: list[dict[str, str]] = []
    canonical_to_id: dict[str, str] = {}

    # Optional FooDB enrichment if manual download is present
    foodb_by_name: dict[str, dict[str, Any]] = {}
    foodb_loaded = False
    if foodb_path.exists():
        in_scope_names = {
            str(item.get("name", ""))
            for section in ("botanicals", "foods")
            for item in scope.get(section, [])
        }
        in_scope_names |= {
            str(item.get("common_name", ""))
            for section in ("botanicals", "foods")
            for item in scope.get(section, [])
            if item.get("common_name")
        }
        for rec in parse_foodb_foods(csv_path=foodb_path, in_scope_names=in_scope_names):
            if rec.get("name_scientific"):
                foodb_by_name[rec["name_scientific"].lower()] = rec
            if rec.get("name"):
                foodb_by_name[rec["name"].lower()] = rec
        foodb_loaded = True

    synonym_rows: list[dict[str, Any]] = []

    def add_synonym(text: str, entity_id: str, source: str, is_ambiguous: bool = False) -> None:
        norm = normalize_text(text)
        if norm:
            synonym_rows.append(
                {
                    "synonym_norm": norm,
                    "entity_id": entity_id,
                    "source": source,
                    "is_ambiguous": is_ambiguous,
                }
            )

    try:
        # Botanicals & Foods
        for section, entity_type in (("botanicals", "botanical"), ("foods", "food")):
            for item in scope.get(section, []):
                name = str(item["name"]).strip()
                common_name = str(item.get("common_name", "")).strip()
                query_name = str(item.get("query_name", name)).strip()
                entity_id = f"{entity_type}:{_slugify(name)}"
                canonical_to_id[name.lower()] = entity_id

                ids: dict[str, Any] = {"ncbi_tax_id": None}
                if tax_client is not None:
                    tax_info = tax_client.resolve_taxid(query_name)
                    if tax_info and tax_info.get("tax_id"):
                        ids["ncbi_tax_id"] = tax_info["tax_id"]
                        ids["ncbi_scientific_name"] = tax_info.get("scientific_name")
                    else:
                        unresolved_rows.append(
                            {
                                "entity_id": entity_id,
                                "entity_type": entity_type,
                                "canonical_name": name,
                                "missing_id_type": "ncbi_tax_id",
                                "reason": f"No NCBI Taxonomy match for '{query_name}'",
                            }
                        )

                foodb_rec = (
                    foodb_by_name.get(name.lower())
                    or foodb_by_name.get(query_name.lower())
                    or foodb_by_name.get(common_name.lower())
                )
                if foodb_rec:
                    ids["foodb_id"] = foodb_rec.get("foodb_id")
                    ids["foodb_public_id"] = foodb_rec.get("foodb_public_id")

                entities.append(
                    {
                        "entity_id": entity_id,
                        "entity_type": entity_type,
                        "canonical_name": name,
                        "ids": json.dumps(ids, sort_keys=True),
                    }
                )
                add_synonym(name, entity_id, "scope_canonical")
                if common_name:
                    add_synonym(common_name, entity_id, "scope_common")
                if query_name and query_name.lower() != name.lower():
                    add_synonym(query_name, entity_id, "scope_query_name")

        # Supplements (non-botanical)
        for item in scope.get("supplements", []):
            name = str(item["name"]).strip()
            common_name = str(item.get("common_name", "")).strip()
            entity_id = f"supplement:{_slugify(name)}"
            canonical_to_id[name.lower()] = entity_id
            entities.append(
                {
                    "entity_id": entity_id,
                    "entity_type": "supplement",
                    "canonical_name": name,
                    "ids": json.dumps({}, sort_keys=True),
                }
            )
            add_synonym(name, entity_id, "scope_canonical")
            if common_name:
                add_synonym(common_name, entity_id, "scope_common")

        # Drugs
        for item in scope.get("drugs", []):
            name = str(item["name"]).strip()
            is_nti = bool(item.get("is_nti", False))
            entity_id = f"drug:{_slugify(name)}"
            canonical_to_id[name.lower()] = entity_id

            ids = {"rxcui": None, "atc_codes": [], "is_nti": is_nti}
            if rx_client is not None:
                rxcui, atc_classes = rx_client.resolve_drug(name)
                if rxcui:
                    ids["rxcui"] = rxcui
                    ids["atc_codes"] = [c["class_id"] for c in atc_classes]
                else:
                    unresolved_rows.append(
                        {
                            "entity_id": entity_id,
                            "entity_type": "drug",
                            "canonical_name": name,
                            "missing_id_type": "rxcui",
                            "reason": f"No RxNorm RxCUI match for '{name}'",
                        }
                    )

            entities.append(
                {
                    "entity_id": entity_id,
                    "entity_type": "drug",
                    "canonical_name": name,
                    "ids": json.dumps(ids, sort_keys=True),
                }
            )
            add_synonym(name, entity_id, "scope_canonical")

        # Proteins
        for item in scope.get("proteins", []):
            symbol = str(item["symbol"]).strip()
            hgnc = str(item.get("hgnc_symbol", symbol)).strip()
            uniprot_id = item.get("uniprot_id")
            full_name = str(item.get("name", "")).strip()
            entity_id = f"protein:{_slugify(symbol)}"
            canonical_to_id[symbol.lower()] = entity_id

            ids = {"uniprot_id": uniprot_id, "hgnc_symbol": hgnc}
            entities.append(
                {
                    "entity_id": entity_id,
                    "entity_type": "protein",
                    "canonical_name": symbol,
                    "ids": json.dumps(ids, sort_keys=True),
                }
            )
            add_synonym(symbol, entity_id, "scope_canonical")
            if hgnc:
                add_synonym(hgnc, entity_id, "scope_hgnc")
            if uniprot_id:
                add_synonym(str(uniprot_id), entity_id, "scope_uniprot")
            if full_name:
                add_synonym(full_name, entity_id, "scope_name")

        # Drug classes
        for item in scope.get("drug_classes", []):
            name = str(item["name"]).strip()
            atc_prefixes = [str(p) for p in item.get("atc_prefixes", [])]
            entity_id = f"drug_class:{_slugify(name)}"
            canonical_to_id[name.lower()] = entity_id
            entities.append(
                {
                    "entity_id": entity_id,
                    "entity_type": "drug_class",
                    "canonical_name": name,
                    "ids": json.dumps({"atc_prefixes": atc_prefixes}, sort_keys=True),
                }
            )
            add_synonym(name, entity_id, "scope_canonical")

        # Seed synonyms
        for canonical_name, syn_list in (seed.get("synonyms") or {}).items():
            target_id = canonical_to_id.get(str(canonical_name).strip().lower())
            if not target_id:
                continue
            for syn in syn_list or []:
                add_synonym(str(syn), target_id, "synonyms_seed", is_ambiguous=False)

        # Ambiguous seed synonyms
        for amb_term, spec in (seed.get("ambiguous") or {}).items():
            for target_name in spec.get("targets", []):
                target_id = canonical_to_id.get(str(target_name).strip().lower())
                if target_id:
                    add_synonym(str(amb_term), target_id, "synonyms_seed_ambiguous", True)

        if own_rxnorm and rx_client is not None:
            rx_client.save_cache()
        if own_ncbi and tax_client is not None:
            tax_client.save_cache()
    finally:
        if own_rxnorm and rx_client is not None:
            rx_client.close()
        if own_ncbi and tax_client is not None:
            tax_client.close()

    entities_df = pd.DataFrame(entities)

    syn_df = pd.DataFrame(
        synonym_rows,
        columns=["synonym_norm", "entity_id", "source", "is_ambiguous"],
    )
    if not syn_df.empty:
        # Deduplicate (synonym_norm, entity_id), preserving is_ambiguous=True if any row was marked
        syn_df = (
            syn_df.sort_values(by=["is_ambiguous", "source"], ascending=[False, True])
            .drop_duplicates(subset=["synonym_norm", "entity_id"], keep="first")
            .reset_index(drop=True)
        )
        # Any synonym_norm pointing to >1 distinct entity_id must be marked ambiguous
        counts = syn_df.groupby("synonym_norm")["entity_id"].transform("nunique")
        syn_df["is_ambiguous"] = syn_df["is_ambiguous"] | (counts > 1)

    entities_path = output_dir / "entities.parquet"
    synonyms_path = output_dir / "synonyms.parquet"
    unresolved_path = output_dir / "unresolved.csv"

    entities_df.to_parquet(entities_path, index=False)
    syn_df.to_parquet(synonyms_path, index=False)

    with unresolved_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["entity_id", "entity_type", "canonical_name", "missing_id_type", "reason"],
        )
        writer.writeheader()
        writer.writerows(unresolved_rows)

    entity_counts = {str(k): int(v) for k, v in entities_df["entity_type"].value_counts().items()}
    _write_coverage_report(
        report_path=coverage_report_path,
        entities_df=entities_df,
        syn_df=syn_df,
        unresolved_rows=unresolved_rows,
        foodb_loaded=foodb_loaded,
    )

    return BuildResult(
        entities_path=entities_path,
        synonyms_path=synonyms_path,
        unresolved_path=unresolved_path,
        coverage_report_path=coverage_report_path,
        entity_counts=entity_counts,
        synonym_count=len(syn_df),
        unresolved_count=len(unresolved_rows),
        foodb_loaded=foodb_loaded,
    )


def _write_coverage_report(
    *,
    report_path: Path,
    entities_df: pd.DataFrame,
    syn_df: pd.DataFrame,
    unresolved_rows: list[dict[str, str]],
    foodb_loaded: bool,
) -> None:
    parsed_ids = [json.loads(raw) for raw in entities_df["ids"]]
    entities_with_ids = entities_df.assign(_ids=parsed_ids)

    foodb_status = (
        "loaded" if foodb_loaded else "pending manual download (see docs/MANUAL_STEPS.md)"
    )
    lines: list[str] = [
        "# Entity Catalog Coverage Report",
        "",
        f"- **Total entities**: {len(entities_df)}",
        f"- **Total normalized synonyms**: {len(syn_df)}",
        f"- **FooDB enrichment**: {foodb_status}",
        "",
        "## Counts by Entity Type",
        "",
        "| Entity Type | Count |",
        "| --- | ---: |",
    ]
    for etype, count in entities_df["entity_type"].value_counts().items():
        lines.append(f"| {etype} | {count} |")

    lines.extend(
        [
            "",
            "## Identifier Coverage",
            "",
            "| Entity Type | ID Field | Resolved | Total | % |",
            "| --- | --- | ---: | ---: | ---: |",
        ]
    )

    def add_id_metric(etype: str, field: str) -> None:
        subset = entities_with_ids[entities_with_ids["entity_type"] == etype]
        total = len(subset)
        if total == 0:
            return
        resolved = sum(1 for d in subset["_ids"] if d.get(field))
        pct = (resolved / total) * 100.0
        lines.append(f"| {etype} | `{field}` | {resolved} | {total} | {pct:.1f}% |")

    add_id_metric("drug", "rxcui")
    add_id_metric("drug", "atc_codes")
    add_id_metric("botanical", "ncbi_tax_id")
    add_id_metric("food", "ncbi_tax_id")
    add_id_metric("food", "foodb_id")
    add_id_metric("protein", "uniprot_id")
    add_id_metric("protein", "hgnc_symbol")

    lines.extend(["", "## Unresolved Entities", ""])
    if not unresolved_rows:
        lines.append("None — all attempted external IDs resolved.")
    else:
        lines.append("| Entity ID | Type | Canonical Name | Missing ID | Reason |")
        lines.append("| --- | --- | --- | --- | --- |")
        for row in unresolved_rows:
            lines.append(
                f"| `{row['entity_id']}` | {row['entity_type']} | {row['canonical_name']} "
                f"| `{row['missing_id_type']}` | {row['reason']} |"
            )

    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
