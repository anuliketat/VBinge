from datetime import UTC, datetime, timedelta

from vbinge.availability.rules import Freshness, arrival_known, freshness, normalize_access, plan_spans
from vbinge.catalog.identity import Action, Candidate, Existing, normalize_title, resolve

NOW = datetime(2026, 12, 8, 12, tzinfo=UTC)


def test_access_normalization_covers_every_tmdb_bucket():
    assert [normalize_access(b) for b in ("flatrate", "free", "ads", "rent", "buy", "weird")] == [
        "SUBSCRIPTION",
        "FREE",
        "FREE_WITH_ADS",
        "RENT",
        "BUY",
        "UNKNOWN",
    ]


def test_freshness_only_recent_confirmation_is_fresh():
    f = lambda h, **k: freshness(  # noqa: E731
        last_confirmed_at=None if h is None else NOW - timedelta(hours=h),
        ended=False,
        now=NOW,
        stale_after_hours=24,
        **k,
    )
    assert f(1) is Freshness.FRESH_AVAILABLE
    assert f(23.9) is Freshness.FRESH_AVAILABLE
    assert f(24) is Freshness.NEEDS_RECHECK  # boundary is stale
    assert f(500) is Freshness.NEEDS_RECHECK
    assert f(None) is Freshness.UNKNOWN


def test_ended_span_is_never_fresh():
    assert freshness(last_confirmed_at=NOW, ended=True, now=NOW, stale_after_hours=24) is Freshness.ENDED


def test_plan_spans():
    p = plan_spans({("a", "SUBSCRIPTION"), ("b", "SUBSCRIPTION")}, {("a", "SUBSCRIPTION"), ("c", "FREE")})
    assert p.confirm == {("a", "SUBSCRIPTION")}
    assert p.end == {("b", "SUBSCRIPTION")}
    assert p.create == {("c", "FREE")}


def test_plan_spans_treats_access_type_change_as_end_plus_create():
    p = plan_spans({("a", "SUBSCRIPTION")}, {("a", "RENT")})
    assert p.end == {("a", "SUBSCRIPTION")} and p.create == {("a", "RENT")}


def test_arrival_only_known_with_a_prior_snapshot():
    assert arrival_known(had_prior_complete_snapshot=False) is False
    assert arrival_known(had_prior_complete_snapshot=True) is True


def test_normalize_title():
    assert normalize_title("The Matrix (1999)") == "matrix"
    assert normalize_title("Léon: The Professional") == "leon the professional"


C = Candidate("tmdb_movie", "10", "MOVIE", "Dune", 2021, "en", "tt1", ("Denis Villeneuve",))


def test_exact_external_id_is_authoritative_even_if_title_differs():
    d = resolve(C, by_external={("tmdb_movie", "10"): "T1"}, imdb_owner=None, pool=[])
    assert d.action is Action.MATCH_EXISTING and d.title_id == "T1"


def test_remake_with_different_year_is_not_merged():
    pool = [Existing("T9", "MOVIE", "Dune", 1984, "en", ("David Lynch",))]
    assert resolve(C, by_external={}, imdb_owner=None, pool=pool).action is Action.CREATE_VERIFIED


def test_same_title_year_type_language_under_new_id_needs_review():
    pool = [Existing("T9", "MOVIE", "Dune", 2021, "en")]
    d = resolve(C, by_external={}, imdb_owner=None, pool=pool)
    assert d.action is Action.CREATE_NEEDS_REVIEW and d.review_against == ("T9",)


def test_different_language_or_director_or_type_is_not_a_match():
    for e in (
        Existing("a", "MOVIE", "Dune", 2021, "fr"),
        Existing("b", "MOVIE", "Dune", 2021, "en", ("Someone Else",)),
        Existing("c", "SERIES", "Dune", 2021, "en"),
    ):
        assert resolve(C, by_external={}, imdb_owner=None, pool=[e]).action is Action.CREATE_VERIFIED


def test_imdb_collision_needs_review():
    d = resolve(C, by_external={}, imdb_owner="T7", pool=[])
    assert d.action is Action.CREATE_NEEDS_REVIEW and d.review_against == ("T7",)
