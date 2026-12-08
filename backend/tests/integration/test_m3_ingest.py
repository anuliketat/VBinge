from datetime import timedelta

import pytest
from sqlalchemy import text

from vbinge.catalog.identity import Action
from vbinge.catalog.ingest import ingest_title, record_fetch

from .m3 import T0, details, inception, open_spans, setup, with_region

pytestmark = pytest.mark.integration

IN_ALL = {
    "flatrate": [(8, "Netflix"), (119, "Amazon Prime Video"), (2100, "Amazon Prime Video with Ads")],
    "ads": [(2336, "JioHotstar")],
    "rent": [(2, "Apple TV Store")],  # unmapped provider, rent only
}


async def test_first_ingest_builds_spans_collapses_variants_and_ignores_unmapped(session):
    src, amap = await setup(session)
    raw = with_region(inception(), **IN_ALL)
    res = await ingest_title(session, "movie", details(raw), source_id=src, alias_map=amap, now=T0)
    await session.commit()
    assert res.action is Action.CREATE_VERIFIED and res.created_spans == 3
    # Prime appears once even though two TMDB ids (119 and 2100) list it; JioHotstar is free-with-ads.
    assert await open_spans(session, res.title_id) == [
        ("JIOHOTSTAR", "FREE_WITH_ADS", False),
        ("NETFLIX", "SUBSCRIPTION", False),
        ("PRIME_VIDEO", "SUBSCRIPTION", False),
    ]
    ids = (
        (await session.execute(text("SELECT namespace FROM catalog.media_external_ids ORDER BY 1")))
        .scalars()
        .all()
    )
    assert ids == ["imdb", "tmdb_movie", "wikidata"]


async def test_duplicate_delivery_is_a_noop_that_only_bumps_confirmation(session):
    src, amap = await setup(session)
    d = details(with_region(inception(), **IN_ALL))
    r1 = await ingest_title(session, "movie", d, source_id=src, alias_map=amap, now=T0)
    n1 = (await session.execute(text("SELECT count(*) FROM availability.observations"))).scalar()
    r2 = await ingest_title(session, "movie", d, source_id=src, alias_map=amap, now=T0 + timedelta(hours=5))
    await session.commit()
    assert r2.title_id == r1.title_id and r2.action is Action.MATCH_EXISTING
    assert (r2.created_spans, r2.confirmed_spans, r2.ended_spans) == (0, 3, 0)
    assert (await session.execute(text("SELECT count(*) FROM availability.observations"))).scalar() == n1
    assert (await session.execute(text("SELECT count(*) FROM catalog.media_titles"))).scalar() == 1
    latest = (
        await session.execute(text("SELECT min(last_confirmed_at) FROM availability.observations"))
    ).scalar()
    assert latest == T0 + timedelta(hours=5)


async def test_removed_provider_ends_span_and_return_is_a_known_arrival(session):
    src, amap = await setup(session)
    full = details(with_region(inception(), **IN_ALL))
    r = await ingest_title(session, "movie", full, source_id=src, alias_map=amap, now=T0)
    gone = details(
        with_region(inception(), flatrate=[(119, "Amazon Prime Video")], ads=[(2336, "JioHotstar")])
    )
    r2 = await ingest_title(session, "movie", gone, source_id=src, alias_map=amap, now=T0 + timedelta(days=1))
    assert r2.ended_spans == 1
    ended = (
        (
            await session.execute(
                text("SELECT state FROM availability.observations WHERE ended_at IS NOT NULL")
            )
        )
        .scalars()
        .all()
    )
    assert ended == ["REMOVED"]
    r3 = await ingest_title(session, "movie", full, source_id=src, alias_map=amap, now=T0 + timedelta(days=2))
    await session.commit()
    assert r3.created_spans == 1
    netflix = [s for s in await open_spans(session, r.title_id) if s[0] == "NETFLIX"]
    assert netflix == [("NETFLIX", "SUBSCRIPTION", True)]  # we had seen the title without it: a real arrival


async def test_partial_response_changes_nothing_and_is_logged_as_failed(session):
    src, amap = await setup(session)
    r = await ingest_title(
        session, "movie", details(with_region(inception(), **IN_ALL)), source_id=src, alias_map=amap, now=T0
    )
    partial = inception()
    del partial["watch/providers"]
    r2 = await ingest_title(
        session, "movie", details(partial), source_id=src, alias_map=amap, now=T0 + timedelta(days=3)
    )
    await session.commit()
    assert r2.partial and (r2.created_spans, r2.ended_spans) == (0, 0)
    assert len(await open_spans(session, r.title_id)) == 3  # unknown is not removed
    assert (
        await session.execute(text("SELECT max(last_confirmed_at) FROM availability.observations"))
    ).scalar() == T0
    log = (
        await session.execute(
            text("SELECT ok, error_code FROM availability.fetch_log ORDER BY id DESC LIMIT 1")
        )
    ).one()
    assert tuple(log) == (False, "PARTIAL_RESPONSE")
    assert (await session.execute(text("SELECT last_ok_at FROM catalog.title_sync"))).scalar() == T0


async def test_failed_fetch_never_refreshes_availability(session):
    src, amap = await setup(session)
    r = await ingest_title(
        session, "movie", details(with_region(inception(), **IN_ALL)), source_id=src, alias_map=amap, now=T0
    )
    await record_fetch(
        session, r.title_id, src, ok=False, error_code="UPSTREAM_UNAVAILABLE", now=T0 + timedelta(days=2)
    )
    await session.commit()
    assert (
        await session.execute(text("SELECT max(last_confirmed_at) FROM availability.observations"))
    ).scalar() == T0
    row = (await session.execute(text("SELECT last_ok_at, fail_count FROM catalog.title_sync"))).one()
    assert tuple(row) == (T0, 1)


async def test_region_missing_from_complete_snapshot_ends_spans(session):
    src, amap = await setup(session)
    await ingest_title(
        session, "movie", details(with_region(inception(), **IN_ALL)), source_id=src, alias_map=amap, now=T0
    )
    raw = inception()
    raw["watch/providers"]["results"] = {"US": {"flatrate": []}}  # complete response, nothing for IN
    r = await ingest_title(
        session, "movie", details(raw), source_id=src, alias_map=amap, now=T0 + timedelta(days=1)
    )
    assert r.ended_spans == 3 and not r.partial


async def test_remake_is_not_merged_and_same_key_duplicate_needs_review(session):
    src, amap = await setup(session)
    a = await ingest_title(
        session,
        "movie",
        details(with_region(inception(), flatrate=[(8, "Netflix")])),
        source_id=src,
        alias_map=amap,
        now=T0,
    )
    remake = inception() | {"id": 9001, "release_date": "1999-05-05"}
    remake["external_ids"] = {"imdb_id": "tt0000001", "wikidata_id": None}
    b = await ingest_title(session, "movie", details(remake), source_id=src, alias_map=amap, now=T0)
    assert b.action is Action.CREATE_VERIFIED and b.title_id != a.title_id  # different year: separate title
    twin = inception() | {"id": 9002}
    twin["external_ids"] = {"imdb_id": "tt0000002", "wikidata_id": None}
    c = await ingest_title(session, "movie", details(twin), source_id=src, alias_map=amap, now=T0)
    await session.commit()
    assert c.action is Action.CREATE_NEEDS_REVIEW
    status = (
        await session.execute(
            text("SELECT identity_status FROM catalog.media_titles WHERE id=:i"), {"i": c.title_id}
        )
    ).scalar()
    assert status == "NEEDS_REVIEW"
    assert (
        await session.execute(
            text("SELECT count(*) FROM ops.audit_events WHERE action='identity_needs_review'")
        )
    ).scalar() == 1


async def test_imdb_collision_is_preserved_as_alias_not_dropped(session):
    src, amap = await setup(session)
    a = await ingest_title(session, "movie", details(inception()), source_id=src, alias_map=amap, now=T0)
    clash = inception() | {"id": 9100, "title": "Unrelated Name", "release_date": "2001-01-01"}
    r = await ingest_title(session, "movie", details(clash), source_id=src, alias_map=amap, now=T0)
    await session.commit()
    assert r.action is Action.CREATE_NEEDS_REVIEW and r.title_id != a.title_id
    n = (
        await session.execute(text("SELECT count(*) FROM catalog.external_id_aliases WHERE namespace='imdb'"))
    ).scalar()
    assert n == 1
