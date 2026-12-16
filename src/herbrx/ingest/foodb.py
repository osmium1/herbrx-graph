"""Parser for the manually downloaded FooDB Food.csv catalog."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from herbrx.common.manifests import sha256_file, write_manifest

FOODB_DEFAULT_PATH = Path("data/raw/foodb/Food.csv")
FOODB_MANIFEST_PATH = Path("data/manifests/foodb.json")
FOODB_URL = "https://foodb.ca/downloads"
FOODB_LICENSE_NOTE = "FooDB (academic / non-commercial; verify redistribution terms)."


def parse_foodb_foods(
    csv_path: Path = FOODB_DEFAULT_PATH,
    in_scope_names: set[str] | None = None,
    manifest_path: Path | None = FOODB_MANIFEST_PATH,
) -> list[dict[str, Any]]:
    """Parse FooDB Food.csv and filter to in-scope foods/botanicals by scientific or common name.

    Raises FileNotFoundError if the manual download is missing.
    """
    if not csv_path.exists():
        raise FileNotFoundError(
            f"FooDB file not found at {csv_path}. "
            "See docs/MANUAL_STEPS.md for download instructions."
        )

    df = pd.read_csv(csv_path, dtype=str).fillna("")
    normalized_targets = {n.strip().lower() for n in in_scope_names} if in_scope_names else None

    records: list[dict[str, Any]] = []
    for _, row in df.iterrows():
        public_id = str(row.get("public_id", "")).strip()
        foodb_id = str(row.get("id", "")).strip()
        name = str(row.get("name", "")).strip()
        sci_name = str(row.get("name_scientific", "")).strip()
        itis_id = str(row.get("itis_id", "")).strip()
        ncbi_tax_id = str(row.get("ncbi_taxonomy_id", "")).strip()

        if normalized_targets is not None:
            candidates = {name.lower(), sci_name.lower()} - {""}
            if not (candidates & normalized_targets):
                continue

        records.append(
            {
                "foodb_id": foodb_id or None,
                "foodb_public_id": public_id or None,
                "name": name,
                "name_scientific": sci_name,
                "itis_id": itis_id or None,
                "ncbi_taxonomy_id": ncbi_tax_id or None,
            }
        )

    if manifest_path is not None:
        write_manifest(
            manifest_path,
            source="foodb",
            url=FOODB_URL,
            sha256=sha256_file(csv_path),
            license_note=FOODB_LICENSE_NOTE,
            extra={"matched_records": len(records), "total_rows": len(df)},
        )

    return records
