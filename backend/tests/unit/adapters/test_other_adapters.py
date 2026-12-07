import gzip
from datetime import date

import httpx
import pytest
import respx

from tests.unit.adapters.test_gate_and_payloads import entry
from vbinge.adapters.errors import NotFound, SchemaDrift
from vbinge.adapters.imdb import ImdbDatasetsAdapter
from vbinge.adapters.watchmode import WatchmodeAdapter
from vbinge.adapters.wikidata import WikidataAdapter
from vbinge.adapters.wikipedia import WikipediaAdapter, html_to_paragraphs
from vbinge.adapters.youtube import YouTubeAdapter

E = entry()


def claim(qid):
    return {"mainsnak": {"datavalue": {"value": {"id": qid}}}}


@respx.mock
async def test_wikidata_extracts_facts_and_sends_user_agent():
    doc = {
        "entities": {
            "Q25188": {
                "sitelinks": {"enwiki": {"title": "Inception"}},
                "claims": {
                    "P166": [claim("Q1"), claim("Q2")],
                    "P57": [claim("Q3")],
                    "P1411": [{"mainsnak": {}}],
                },
            }
        }
    }
    route = respx.get("https://www.wikidata.org/wiki/Special:EntityData/Q25188.json").mock(
        return_value=httpx.Response(200, json=doc)
    )
    a = WikidataAdapter("https://example.org/contact", entry=E)
    f = await a.entity("Q25188")
    assert f.enwiki_title == "Inception" and f.awards == ["Q1", "Q2"] and f.directors == ["Q3"]
    assert f.nominations == [] and f.series == []
    assert route.calls[0].request.headers["user-agent"].startswith("VBinge/0.1 (personal non-commercial;")


async def test_wikidata_rejects_malformed_qid():
    with pytest.raises(ValueError):
        await WikidataAdapter("c", entry=E).entity("Q1; DROP")


@respx.mock
async def test_wikidata_schema_drift():
    respx.get("https://www.wikidata.org/wiki/Special:EntityData/Q9.json").mock(
        return_value=httpx.Response(200, json={"entities": {}})
    )
    with pytest.raises(SchemaDrift):
        await WikidataAdapter("c", entry=E).entity("Q9")


def test_html_to_paragraphs_drops_citations_and_tags():
    html = "<div><p>A <b>thief</b> steals.<sup>[1]</sup></p><table><tr><td><p>box</p></td></tr></table><p> \n</p><p>Second.</p></div>"
    assert html_to_paragraphs(html) == ["A thief steals.", "Second."]


@respx.mock
async def test_wikipedia_plot_returns_ordered_paragraphs_revision_and_attribution():
    def handler(request: httpx.Request) -> httpx.Response:
        p = request.url.params
        if p["prop"] == "sections|revid":
            return httpx.Response(
                200,
                json={
                    "parse": {
                        "title": "Inception",
                        "revid": 123,
                        "sections": [
                            {"index": "1", "line": "Plot", "toclevel": 1},
                            {"index": "2", "line": "Cast", "toclevel": 1},
                        ],
                    }
                },
            )
        assert p["section"] == "1"
        return httpx.Response(200, json={"parse": {"text": "<p>One.</p><p>Two.</p>"}})

    respx.get("https://en.wikipedia.org/w/api.php").mock(side_effect=handler)
    plot = await WikipediaAdapter("c", entry=E).plot("Inception")
    assert plot.paragraphs == ["One.", "Two."] and plot.revision_id == 123
    assert plot.url.endswith("?oldid=123") and plot.license == "CC BY-SA 4.0"


@respx.mock
async def test_wikipedia_missing_page_and_missing_plot_are_not_found():
    api = respx.get("https://en.wikipedia.org/w/api.php")
    api.mock(return_value=httpx.Response(200, json={"error": {"code": "missingtitle"}}))
    with pytest.raises(NotFound):
        await WikipediaAdapter("c", entry=E).plot("Nope")
    api.mock(
        return_value=httpx.Response(
            200,
            json={
                "parse": {
                    "title": "X",
                    "revid": 1,
                    "sections": [{"index": "1", "line": "Cast", "toclevel": 1}],
                }
            },
        )
    )
    with pytest.raises(NotFound):
        await WikipediaAdapter("c", entry=E).plot("X")


@respx.mock
async def test_wikipedia_pageviews_encodes_title_and_parses_days():
    route = respx.get(
        url__startswith="https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/"
    ).mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [{"timestamp": "2026120100", "views": 10}, {"timestamp": "2026120200", "views": 12}]
            },
        )
    )
    v = await WikipediaAdapter("c", entry=E).pageviews(
        "Inception (film)", date(2026, 12, 1), date(2026, 12, 2)
    )
    assert v == {"20261201": 10, "20261202": 12}
    assert "Inception_%28film%29" in str(route.calls[0].request.url) or "Inception_(film)" in str(
        route.calls[0].request.url
    )


TSV = "tconst\taverageRating\tnumVotes\ntt0000001\t5.7\t2000\ntt1375666\t8.8\t2800000\ntt0000003\t6.5\t300\n"


@respx.mock
async def test_imdb_streams_and_keeps_only_wanted_rows():
    respx.get("https://datasets.imdbws.com/title.ratings.tsv.gz").mock(
        return_value=httpx.Response(200, content=gzip.compress(TSV.encode()))
    )
    r = await ImdbDatasetsAdapter(entry=E).ratings_for(["tt1375666", "tt9999999"])
    assert set(r) == {"tt1375666"} and r["tt1375666"].num_votes == 2800000


@respx.mock
async def test_imdb_rejects_unexpected_header():
    respx.get("https://datasets.imdbws.com/title.ratings.tsv.gz").mock(
        return_value=httpx.Response(200, content=gzip.compress(b"a\tb\tc\n1\t2\t3\n"))
    )
    with pytest.raises(ValueError):
        await ImdbDatasetsAdapter(entry=E).ratings_for(["tt1"])


@respx.mock
async def test_youtube_batches_of_50_and_dedupes():
    def handler(request: httpx.Request) -> httpx.Response:
        ids = request.url.params["id"].split(",")
        return httpx.Response(
            200,
            json={
                "items": [
                    {"id": i, "snippet": {"title": f"t{i}"}, "statistics": {"viewCount": "5"}} for i in ids
                ]
            },
        )

    route = respx.get("https://www.googleapis.com/youtube/v3/videos").mock(side_effect=handler)
    ids = [f"v{i}" for i in range(120)] + ["v0"]
    out = await YouTubeAdapter("k", entry=E).videos(ids)
    assert route.call_count == 3 and len(out) == 120 and out[0].statistics.viewCount == 5


async def test_watchmode_stub_is_not_implemented_even_when_enabled():
    with pytest.raises(NotImplementedError):
        await WatchmodeAdapter(entry=E).title_sources(1)
