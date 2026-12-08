from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from vbinge.catalog.ingest import ingest_title

from .m3 import details, inception, setup, with_region

pytestmark = pytest.mark.integration


async def profile(s, subs):
    pid = (
        await s.execute(
            text(
                "INSERT INTO taste.user_profiles (auth_user_id, email) VALUES (gen_random_uuid(), 'u@example.test') RETURNING id"
            )
        )
    ).scalar_one()
    for key in subs:
        await s.execute(
            text(
                "INSERT INTO availability.user_subscriptions (profile_id, provider_id) "
                "SELECT :p, id FROM availability.providers WHERE provider_key=:k"
            ),
            {"p": pid, "k": key},
        )
    await s.commit()
    return pid


async def eligible(s, pid):
    return (
        await s.execute(text("SELECT count(*) FROM reco.eligible_titles_v WHERE profile_id=:p"), {"p": pid})
    ).scalar()


async def test_default_subscription_includes_free_with_ads(session):
    pid = await profile(session, ["JIOHOTSTAR"])
    src, amap = await setup(session)
    now = datetime.now(UTC)
    await ingest_title(
        session,
        "movie",
        details(with_region(inception(), ads=[(2336, "JioHotstar")])),
        source_id=src,
        alias_map=amap,
        now=now,
    )
    await session.commit()
    assert await eligible(session, pid) == 1


async def test_fresh_subscribed_title_is_eligible_but_stale_rent_unsubscribed_are_not(session):
    pid = await profile(session, ["NETFLIX"])
    src, amap = await setup(session)
    now = datetime.now(UTC)
    raw = with_region(inception(), flatrate=[(8, "Netflix"), (232, "Zee5")], rent=[(350, "Apple TV")])
    r = await ingest_title(session, "movie", details(raw), source_id=src, alias_map=amap, now=now)
    await session.commit()
    assert await eligible(session, pid) == 1  # Netflix only: ZEE5 not subscribed, Apple is rent
    await session.execute(
        text("UPDATE availability.observations SET last_confirmed_at = :t"), {"t": now - timedelta(hours=25)}
    )
    await session.commit()
    assert await eligible(session, pid) == 0  # stale: never claimed as streaming now
    assert r.created_spans == 3


@pytest.mark.parametrize("state", ["COMPLETED", "ABANDONED", "DISLIKED", "HIDDEN"])
async def test_watch_state_exclusions(session, state):
    pid = await profile(session, ["NETFLIX"])
    src, amap = await setup(session)
    r = await ingest_title(
        session,
        "movie",
        details(with_region(inception(), flatrate=[(8, "Netflix")])),
        source_id=src,
        alias_map=amap,
        now=datetime.now(UTC),
    )
    assert await eligible(session, pid) == 1
    await session.execute(
        text("INSERT INTO taste.user_watch_states (profile_id, media_title_id, state) VALUES (:p,:t,:s)"),
        {"p": pid, "t": r.title_id, "s": state},
    )
    await session.commit()
    assert await eligible(session, pid) == 0


async def test_needs_review_titles_are_excluded(session):
    pid = await profile(session, ["NETFLIX"])
    src, amap = await setup(session)
    now = datetime.now(UTC)
    raw = with_region(inception(), flatrate=[(8, "Netflix")])
    await ingest_title(session, "movie", details(raw), source_id=src, alias_map=amap, now=now)
    twin = raw | {"id": 9002, "external_ids": {"imdb_id": "tt0000002", "wikidata_id": None}}
    await ingest_title(session, "movie", details(twin), source_id=src, alias_map=amap, now=now)
    await session.commit()
    assert await eligible(session, pid) == 1  # the verified one only
