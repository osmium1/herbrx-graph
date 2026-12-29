"""FDA 'Table of Substrates, Inhibitors and Inducers' ingestor (CYP and transporter substrates).

Downloads the FDA page once (robots.txt respected, cached on disk), parses the clinical CYP index
substrate table (Table 2-1) and the in vitro transporter substrate table (Table 3-1), keeps only
scope proteins and scope drugs, and writes ``data/raw/fda_tables/fda_substrates.csv`` in the format
read by :mod:`herbrx.graph.loaders.substrates` (``drug_name,protein_symbol,role,fm,citation``).

Nothing is inferred beyond what the page states: ``fm`` is always blank (the page gives no
fractions metabolised) and roles come from the page's own footnotes.
"""

from __future__ import annotations

import csv
import re
import time
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from urllib.robotparser import RobotFileParser

import httpx
import pandas as pd
import yaml

from herbrx.common.manifests import sha256_file, write_manifest
from herbrx.normalize.synonyms import normalize_text

FDA_PAGE_URL = (
    "https://www.fda.gov/drugs/drug-interactions-labeling/"
    "drug-development-and-drug-interactions-table-substrates-inhibitors-and-inducers"
)
FDA_ROBOTS_URL = "https://www.fda.gov/robots.txt"
USER_AGENT = "herbrx-research-bot/0.1"
FDA_HTML_CACHE = Path("data/raw/fda_tables/substrates_inhibitors_inducers.html")
FDA_SUBSTRATES_CSV = Path("data/raw/fda_tables/fda_substrates.csv")
FDA_MANIFEST = Path("data/manifests/fda_tables.json")
CITATION_CYP = "FDA DDI Table 2-1 (clinical index substrates)"
CITATION_TRANSPORTER = "FDA DDI Table 3-1 (in vitro transporter substrates)"
TRANSPORTER_HEADER = ["transporter", "gene", "substrate"]
CSV_FIELDS = ["drug_name", "protein_symbol", "role", "fm", "citation"]

# The page says "CYP3A" for the CYP3A4/5 family; scope only contains CYP3A4.
CYP_TO_SCOPE: dict[str, str] = {"CYP3A": "CYP3A4"}


class FDAFetchError(RuntimeError):
    """The FDA page could not be fetched (network error, robots.txt, or non-200)."""


class FDAParseError(RuntimeError):
    """The page layout is not what the parser expects; refuse to guess."""


@dataclass(frozen=True)
class SubstrateRow:
    """One (drug, protein) substrate statement from the FDA page."""

    drug_raw: str
    protein_symbol: str
    role: str
    table: str


class _TableParser(HTMLParser):
    """Collect tables as lists of rows of cell text, plus page text between tables."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[str]]] = []
        self.after_text: list[str] = []  # text following each table, up to the next table
        self._depth = 0
        self._cell: list[str] | None = None
        self._row: list[str] | None = None
        self._table: list[list[str]] | None = None
        self._between: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            if self._depth == 0:
                self._flush_between()
                self._table = []
            self._depth += 1
        elif tag == "tr" and self._table is not None:
            self._row = []
        elif tag in {"td", "th"} and self._row is not None:
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag in {"td", "th"} and self._cell is not None and self._row is not None:
            self._row.append(re.sub(r"\s+", " ", "".join(self._cell)).strip())
            self._cell = None
        elif tag == "tr" and self._row is not None and self._table is not None:
            self._table.append(self._row)
            self._row = None
        elif tag == "table":
            self._depth -= 1
            if self._depth == 0 and self._table is not None:
                self.tables.append(self._table)
                self._table = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)
        elif self._depth == 0:
            self._between.append(data)

    def _flush_between(self) -> None:
        if self.tables:
            self.after_text.append(re.sub(r"\s+", " ", " ".join(self._between)).strip())
        self._between = []

    def close(self) -> None:
        super().close()
        self._flush_between()


def split_top_level(cell: str) -> list[str]:
    """Split a cell on commas that are not inside (), [] or {}."""
    parts: list[str] = []
    depth = 0
    buf: list[str] = []
    for ch in cell:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        if ch == "," and depth == 0:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    return [p.strip() for p in parts if p.strip()]


_MARKER_RE = re.compile(r"\(\s*([a-j](?:\s*,+\s*[a-j])*)\s*,?\s*\)\s*$")


def parse_substrate_item(item: str) -> tuple[str, set[str]]:
    """Split 'tolbutamide (c)' into ('tolbutamide', {'c'}); markers are single footnote letters."""
    match = _MARKER_RE.search(item)
    if not match:
        return item.strip(), set()
    letters = {x for x in re.split(r"[\s,]+", match.group(1)) if x}
    return item[: match.start()].strip(), letters


def _strip_marker(cell: str) -> str:
    """'CYP2B6 (a)' -> 'CYP2B6'."""
    return re.sub(r"\s*\([a-z,\s]*\)\s*$", "", cell).strip()


def _find_table(
    tables: list[list[list[str]]], texts: list[str], header_contains: str
) -> tuple[list[list[str]], str]:
    for idx, table in enumerate(tables):
        if table and any(header_contains.lower() in c.lower() for c in table[0]):
            return table, texts[idx] if idx < len(texts) else ""
    raise FDAParseError(f"table with header containing {header_contains!r} not found")


def parse_substrate_tables(html: str, scope_proteins: set[str]) -> list[SubstrateRow]:
    """Parse Table 2-1 (CYP) and Table 3-1 (transporters) into rows for scope proteins."""
    parser = _TableParser()
    parser.feed(html)
    parser.close()

    rows: list[SubstrateRow] = []

    cyp_table, cyp_notes = _find_table(parser.tables, parser.after_text, "Sensitive index")
    moderate = re.search(r"\b([a-j])\s+Moderately sensitive substrates", cyp_notes)
    if not moderate:
        raise FDAParseError("footnote 'Moderately sensitive substrates' not found for Table 2-1")
    moderate_letter = moderate.group(1)
    for cells in cyp_table[1:]:
        if len(cells) < 2:
            continue
        enzyme = _strip_marker(cells[0]).upper()
        symbol = CYP_TO_SCOPE.get(enzyme, enzyme)
        if symbol not in scope_proteins or cells[1].strip() in {"", "-"}:
            continue
        for item in split_top_level(cells[1]):
            name, letters = parse_substrate_item(item)
            role = "moderate sensitive" if moderate_letter in letters else "sensitive"
            rows.append(SubstrateRow(name, symbol, role, "2-1"))

    tr_table = next(
        (t for t in parser.tables if t and [c.lower() for c in t[0]] == TRANSPORTER_HEADER),
        None,
    )
    if tr_table is None:
        raise FDAParseError("Table 3-1 with header 'Transporter | Gene | Substrate' not found")
    for cells in tr_table[1:]:
        if len(cells) < 3:
            continue
        genes = [g.strip() for g in cells[1].split(",")]
        for gene in genes:
            if gene not in scope_proteins:
                continue
            for item in split_top_level(cells[2]):
                name, letters = parse_substrate_item(item)
                if "g" in letters and gene == "SLCO1B1":  # footnote g: selective for OATP1B3
                    continue
                rows.append(SubstrateRow(name, gene, "other", "3-1"))
    return rows


_STEREO_PREFIX_RE = re.compile(r"^\(?[sr]\)?-")


class DrugResolver:
    """Exact (non-fuzzy) match of generic names to scope drugs via the synonym table."""

    def __init__(self, norm_to_name: dict[str, str]) -> None:
        self._map = norm_to_name

    @classmethod
    def from_parquet(
        cls,
        entities_path: Path = Path("data/processed/entities.parquet"),
        synonyms_path: Path = Path("data/processed/synonyms.parquet"),
    ) -> DrugResolver:
        ents = pd.read_parquet(entities_path)
        drugs = ents[ents["entity_type"] == "drug"]
        names = dict(zip(drugs["entity_id"], drugs["canonical_name"], strict=True))
        mapping = {normalize_text(str(n)): str(n) for n in names.values()}
        syn = pd.read_parquet(synonyms_path)
        for row in syn[~syn["is_ambiguous"].astype(bool)].itertuples():
            if row.entity_id in names:
                mapping.setdefault(str(row.synonym_norm), str(names[row.entity_id]))
        return cls(mapping)

    def resolve(self, raw_name: str) -> str | None:
        text = raw_name.strip().lower()
        for candidate in (text, _STEREO_PREFIX_RE.sub("", text)):
            hit = self._map.get(normalize_text(candidate))
            if hit:
                return hit
        return None


def load_scope_protein_symbols(scope_path: Path = Path("configs/scope.yaml")) -> set[str]:
    scope = yaml.safe_load(scope_path.read_text(encoding="utf-8")) or {}
    return {str(p["symbol"]).upper() for p in scope.get("proteins", []) if "symbol" in p}


def build_substrate_records(
    rows: list[SubstrateRow], resolver: DrugResolver
) -> tuple[list[dict[str, str]], list[str]]:
    """Resolve to scope drugs; return (csv records, unresolved raw names)."""
    records: dict[tuple[str, str], dict[str, str]] = {}
    unresolved: set[str] = set()
    for row in rows:
        drug = resolver.resolve(row.drug_raw)
        if drug is None:
            unresolved.add(row.drug_raw)
            continue
        key = (drug.lower(), row.protein_symbol)
        records.setdefault(
            key,
            {
                "drug_name": drug.lower(),
                "protein_symbol": row.protein_symbol,
                "role": row.role,
                "fm": "",
                "citation": CITATION_CYP if row.table == "2-1" else CITATION_TRANSPORTER,
            },
        )
    return sorted(records.values(), key=lambda r: (r["drug_name"], r["protein_symbol"])), sorted(
        unresolved
    )


def write_substrates_csv(records: list[dict[str, str]], path: Path = FDA_SUBSTRATES_CSV) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        writer.writerows(records)
    return path


def fetch_fda_html(
    cache_path: Path = FDA_HTML_CACHE,
    *,
    refresh: bool = False,
    client: httpx.Client | None = None,
) -> str:
    """Return the FDA page HTML, from cache if present; one polite request otherwise."""
    if cache_path.exists() and not refresh:
        return cache_path.read_text(encoding="utf-8")
    own = client is None
    http = client or httpx.Client(
        timeout=30.0, follow_redirects=True, headers={"User-Agent": USER_AGENT}
    )
    try:
        parser = RobotFileParser()
        try:
            resp = http.get(FDA_ROBOTS_URL)
            parser.parse(resp.text.splitlines() if resp.status_code == 200 else [])
        except httpx.HTTPError as exc:
            raise FDAFetchError(f"robots.txt unreachable: {exc}") from exc
        if not parser.can_fetch(USER_AGENT, FDA_PAGE_URL):
            raise FDAFetchError("robots.txt disallows the FDA page")
        delay = float(parser.crawl_delay(USER_AGENT) or 0)
        time.sleep(min(delay, 30.0))
        try:
            page = http.get(FDA_PAGE_URL)
        except httpx.HTTPError as exc:
            raise FDAFetchError(f"page request failed: {exc}") from exc
        if page.status_code != 200:
            raise FDAFetchError(f"HTTP {page.status_code} for the FDA page")
    finally:
        if own:
            http.close()
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(page.text, encoding="utf-8")
    return page.text


def ingest_fda_tables(
    *,
    html_cache: Path = FDA_HTML_CACHE,
    csv_path: Path = FDA_SUBSTRATES_CSV,
    manifest_path: Path = FDA_MANIFEST,
    scope_path: Path = Path("configs/scope.yaml"),
    resolver: DrugResolver | None = None,
    refresh: bool = False,
    client: httpx.Client | None = None,
) -> tuple[list[dict[str, str]], list[str]]:
    """Fetch (or reuse) the page, write the CSV and manifest; return (rows, unresolved names)."""
    html = fetch_fda_html(html_cache, refresh=refresh, client=client)
    rows = parse_substrate_tables(html, load_scope_protein_symbols(scope_path))
    records, unresolved = build_substrate_records(rows, resolver or DrugResolver.from_parquet())
    write_substrates_csv(records, csv_path)
    current = re.search(r"Content current as of:\s*([0-9/]+)", re.sub(r"<[^>]+>", " ", html))
    write_manifest(
        manifest_path,
        source="fda_ddi_table",
        url=FDA_PAGE_URL,
        sha256=sha256_file(html_cache),
        license_note="US Government work (FDA); public domain.",
        extra={
            "row_count": len(records),
            "tables": ["2-1", "3-1"],
            "page_content_current_as_of": current.group(1) if current else None,
        },
    )
    return records, unresolved
