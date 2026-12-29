"""Shared batching, provenance, and CSV helpers for Neo4j graph loaders."""

from __future__ import annotations

import csv
import hashlib
import logging
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeVar

from neo4j import Driver

logger = logging.getLogger(__name__)

BATCH_SIZE = 1000
T = TypeVar("T")


def skip_missing_source(path: Path, source: str, *, optional: bool = True) -> bool:
    """Log a clear line and return True when a source file is absent (loader should skip)."""
    if path.exists():
        return False
    kind = "optional" if optional else "required"
    logger.warning(
        "%s source '%s' not found at %s; skipping (see docs/MANUAL_STEPS.md)", kind, source, path
    )
    return True


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def batched(items: Sequence[T], size: int = BATCH_SIZE) -> Iterator[list[T]]:
    """Yield slices of size up to `size`."""
    for idx in range(0, len(items), size):
        yield list(items[idx : idx + size])


def make_evidence_id(source: str, citation: str | None, key: str) -> str:
    """Create a deterministic evidence_id for idempotent (:Evidence) MERGE."""
    raw = f"{source}|{citation or ''}|{key}"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return f"ev:{source.lower().replace(' ', '_')}:{digest}"


def read_curated_csv(path: Path) -> list[dict[str, str]]:
    """Read a CSV file while ignoring blank lines and `#` comment lines."""
    if not path.exists():
        return []
    lines = [
        line
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    if len(lines) <= 1:
        return []
    return list(csv.DictReader(lines))


def merge_evidences(driver: Driver, evidences: list[dict[str, Any]]) -> int:
    """Idempotently MERGE (:Evidence) nodes in batches of 1000."""
    if not evidences:
        return 0
    deduped: dict[str, dict[str, Any]] = {}
    for ev in evidences:
        deduped[str(ev["evidence_id"])] = ev

    query = """
    UNWIND $rows AS row
    MERGE (e:Evidence {evidence_id: row.evidence_id})
    SET e.source = row.source,
        e.evidence_level = row.evidence_level,
        e.citation = row.citation,
        e.retrieved_at = row.retrieved_at
    """
    rows_list = list(deduped.values())
    with driver.session() as session:
        for batch in batched(rows_list):
            session.run(query, rows=batch)
    return len(rows_list)
