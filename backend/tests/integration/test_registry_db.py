import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from vbinge.availability.registry import KeyMatch, persist_matches

pytestmark = pytest.mark.integration


def m(key, vid, name):
    return KeyMatch(key, "MATCHED", (vid,), (name,))


@pytest.fixture
async def session(migrated_db):
    with psycopg.connect(migrated_db, autocommit=True) as c:
        c.execute("TRUNCATE availability.provider_aliases, availability.providers CASCADE")
        c.execute("DELETE FROM ops.audit_events")
    eng = create_async_engine(migrated_db.replace("postgresql://", "postgresql+asyncpg://"))
    async with async_sessionmaker(eng, expire_on_commit=False)() as s:
        yield s
    await eng.dispose()


async def aliases(s):
    rows = await s.execute(
        text(
            "SELECT p.provider_key, a.vendor_provider_id FROM availability.provider_aliases a "
            "JOIN availability.providers p ON p.id=a.provider_id WHERE a.effective_to IS NULL ORDER BY 1"
        )
    )
    return rows.all()


async def test_persist_creates_then_is_idempotent(session):
    ms = [m("NETFLIX", 8, "Netflix"), m("ZEE5", 232, "Zee5")]
    r1 = await persist_matches(session, ms)
    assert r1.ok and len(r1.created) == 2
    r2 = await persist_matches(session, ms)
    assert r2.ok and r2.created == []
    assert await aliases(session) == [("NETFLIX", "8"), ("ZEE5", "232")]


async def test_changed_vendor_id_is_a_conflict_and_never_auto_remapped(session):
    await persist_matches(session, [m("NETFLIX", 8, "Netflix")])
    r = await persist_matches(session, [m("NETFLIX", 999, "Netflix")])
    assert not r.ok and "NETFLIX" in r.conflicts[0]
    assert await aliases(session) == [("NETFLIX", "8")]
    n = (
        await session.execute(
            text("SELECT count(*) FROM ops.audit_events WHERE action LIKE 'provider_registry%'")
        )
    ).scalar()
    assert n == 1


async def test_unmatched_is_flagged_and_writes_no_provider(session):
    r = await persist_matches(
        session, [KeyMatch("ZEE5", "UNMATCHED"), KeyMatch("NETFLIX", "AMBIGUOUS", (1, 2), ("a", "b"))]
    )
    assert not r.ok and len(r.flagged) == 2
    assert await aliases(session) == []
