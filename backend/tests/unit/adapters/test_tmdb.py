import httpx
import pytest
import respx

from tests.unit.adapters.conftest import load
from vbinge.adapters.errors import CredentialInvalid, SchemaDrift
from vbinge.adapters.payloads import LocalBackend, PayloadStore
from vbinge.adapters.tmdb import TmdbAdapter

API = "https://api.themoviedb.org/3"


def adapter(entry, **kw):
    return TmdbAdapter("tok", entry=entry, **kw)


@respx.mock
async def test_provider_list_filters_to_region_ourselves(gate_entry):
    data = load("tmdb_providers_movie_in.json")
    data["results"].append(
        {"provider_id": 999, "provider_name": "Elsewhere", "display_priorities": {"US": 1}}
    )
    respx.get(f"{API}/watch/providers/movie").mock(return_value=httpx.Response(200, json=data))
    names = {p.provider_name for p in await adapter(gate_entry).provider_list("movie", "IN")}
    assert "Netflix" in names and "Elsewhere" not in names


@respx.mock
async def test_sends_bearer_token(gate_entry):
    route = respx.get(f"{API}/watch/providers/regions").mock(
        return_value=httpx.Response(200, json={"results": [{"iso_3166_1": "IN"}]})
    )
    assert await adapter(gate_entry).regions() == ["IN"]
    assert route.calls[0].request.headers["authorization"] == "Bearer tok"


@respx.mock
async def test_details_movie_fixture_and_append_params(gate_entry):
    route = respx.get(f"{API}/movie/27205").mock(
        return_value=httpx.Response(200, json=load("tmdb_movie_27205.json"))
    )
    d = await adapter(gate_entry).details("movie", 27205)
    q = route.calls[0].request.url.params["append_to_response"]
    assert "release_dates" in q and "content_ratings" not in q and "watch/providers" in q
    assert d.display_title == "Inception" and d.external_ids.wikidata_id == "Q25188"
    assert d.directors == ["Christopher Nolan"]
    assert {e.provider_name for e in d.watch_providers.results["IN"].flatrate} >= {"Netflix"}
    assert d.keywords.names


@respx.mock
async def test_details_tv_uses_content_ratings_and_tv_keywords(gate_entry):
    route = respx.get(f"{API}/tv/66732").mock(
        return_value=httpx.Response(200, json=load("tmdb_tv_66732.json"))
    )
    d = await adapter(gate_entry).details("tv", 66732)
    assert "content_ratings" in route.calls[0].request.url.params["append_to_response"]
    assert d.display_title and d.keywords.names


@respx.mock
async def test_discover_params(gate_entry):
    route = respx.get(f"{API}/discover/movie").mock(
        return_value=httpx.Response(200, json=load("tmdb_discover_movie.json"))
    )
    page = await adapter(gate_entry).discover("movie", provider_ids=[8, 119])
    p = route.calls[0].request.url.params
    assert p["watch_region"] == "IN" and p["with_watch_providers"] == "8|119"
    assert p["with_watch_monetization_types"] == "flatrate"
    assert page.total_pages > 1 and page.results


@respx.mock
async def test_partial_response_without_provider_buckets_is_valid(gate_entry):
    respx.get(f"{API}/movie/1/watch/providers").mock(
        return_value=httpx.Response(200, json={"id": 1, "results": {"IN": {"link": "x", "rent": []}}})
    )
    r = await adapter(gate_entry).title_providers("movie", 1)
    assert r.results["IN"].flatrate == []


@respx.mock
async def test_schema_drift_quarantines_payload(gate_entry, tmp_path):
    respx.get(f"{API}/movie/5").mock(
        return_value=httpx.Response(200, json={"id": 5, "original_language": None})
    )
    store = PayloadStore(LocalBackend(tmp_path))
    with pytest.raises(SchemaDrift):
        await adapter(gate_entry, payloads=store).details("movie", 5)
    assert list((tmp_path / "quarantine").rglob("*.json.gz"))


@respx.mock
async def test_bad_token_is_credential_invalid(gate_entry):
    respx.get(f"{API}/watch/providers/regions").mock(
        return_value=httpx.Response(401, json={"status_code": 7})
    )
    with pytest.raises(CredentialInvalid):
        await adapter(gate_entry).regions()


@respx.mock
async def test_changes_and_trending_and_search(gate_entry):
    page = {"page": 1, "total_pages": 1, "results": [{"id": 3}]}
    respx.get(f"{API}/movie/changes").mock(return_value=httpx.Response(200, json=page))
    respx.get(f"{API}/trending/tv/week").mock(return_value=httpx.Response(200, json=page))
    s = respx.get(f"{API}/search/tv").mock(return_value=httpx.Response(200, json=page))
    a = adapter(gate_entry)
    assert (await a.changes("movie", start_date="2026-12-01", end_date="2026-12-02")).results[0].id == 3
    assert (await a.trending("tv")).results[0].id == 3
    await a.search("tv", "x", 2020)
    assert s.calls[0].request.url.params["first_air_date_year"] == "2020"
