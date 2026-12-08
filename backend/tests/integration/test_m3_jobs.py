from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from sqlalchemy import text

from vbinge.adapters.errors import CredentialInvalid
from vbinge.adapters.tmdb import TmdbAdapter
from vbinge.jobs import handlers, queue
from vbinge.jobs.handlers import JobContext
from vbinge.jobs.scheduler import SCHEDULES, enqueue_due, release_lock, try_acquire_lock, window_key
from vbinge.jobs.worker import drain_once, run_job
from vbinge.settings import SourceEntry

from .m3 import inception, with_region

pytestmark = pytest.mark.integration
API = "https://api.themoviedb.org/3"
ENTRY = SourceEntry(
    provider="TMDB", dataset_or_api="x", permitted_purpose="x", commercial_status="x", attribution_text="x",
    cache_retention_rule="x", derivative_data_rights="x", ai_processing_rights="x", deletion_obligations="x",
    rate_limits="x", reviewed_by="t", reviewed_at="2026-12-08", enabled=True,
)  # fmt: skip


@pytest.fixture
def ctx(sm):
    return JobContext(sm, TmdbAdapter("tok", entry=ENTRY), clock=lambda: datetime.now(UTC))


async def state_of(s, job_id):
    return (await s.execute(text("SELECT state, attempts FROM ops.jobs WHERE id=:i"), {"i": job_id})).one()


# ---- queue mechanics -------------------------------------------------------------------------


async def test_enqueue_is_idempotent_per_key(session):
    a = await queue.enqueue(session, "catalog", "t", "k1")
    b = await queue.enqueue(session, "catalog", "t", "k1")
    c = await queue.enqueue(session, "catalog", "t", "k2")
    assert a is not None and b is None and c is not None


async def test_two_workers_never_receive_the_same_job(sm):
    async with sm() as s0:
        await queue.enqueue(s0, "catalog", "t", "only")
        await s0.commit()
    async with sm() as s1, sm() as s2:
        j1 = await queue.dequeue(s1, "catalog")  # lock held: transaction still open
        j2 = await queue.dequeue(s2, "catalog")
        assert j1 is not None and j2 is None
        await s1.commit()


async def test_priority_then_run_after_order_and_delay(session):
    low = await queue.enqueue(session, "catalog", "t", "low", priority=9)
    high = await queue.enqueue(session, "catalog", "t", "high", priority=1)
    await queue.enqueue(session, "catalog", "t", "later", priority=0, delay_s=3600)
    first = await queue.dequeue(session, "catalog")
    second = await queue.dequeue(session, "catalog")
    assert (first.id, second.id) == (high, low)
    assert await queue.dequeue(session, "catalog") is None  # the delayed one is not due


async def test_retry_with_backoff_then_dead_letter_with_history_then_replay(session):
    jid = await queue.enqueue(session, "catalog", "t", "k", max_attempts=2)
    j = await queue.dequeue(session, "catalog")
    assert await queue.fail(session, j, "UPSTREAM_UNAVAILABLE", "boom 1") == "QUEUED"
    assert await queue.dequeue(session, "catalog") is None  # backing off
    await session.execute(text("UPDATE ops.jobs SET run_after=now() WHERE id=:i"), {"i": jid})
    j = await queue.dequeue(session, "catalog")
    assert j.attempts == 2
    assert await queue.fail(session, j, "UPSTREAM_UNAVAILABLE", "boom 2") == "DEAD"
    history = (
        await session.execute(
            text("SELECT attempt_history FROM ops.dead_letters WHERE job_id=:i"), {"i": jid}
        )
    ).scalar()
    assert [h["error_summary"] for h in history] == ["boom 1", "boom 2"]
    assert await queue.replay_dead(session, jid) is True
    assert tuple(await state_of(session, jid)) == ("QUEUED", 0)
    assert (
        await session.execute(text("SELECT replayed_at IS NOT NULL FROM ops.dead_letters"))
    ).scalar() is True
    assert await queue.replay_dead(session, jid) is False  # only DEAD jobs can be replayed


async def test_non_retryable_goes_straight_to_dead(session):
    jid = await queue.enqueue(session, "catalog", "t", "k")
    assert (
        await queue.fail(session, await queue.dequeue(session, "catalog"), "NOT_FOUND", "x", retryable=False)
        == "DEAD"
    )
    assert (await state_of(session, jid))[0] == "DEAD"


async def test_stuck_running_jobs_are_returned_to_the_queue(session):
    jid = await queue.enqueue(session, "catalog", "t", "k")
    await queue.dequeue(session, "catalog")
    await session.execute(
        text("UPDATE ops.jobs SET locked_at = now() - interval '1 hour' WHERE id=:i"), {"i": jid}
    )
    assert await queue.requeue_stuck(session) == 1
    assert (await state_of(session, jid))[0] == "QUEUED"


async def test_unknown_job_type_dies_and_bad_credential_marks_source(sm, ctx, monkeypatch):
    async with sm() as s:
        await queue.enqueue(s, "catalog", "no_such_job", "k")
        await s.commit()
    assert await drain_once(ctx, "catalog") == "DEAD"

    async def boom(c, p):
        raise CredentialInvalid("rejected", source="tmdb")

    monkeypatch.setitem(handlers.HANDLERS, "bad", boom)
    async with sm() as s:
        await s.execute(
            text("INSERT INTO evidence.sources (key, provider, dataset_or_api) VALUES ('tmdb','TMDB','x')")
        )
        await queue.enqueue(s, "catalog", "bad", "k")
        await s.commit()
    assert await drain_once(ctx, "catalog") == "DEAD"
    async with sm() as s:
        assert (
            await s.execute(text("SELECT status FROM evidence.sources WHERE key='tmdb'"))
        ).scalar() == "CREDENTIAL_INVALID"


# ---- handlers --------------------------------------------------------------------------------


@respx.mock
async def test_fetch_title_end_to_end_and_duplicate_delivery_is_a_noop(sm, ctx):
    respx.get(f"{API}/movie/27205").mock(
        return_value=httpx.Response(200, json=with_region(inception(), flatrate=[(8, "Netflix")]))
    )
    async with sm() as s:
        await queue.enqueue(s, "catalog", "catalog_fetch_title", "a", {"media": "movie", "tmdb_id": 27205})
        await queue.enqueue(s, "catalog", "catalog_fetch_title", "b", {"media": "movie", "tmdb_id": 27205})
        await s.commit()
    assert await drain_once(ctx, "catalog") == "SUCCEEDED"
    assert await drain_once(ctx, "catalog") == "SUCCEEDED"  # same work delivered twice
    async with sm() as s:
        assert (await s.execute(text("SELECT count(*) FROM catalog.media_titles"))).scalar() == 1
        assert (await s.execute(text("SELECT count(*) FROM availability.observations"))).scalar() == 1
        counts = (
            await s.execute(text("SELECT output_counts FROM ops.jobs WHERE idempotency_key LIKE 'b:%'"))
        ).scalar()
        assert counts["confirmed"] == 1 and counts["created"] == 0


@respx.mock
async def test_fetch_title_not_found_for_unknown_title_succeeds_quietly(sm, ctx):
    respx.get(f"{API}/tv/1").mock(return_value=httpx.Response(404))
    async with sm() as s:
        await queue.enqueue(s, "catalog", "catalog_fetch_title", "x", {"media": "tv", "tmdb_id": 1})
        await s.commit()
    assert await drain_once(ctx, "catalog") == "SUCCEEDED"


@respx.mock
async def test_discover_page_queues_fetches_skips_fresh_and_chains_next_page(sm, ctx):
    page = {"page": 1, "total_pages": 3, "total_results": 60, "results": [{"id": 27205}, {"id": 5}]}
    respx.get(f"{API}/discover/movie").mock(return_value=httpx.Response(200, json=page))
    respx.get(f"{API}/movie/27205").mock(
        return_value=httpx.Response(200, json=with_region(inception(), flatrate=[(8, "Netflix")]))
    )
    async with sm() as s:  # 27205 is already fresh in the catalogue
        await queue.enqueue(s, "catalog", "catalog_fetch_title", "seed", {"media": "movie", "tmdb_id": 27205})
        await s.commit()
    await drain_once(ctx, "catalog")
    async with sm() as s:
        await queue.enqueue(
            s,
            "catalog",
            "catalog_discover_page",
            "p1",
            {"media": "movie", "vendor_id": 8, "monetization": "flatrate", "page": 1, "max_pages": 2},
        )
        await s.commit()
    assert await drain_once(ctx, "catalog") == "SUCCEEDED"
    async with sm() as s:
        types = (
            await s.execute(
                text("SELECT job_type, payload FROM ops.jobs WHERE state='QUEUED' ORDER BY created_at")
            )
        ).all()
    fetch_ids = [p["tmdb_id"] for t, p in types if t == "catalog_fetch_title"]
    pages = [p["page"] for t, p in types if t == "catalog_discover_page"]
    assert fetch_ids == [5] and pages == [2]  # max_pages=2 caps the chain at page 2


@respx.mock
async def test_discover_page_stops_at_max_pages(sm, ctx):
    respx.get(f"{API}/discover/tv").mock(
        return_value=httpx.Response(200, json={"page": 2, "total_pages": 9, "results": []})
    )
    async with sm() as s:
        await queue.enqueue(
            s,
            "catalog",
            "catalog_discover_page",
            "p2",
            {"media": "tv", "vendor_id": 8, "monetization": "ads", "page": 2, "max_pages": 2},
        )
        await s.commit()
    await drain_once(ctx, "catalog")
    async with sm() as s:
        assert (await s.execute(text("SELECT count(*) FROM ops.jobs WHERE state='QUEUED'"))).scalar() == 0


async def test_bootstrap_fans_out_over_every_mapped_provider(sm, ctx):
    out = await handlers.catalog_bootstrap(ctx, {"max_pages": 2})
    assert out["providers"] == 6  # 5 primary aliases + the Prime ad-tier variant
    assert out["page_jobs"] == 6 * 2 * 3


async def test_storage_budget_pauses_and_resumes_ingestion(sm, ctx, monkeypatch):
    monkeypatch.setattr(handlers, "STOP_MB", 0)
    assert (await handlers.storage_budget_check(ctx, {}))["action"] == "paused"
    async with sm() as s:
        assert await handlers._flag(s, handlers.PAUSE_FLAG) is True
    # paused: a NEW title is skipped
    async with sm() as s:
        await queue.enqueue(s, "catalog", "catalog_fetch_title", "n", {"media": "movie", "tmdb_id": 999})
        await s.commit()
    assert await drain_once(ctx, "catalog") == "SUCCEEDED"
    async with sm() as s:
        assert (await s.execute(text("SELECT count(*) FROM catalog.media_titles"))).scalar() == 0
    monkeypatch.setattr(handlers, "RESUME_MB", 10**9)
    assert (await handlers.storage_budget_check(ctx, {}))["action"] == "resumed"


@respx.mock
async def test_availability_refresh_queues_only_due_titles(sm, ctx):
    respx.get(f"{API}/movie/27205").mock(
        return_value=httpx.Response(200, json=with_region(inception(), flatrate=[(8, "Netflix")]))
    )
    async with sm() as s:
        await queue.enqueue(s, "catalog", "catalog_fetch_title", "seed", {"media": "movie", "tmdb_id": 27205})
        await s.commit()
    await drain_once(ctx, "catalog")
    out = await handlers.availability_refresh(ctx, {"tier": "warm"})
    assert out["due"] == 0  # just fetched
    async with sm() as s:
        await s.execute(text("UPDATE catalog.title_sync SET last_ok_at = now() - interval '60 hours'"))
        await s.commit()
    out = await handlers.availability_refresh(ctx, {"tier": "warm"})
    assert out["due"] == 1 and out["queued"] == 1


async def test_reconcile_trims_old_fetch_log(sm, ctx):
    async with sm() as s:
        sid = (
            await s.execute(
                text(
                    "INSERT INTO evidence.sources (key, provider, dataset_or_api) VALUES ('t','t','t') RETURNING id"
                )
            )
        ).scalar()
        await s.execute(
            text(
                "INSERT INTO availability.fetch_log (fetched_at, media_title_id, source_id, ok) VALUES (now()-interval '40 days', gen_random_uuid(), :s, true)"
            ),
            {"s": sid},
        )
        await s.commit()
    assert (await handlers.availability_reconcile(ctx, {}))["fetch_log_deleted"] == 1


# ---- scheduler -------------------------------------------------------------------------------


async def test_enqueue_due_is_idempotent_within_a_window_and_catches_up_once(session):
    now = datetime(2026, 12, 8, 13, 0, tzinfo=UTC)
    assert await enqueue_due(session, now) == len(SCHEDULES)
    assert await enqueue_due(session, now + timedelta(minutes=30)) == 0  # same windows
    later = await enqueue_due(session, now + timedelta(hours=13))
    assert 0 < later < len(SCHEDULES)  # only the 12h schedule rolled over


def test_window_keys_roll_over_at_interval_boundaries():
    s = next(x for x in SCHEDULES if x.name == "availability_refresh_hot")
    a = datetime(2026, 12, 8, 0, 0, tzinfo=UTC)
    assert window_key(s, a) == window_key(s, a + timedelta(hours=11))
    assert window_key(s, a) != window_key(s, a + timedelta(hours=12))


async def test_only_one_scheduler_holds_the_advisory_lock(sm):
    engine = sm.kw["bind"]
    first = await try_acquire_lock(engine)
    assert first is not None
    assert await try_acquire_lock(engine) is None
    await release_lock(first)
    again = await try_acquire_lock(engine)
    assert again is not None
    await release_lock(again)


async def test_run_job_records_attempt_and_output(sm, ctx):
    async with sm() as s:
        await queue.enqueue(s, "catalog", "storage_budget_check", "k")
        await s.commit()
    assert await drain_once(ctx, "catalog") == "SUCCEEDED"
    async with sm() as s:
        row = (await s.execute(text("SELECT state, output_counts->>'action' FROM ops.jobs"))).one()
        att = (
            await s.execute(text("SELECT count(*) FROM ops.job_attempts WHERE finished_at IS NOT NULL"))
        ).scalar()
    assert tuple(row)[0] == "SUCCEEDED" and att == 1
    assert run_job is not None
