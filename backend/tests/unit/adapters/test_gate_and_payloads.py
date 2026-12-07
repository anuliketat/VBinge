import pytest

from vbinge.adapters.errors import SourceDisabled
from vbinge.adapters.gate import require_enabled
from vbinge.adapters.imdb import ImdbDatasetsAdapter
from vbinge.adapters.payloads import LocalBackend, PayloadStore, content_hash
from vbinge.adapters.tmdb import TmdbAdapter
from vbinge.adapters.watchmode import WatchmodeAdapter
from vbinge.adapters.wikidata import WikidataAdapter
from vbinge.adapters.wikipedia import WikipediaAdapter
from vbinge.adapters.youtube import YouTubeAdapter
from vbinge.settings import SourceEntry

FULL = dict(
    provider="p",
    dataset_or_api="d",
    permitted_purpose="x",
    commercial_status="x",
    attribution_text="x",
    cache_retention_rule="x",
    derivative_data_rights="x",
    ai_processing_rights="x",
    deletion_obligations="x",
    rate_limits="x",
)


def entry(**over):
    return SourceEntry(**{**FULL, "reviewed_by": "me", "reviewed_at": "2026-12-07", "enabled": True, **over})


def test_gate_accepts_complete_enabled_reviewed_entry():
    assert require_enabled("tmdb", entry())


@pytest.mark.parametrize(
    "over",
    [
        {"enabled": False},
        {"cache_retention_rule": "TODO: confirm"},
        {"reviewed_by": None},
        {"reviewed_at": None},
    ],
)
def test_gate_rejects_incomplete(over):
    with pytest.raises(SourceDisabled):
        require_enabled("tmdb", entry(**over))


def test_disabled_entry_blocks_construction_of_every_adapter():
    off = entry(enabled=False)
    for build in (
        lambda: TmdbAdapter("t", entry=off),
        lambda: WikidataAdapter("c", entry=off),
        lambda: WikipediaAdapter("c", entry=off),
        lambda: ImdbDatasetsAdapter(entry=off),
        lambda: YouTubeAdapter("k", entry=off),
        lambda: WatchmodeAdapter(entry=off),
    ):
        with pytest.raises(SourceDisabled):
            build()


def test_shipped_register_is_never_enabled_without_a_reviewer():
    from vbinge.settings import get_config

    for key, e in get_config().sources.sources.items():
        if e.enabled:
            assert e.reviewed_by and e.reviewed_at and e.gate_complete, key


def test_hash_is_order_independent():
    assert content_hash({"a": 1, "b": [1, 2]}) == content_hash({"b": [1, 2], "a": 1})
    assert content_hash({"a": 1}) != content_hash({"a": 2})


async def test_payload_roundtrip_and_quarantine_path(tmp_path):
    store = PayloadStore(LocalBackend(tmp_path))
    path, h = await store.save("tmdb", {"x": 1})
    assert path.startswith("tmdb/") and path.endswith(f"{h}.json.gz")
    assert await store.load(path) == {"x": 1}
    qpath, _ = await store.save("tmdb", {"x": 1}, quarantine=True)
    assert qpath.startswith("quarantine/tmdb/")
