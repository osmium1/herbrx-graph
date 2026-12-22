"""Offline unit tests for NCCIH, PMC OA, CAERS, and DailyMed corpus ingestors."""

from __future__ import annotations

from pathlib import Path

import httpx

from herbrx.ingest.caers import CAERSIngestor, parse_caers_event
from herbrx.ingest.dailymed import DailyMedIngestor, parse_spl_sections
from herbrx.ingest.nccih import NCCIHIngestor, parse_nccih_html
from herbrx.ingest.pmc_oa import PMCOAIngestor, parse_pmc_jats_xml


def test_nccih_parse_and_robots_respect(tmp_path: Path) -> None:
    html = """
    <html><body>
      <nav>Navigation noise</nav>
      <h2>Background</h2>
      <p>St. John's wort is an herbal supplement.</p>
      <h2>Side Effects and Cautions</h2>
      <p>It can interact with many prescription drugs.</p>
    </body></html>
    """
    sections = parse_nccih_html(html)
    assert len(sections) == 2
    assert sections[0].section == "Background"
    assert "St. John's wort" in sections[0].text

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /health/blocked\n")
        if request.url.path == "/health/st-john-s-wort":
            return httpx.Response(200, text=html)
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        ing = NCCIHIngestor(
            output_path=tmp_path / "nccih.jsonl",
            manifest_path=tmp_path / "nccih.json",
            min_interval_seconds=0.0,
            http_client=http,
        )
        docs = ing.ingest_botanicals(
            [
                {
                    "entity_id": "botanical:hypericum_perforatum",
                    "name": "Hypericum perforatum",
                    "common_name": "St. John's wort",
                },
                {
                    "entity_id": "botanical:blocked",
                    "name": "Blocked",
                    "common_name": "blocked",
                },
            ]
        )
    assert len(docs) == 1
    assert docs[0].doc_id == "nccih:st-john-s-wort"
    assert (tmp_path / "nccih.json").exists()


def test_pmc_oa_license_filtering_and_jats_parse(tmp_path: Path) -> None:
    jats_xml = """
    <pmc-articleset>
      <article>
        <front><article-meta>
          <article-id pub-id-type="pmc">PMC111111</article-id>
          <article-id pub-id-type="pmid">999111</article-id>
          <title-group><article-title>Hyperforin PK Study</article-title></title-group>
          <pub-date><year>2024</year></pub-date>
          <permissions>
            <license xlink:href="https://creativecommons.org/licenses/by/4.0/">
              <license-p>CC BY 4.0</license-p>
            </license>
          </permissions>
          <abstract><p>Hyperforin induces CYP3A4 via PXR.</p></abstract>
        </article-meta></front>
        <body><sec><title>Results</title><p>Midazolam AUC decreased.</p></sec></body>
      </article>
      <article>
        <front><article-meta>
          <article-id pub-id-type="pmc">PMC222222</article-id>
          <permissions>
            <license xlink:href="https://creativecommons.org/licenses/by-nc/4.0/">
              <license-p>CC BY-NC 4.0</license-p>
            </license>
          </permissions>
          <abstract><p>Non-commercial article should be excluded.</p></abstract>
        </article-meta></front>
      </article>
    </pmc-articleset>
    """.replace(
        "xlink:href",
        'xmlns:xlink="http://www.w3.org/1999/xlink" xlink:href',
    )
    parsed = parse_pmc_jats_xml(jats_xml, entity_ids_hint=["botanical:hypericum_perforatum"])
    assert len(parsed) == 1
    assert parsed[0].doc_id == "pmc:PMC111111"
    assert parsed[0].pmid == "999111"
    assert parsed[0].year == 2024
    assert len(parsed[0].sections) == 2

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/esearch.fcgi"):
            return httpx.Response(200, json={"esearchresult": {"idlist": ["111111"]}})
        if request.url.path.endswith("/efetch.fcgi"):
            return httpx.Response(200, text=jats_xml)
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        ing = PMCOAIngestor(
            output_path=tmp_path / "pmc.jsonl",
            manifest_path=tmp_path / "pmc.json",
            min_interval_seconds=0.0,
            http_client=http,
        )
        docs = ing.ingest_botanicals(
            [{"entity_id": "botanical:hypericum_perforatum", "name": "Hypericum perforatum"}]
        )
    assert len(docs) == 1
    assert (tmp_path / "pmc.json").exists()


def test_caers_parse_and_ingest(tmp_path: Path) -> None:
    ev = {
        "report_number": "CAERS-123",
        "date_started": "20230501",
        "products": [{"name_brand": "Ginkgo Biloba 120mg"}],
        "reactions": ["HEMORRHAGE"],
        "outcomes": ["HOSPITALIZATION"],
    }
    doc = parse_caers_event(ev, entity_ids_hint=["botanical:ginkgo_biloba"])
    assert doc is not None
    assert doc.doc_id == "caers:CAERS-123"
    assert doc.year == 2023

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"results": [ev]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        ing = CAERSIngestor(
            output_path=tmp_path / "caers.jsonl",
            manifest_path=tmp_path / "caers.json",
            http_client=http,
        )
        docs = ing.ingest_products(
            [{"entity_id": "botanical:ginkgo_biloba", "search_term": "Ginkgo"}]
        )
    assert len(docs) == 1
    assert (tmp_path / "caers.json").exists()


def test_dailymed_spl_parse_and_ingest(tmp_path: Path) -> None:
    spl_xml = """
    <document xmlns="urn:hl7-org:v3">
      <component><structuredBody><component><section>
        <code code="34073-7" displayName="DRUG INTERACTIONS SECTION"/>
        <text>Warfarin interacts with St. John's wort.</text>
      </section></component><component><section>
        <code code="34070-3" displayName="CONTRAINDICATIONS SECTION"/>
        <text>Contraindicated in active bleeding.</text>
      </section></component></structuredBody></component>
    </document>
    """
    doc = parse_spl_sections(
        spl_xml,
        set_id="set-abc",
        drug_name="warfarin",
        entity_ids_hint=["drug:warfarin"],
    )
    assert doc is not None
    assert [s.section for s in doc.sections] == ["Drug Interactions", "Contraindications"]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/spls.json"):
            return httpx.Response(200, json={"data": [{"setid": "set-abc"}]})
        if request.url.path.endswith("/spls/set-abc.xml"):
            return httpx.Response(200, text=spl_xml)
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        ing = DailyMedIngestor(
            output_path=tmp_path / "dm.jsonl",
            manifest_path=tmp_path / "dm.json",
            http_client=http,
        )
        docs = ing.ingest_drugs([{"entity_id": "drug:warfarin", "name": "warfarin"}])
    assert len(docs) == 1
    assert docs[0].set_id == "set-abc"
    assert (tmp_path / "dm.json").exists()
