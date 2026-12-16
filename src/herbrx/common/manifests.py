"""Manifest utilities for tracking downloaded and parsed data sources."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def sha256_file(path: Path) -> str:
    """Compute hex SHA-256 digest of a file."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_bytes(payload: bytes) -> str:
    """Compute hex SHA-256 digest of in-memory bytes."""
    return hashlib.sha256(payload).hexdigest()


def write_manifest(
    manifest_path: Path,
    *,
    source: str,
    url: str,
    sha256: str,
    license_note: str,
    extra: dict[str, Any] | None = None,
) -> Path:
    """Write a JSON manifest entry to data/manifests/."""
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    record: dict[str, Any] = {
        "source": source,
        "url": url,
        "sha256": sha256,
        "date": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "license_note": license_note,
    }
    if extra:
        record.update(extra)
    manifest_path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest_path
