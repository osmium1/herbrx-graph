"""Expand data/curated/key_constituents.csv with in-scope plant -> compound CONTAINS rows.

InChIKeys and SMILES come from PubChem PUG-REST. A citation PMID is written only when a PubMed
record fetched in this run names both the plant and the compound together with a containment
phrase in its title/abstract (a mechanical check, recorded in the row's notes); otherwise the
citation stays blank and the row is logged in docs/reports/curation_todo.md. PMIDs listed in the
exclusion file (gold-cited PMIDs) are never used as citations.
"""

from __future__ import annotations

import csv
import json
import re
import time
import xml.etree.ElementTree as ET
from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

import httpx

PUBCHEM_PROPS = (
    "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/{name}/property/InChIKey,SMILES/JSON"
)
EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
USER_AGENT = "herbrx-research-bot/0.1"
KEY_CONSTITUENTS = Path("data/curated/key_constituents.csv")
CURATION_TODO = Path("docs/reports/curation_todo.md")
PUBCHEM_CACHE = Path("data/raw/pubchem/key_constituents.json")
CSV_FIELDS = [
    "source_entity_id",
    "phytochemical_name",
    "inchikey",
    "smiles",
    "target_uniprot_id",
    "relationship_type",
    "mechanism",
    "evidence_level",
    "citation",
    "notes",
]
CONTAINMENT_RE = re.compile(
    r"\b(contain|contains|containing|constituent|constituents|isolated|isolation|component|"
    r"components|major (?:active|compound|bioactive)|bioactive|content of)\b",
    re.IGNORECASE,
)
TODO_BEGIN = "<!-- BEGIN auto: key_constituents -->"
TODO_END = "<!-- END auto: key_constituents -->"


@dataclass(frozen=True)
class Candidate:
    """A plant/food -> compound pair to add."""

    entity_id: str
    compound: str
    pubchem_name: str
    plant_terms: tuple[str, ...]
    compound_terms: tuple[str, ...]
    user_listed: bool = True  # False: only added when a citation is confirmed


# entity | compound | PubChem name (blank = compound) | plant terms | compound terms | listed
# "listed" 1 = named in the task (added even without a citation), 0 = extra (needs a citation)
_TABLE = """
botanical:hypericum_perforatum|hypericin||Hypericum|hypericin|1
botanical:curcuma_longa|curcumin||Curcuma longa;turmeric|curcumin|1
botanical:piper_nigrum|piperine||Piper nigrum;black pepper|piperine|1
botanical:ginkgo_biloba|quercetin||Ginkgo|quercetin|1
food:vitis_vinifera|resveratrol||Vitis vinifera;grape|resveratrol|1
botanical:glycyrrhiza_glabra|glycyrrhizin||Glycyrrhiza;licorice|glycyrrhizin;glycyrrhizic acid|1
botanical:zingiber_officinale|6-gingerol||Zingiber officinale;ginger|gingerol|1
botanical:allium_sativum|allicin||Allium sativum;garlic|allicin|1
botanical:panax_ginseng|ginsenoside Rb1||Panax ginseng;ginseng|ginsenoside Rb1;ginsenoside-Rb1|1
botanical:piper_methysticum|kavain||Piper methysticum;kava|kavain|1
botanical:withania_somnifera|withaferin A||Withania somnifera;ashwagandha|withaferin A|1
botanical:bacopa_monnieri|bacoside A||Bacopa|bacoside A;bacoside-A|1
botanical:andrographis_paniculata|andrographolide||Andrographis|andrographolide|1
botanical:tinospora_cordifolia|berberine||Tinospora|berberine|1
food:citrus_paradisi|naringenin||grapefruit;Citrus paradisi|naringenin|1
botanical:cannabis_sativa|delta-9-THC|dronabinol|Cannabis sativa;cannabis|tetrahydrocannabinol|0
botanical:mitragyna_speciosa|mitragynine||Mitragyna speciosa;kratom|mitragynine|0
food:coffea_arabica|caffeine||Coffea arabica;coffee|caffeine|0
food:brassica_oleracea|sulforaphane||Brassica oleracea;broccoli|sulforaphane|0
food:glycine_max|genistein||Glycine max;soy;soybean|genistein|0
food:punica_granatum|punicalagin||Punica granatum;pomegranate|punicalagin|0
botanical:boswellia_serrata|3-acetyl-11-keto-beta-boswellic acid||Boswellia|boswellic acid;AKBA|0
botanical:ginkgo_biloba|ginkgolide B||Ginkgo|ginkgolide B;ginkgolide-B|0
botanical:cinnamomum_cassia|cinnamaldehyde||Cinnamomum cassia;cinnamon|cinnamaldehyde|0
botanical:nigella_sativa|thymoquinone||Nigella sativa|thymoquinone|0
botanical:salvia_miltiorrhiza|tanshinone IIA||Salvia miltiorrhiza;danshen|tanshinone IIA|0
"""


def _parse_table(table: str) -> tuple[Candidate, ...]:
    out: list[Candidate] = []
    for line in table.strip().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        entity, compound, pubchem, plants, compounds, listed = line.split("|")
        out.append(
            Candidate(
                entity,
                compound,
                pubchem or compound,
                tuple(plants.split(";")),
                tuple(compounds.split(";")),
                listed == "1",
            )
        )
    return tuple(out)


CANDIDATES: tuple[Candidate, ...] = _parse_table(_TABLE)


@dataclass
class Resolved:
    """A candidate with PubChem identifiers and (maybe) a confirmed PMID."""

    candidate: Candidate
    inchikey: str | None = None
    smiles: str | None = None
    cid: int | None = None
    pmid: int | None = None
    problems: list[str] = field(default_factory=list)


class Throttle:
    """Minimum interval between requests."""

    def __init__(self, interval: float) -> None:
        self.interval = interval
        self._last = 0.0

    def wait(self) -> None:
        delta = time.monotonic() - self._last
        if delta < self.interval:
            time.sleep(self.interval - delta)
        self._last = time.monotonic()


def make_client() -> httpx.Client:
    return httpx.Client(timeout=30.0, follow_redirects=True, headers={"User-Agent": USER_AGENT})


def pubchem_lookup(
    name: str, client: httpx.Client, throttle: Throttle, cache: dict[str, dict[str, object]]
) -> dict[str, object] | None:
    """InChIKey + SMILES by compound name; cached; None if PubChem has no match."""
    if name in cache:
        return cache[name] or None
    throttle.wait()
    resp = client.get(PUBCHEM_PROPS.format(name=quote(name, safe="")))
    if resp.status_code == 404:
        cache[name] = {}
        return None
    resp.raise_for_status()
    props = resp.json()["PropertyTable"]["Properties"][0]
    out: dict[str, object] = {
        "cid": int(props["CID"]),
        "inchikey": str(props["InChIKey"]),
        "smiles": str(props.get("SMILES") or props.get("IsomericSMILES") or ""),
    }
    cache[name] = out
    return out


def _abstract(article: ET.Element) -> tuple[int, str]:
    pmid = int(article.findtext(".//PMID") or 0)
    title_el = article.find(".//ArticleTitle")
    title = "".join(title_el.itertext()) if title_el is not None else ""
    abstract = " ".join("".join(e.itertext()) for e in article.findall(".//Abstract/AbstractText"))
    return pmid, f"{title} {abstract}".strip()


_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def _mentions(text: str, terms: Collection[str]) -> bool:
    return any(re.search(rf"\b{re.escape(t.lower())}\b", text) for t in terms)


def supports_containment(text: str, cand: Candidate) -> bool:
    """True if ONE sentence names the plant, the compound and a containment phrase."""
    for sentence in _SENTENCE_SPLIT_RE.split(text):
        low = sentence.lower()
        if (
            _mentions(low, cand.compound_terms)
            and _mentions(low, cand.plant_terms)
            and CONTAINMENT_RE.search(low)
        ):
            return True
    return False


def confirm_containment_pmid(
    cand: Candidate,
    client: httpx.Client,
    throttle: Throttle,
    exclude: Collection[int],
) -> int | None:
    """First PubMed record whose title/abstract names the plant, the compound and containment."""
    compound = " OR ".join(f'"{t}"[Title/Abstract]' for t in cand.compound_terms)
    plant = " OR ".join(f'"{t}"[Title/Abstract]' for t in cand.plant_terms)
    throttle.wait()
    search = client.get(
        f"{EUTILS}/esearch.fcgi",
        params={
            "db": "pubmed",
            "retmode": "json",
            "retmax": 25,
            "sort": "relevance",
            "term": f"({compound}) AND ({plant}) AND hasabstract",
        },
    )
    search.raise_for_status()
    ids = [i for i in search.json()["esearchresult"]["idlist"] if int(i) not in exclude]
    if not ids:
        return None
    throttle.wait()
    fetched = client.get(
        f"{EUTILS}/efetch.fcgi", params={"db": "pubmed", "retmode": "xml", "id": ",".join(ids)}
    )
    fetched.raise_for_status()
    articles = {
        pmid: text
        for pmid, text in (
            _abstract(a) for a in ET.fromstring(fetched.text).findall(".//PubmedArticle")
        )
    }
    for pid in ids:  # keep relevance order
        if supports_containment(articles.get(int(pid), ""), cand):
            return int(pid)
    return None


def resolve_candidates(
    candidates: Collection[Candidate],
    client: httpx.Client,
    exclude_pmids: Collection[int],
    cache_path: Path = PUBCHEM_CACHE,
) -> list[Resolved]:
    """PubChem + PubMed lookups for every candidate (no CSV writes)."""
    cache: dict[str, dict[str, object]] = (
        json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
    )
    pubchem_throttle, pubmed_throttle = Throttle(0.3), Throttle(0.4)
    results: list[Resolved] = []
    for cand in candidates:
        item = Resolved(cand)
        try:
            found = pubchem_lookup(cand.pubchem_name, client, pubchem_throttle, cache)
        except httpx.HTTPError as exc:
            found = None
            item.problems.append(f"PubChem error: {exc}")
        if found:
            item.inchikey, item.smiles = str(found["inchikey"]), str(found["smiles"]) or None
            item.cid = int(str(found["cid"]))
        elif not item.problems:
            item.problems.append("PubChem has no match for the compound name")
        try:
            item.pmid = confirm_containment_pmid(cand, client, pubmed_throttle, exclude_pmids)
        except (httpx.HTTPError, ET.ParseError) as exc:
            item.problems.append(f"PubMed error: {exc}")
        results.append(item)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(cache, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return results


def existing_pairs(path: Path) -> set[tuple[str, str]]:
    """(entity_id, lowercase compound name) of active rows already in the CSV."""
    lines = [
        ln
        for ln in path.read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.lstrip().startswith("#")
    ]
    return {
        (r["source_entity_id"], r["phytochemical_name"].strip().lower())
        for r in csv.DictReader(lines)
    }


def to_csv_row(item: Resolved) -> dict[str, str]:
    cand = item.candidate
    if item.pmid:
        note = (
            f"PubChem CID {item.cid}; citation auto-confirmed: PubMed title/abstract "
            "names plant, compound and a containment phrase in one sentence"
        )
    else:
        note = (
            f"PubChem CID {item.cid}; citation blank: no PubMed abstract confirmed "
            "containment (see curation_todo.md)"
        )
    return {
        "source_entity_id": cand.entity_id,
        "phytochemical_name": cand.compound,
        "inchikey": item.inchikey or "",
        "smiles": item.smiles or "",
        "target_uniprot_id": "",
        "relationship_type": "CONTAINS",
        "mechanism": "",
        "evidence_level": "CURATED_SEED",
        "citation": f"PMID:{item.pmid}" if item.pmid else "",
        "notes": note,
    }


def select_rows(
    resolved: list[Resolved], present: set[tuple[str, str]]
) -> tuple[list[Resolved], list[Resolved]]:
    """Split into (rows to add, rows skipped). Extras without a confirmed PMID are skipped."""
    add: list[Resolved] = []
    skipped: list[Resolved] = []
    for item in resolved:
        key = (item.candidate.entity_id, item.candidate.compound.lower())
        if key in present:
            continue
        if not item.inchikey or (not item.candidate.user_listed and not item.pmid):
            skipped.append(item)
        else:
            add.append(item)
    return add, skipped


def append_rows(path: Path, rows: list[dict[str, str]]) -> None:
    text = path.read_text(encoding="utf-8")
    if not text.endswith("\n"):
        text += "\n"
    with path.open("w", encoding="utf-8", newline="") as handle:
        handle.write(text)
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS, lineterminator="\n")
        writer.writerows(rows)


def blank_citation_rows(path: Path) -> list[tuple[str, str]]:
    """Active CONTAINS rows in the CSV that still have no citation."""
    lines = [
        ln
        for ln in path.read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.lstrip().startswith("#")
    ]
    return [
        (r["source_entity_id"], r["phytochemical_name"])
        for r in csv.DictReader(lines)
        if r["relationship_type"] == "CONTAINS" and not r["citation"].strip()
    ]


def render_todo_section(blank: list[tuple[str, str]], skipped: list[Resolved]) -> str:
    lines = [TODO_BEGIN, "### Auto-generated by `herbrx ingest constituents`", ""]
    lines.append(
        f"Active rows with a blank citation ({len(blank)}): containment was not confirmed in a "
        "PubMed abstract; verify manually."
    )
    lines += [f"- `{ent}` -> {name}" for ent, name in blank] or ["- none"]
    lines += ["", f"Candidates not added this run ({len(skipped)}):"]
    for s in skipped:
        why = "; ".join(s.problems) or "no confirmed citation (extra candidate, not user-listed)"
        lines.append(f"- `{s.candidate.entity_id}` -> {s.candidate.compound}: {why}")
    if not skipped:
        lines.append("- none")
    lines += ["", TODO_END]
    return "\n".join(lines)


def update_todo(path: Path, section: str) -> None:
    text = path.read_text(encoding="utf-8") if path.exists() else "# Curation TODO Log\n"
    if TODO_BEGIN in text and TODO_END in text:
        head, rest = text.split(TODO_BEGIN, 1)
        tail = rest.split(TODO_END, 1)[1]
        text = head + section + tail
    else:
        text = (
            text.rstrip("\n")
            + "\n\n## `data/curated/key_constituents.csv` (auto)\n\n"
            + section
            + "\n"
        )
    path.write_text(text, encoding="utf-8")


def load_excluded_pmids(path: Path = Path("eval/gold/gold_cited_pmids.txt")) -> set[int]:
    """PMIDs listed in the exclusion file (used only as an exclusion list)."""
    if not path.exists():
        return set()
    return {int(x) for x in path.read_text(encoding="utf-8").split() if x.strip()}


def expand_key_constituents(
    *,
    csv_path: Path = KEY_CONSTITUENTS,
    todo_path: Path = CURATION_TODO,
    exclude_pmids: Collection[int] = (),
    client: httpx.Client | None = None,
    cache_path: Path = PUBCHEM_CACHE,
    candidates: Collection[Candidate] = CANDIDATES,
) -> tuple[list[Resolved], list[Resolved]]:
    """Resolve candidates, append new rows to the CSV, and refresh the TODO log."""
    own = client is None
    http = client or make_client()
    try:
        resolved = resolve_candidates(candidates, http, exclude_pmids, cache_path)
    finally:
        if own:
            http.close()
    add, skipped = select_rows(resolved, existing_pairs(csv_path))
    append_rows(csv_path, [to_csv_row(a) for a in add])
    update_todo(todo_path, render_todo_section(blank_citation_rows(csv_path), skipped))
    return add, skipped
