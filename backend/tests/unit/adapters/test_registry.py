from tests.unit.adapters.conftest import load
from vbinge.adapters.tmdb import WatchProviderList
from vbinge.availability.registry import match_providers
from vbinge.settings import ProvidersIn, load_config


def providers():
    out = []
    for m in ("movie", "tv"):
        out += WatchProviderList.model_validate(load(f"tmdb_providers_{m}_in.json")).results
    return out


def by_key(matches):
    return {m.key: m for m in matches}


def test_real_in_snapshot_maps_each_key_to_exactly_one_vendor_id():
    cfg = load_config().providers_in
    m = by_key(match_providers(cfg, providers()))
    assert {k: v.vendor_id for k, v in m.items()} == {
        "NETFLIX": 8,
        "PRIME_VIDEO": 119,
        "ZEE5": 232,
        "APPLE_TV_PLUS": 350,
        "JIOHOTSTAR": 2336,
    }
    assert all(v.status == "MATCHED" for v in m.values())


def test_lookalikes_are_not_mapped_but_surface_as_review_hints():
    m = by_key(match_providers(load_config().providers_in, providers()))
    related = {name for _, name in m["PRIME_VIDEO"].related_unmapped}
    assert "Amazon Prime Video with Ads" in related
    assert "Netflix Kids" in {n for _, n in m["NETFLIX"].related_unmapped}
    assert 2 not in m["APPLE_TV_PLUS"].vendor_ids  # "Apple TV Store" (rent/buy) never matched


def test_unmatched_and_ambiguous_are_flagged_never_guessed():
    cfg = ProvidersIn(region="IN", providers={"ZEE5": ["ZEE5"], "NETFLIX": ["Netflix"]})
    from vbinge.adapters.tmdb import WatchProviderInfo as W

    ps = [W(provider_id=1, provider_name="Netflix"), W(provider_id=2, provider_name="netflix")]
    m = by_key(match_providers(cfg, ps))
    assert m["NETFLIX"].status == "AMBIGUOUS" and m["NETFLIX"].vendor_id is None
    assert m["ZEE5"].status == "UNMATCHED"


def test_every_canonical_key_is_covered_by_config():
    assert set(load_config().providers_in.providers) == {
        "NETFLIX",
        "PRIME_VIDEO",
        "ZEE5",
        "APPLE_TV_PLUS",
        "JIOHOTSTAR",
    }
