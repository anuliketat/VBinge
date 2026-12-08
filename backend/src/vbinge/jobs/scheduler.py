"""Scheduler: APScheduler enqueues jobs on intervals. Enqueueing is idempotent per time bucket, so a
second scheduler (or a restart) cannot double-run a window. A Postgres advisory lock allows only one
active scheduler. On start, the current window of every schedule is enqueued once (catch-up)."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker

from vbinge.jobs.queue import enqueue

log = logging.getLogger(__name__)
LOCK_ID = 727_001


@dataclass(frozen=True)
class Schedule:
    name: str
    queue: str
    job_type: str
    every_hours: int
    payload: dict[str, Any]
    priority: int = 5


# release_calendar_sync, quality_refresh and trend_collect are added by the milestones that implement them.
SCHEDULES: tuple[Schedule, ...] = (
    Schedule("provider_registry_sync", "catalog", "provider_registry_sync", 24 * 7, {}, 4),
    Schedule("catalog_delta_sync", "catalog", "catalog_delta_sync", 24, {}, 4),
    Schedule("availability_refresh_hot", "availability", "availability_refresh", 12, {"tier": "hot"}, 3),
    Schedule("availability_refresh_warm", "availability", "availability_refresh", 48, {"tier": "warm"}, 6),
    Schedule("availability_reconcile", "availability", "availability_reconcile", 24 * 7, {}, 2),
    Schedule("storage_budget_check", "catalog", "storage_budget_check", 24, {}, 1),
)


def window_key(s: Schedule, now: datetime) -> str:
    """Same key for every call inside one interval window, a new key for the next window."""
    return f"{s.name}:{int(now.timestamp() // (s.every_hours * 3600))}"


async def enqueue_due(session: AsyncSession, now: datetime) -> int:
    n = 0
    for s in SCHEDULES:
        job = await enqueue(session, s.queue, s.job_type, window_key(s, now), s.payload, priority=s.priority)
        n += job is not None
    await session.commit()
    return n


async def try_acquire_lock(engine: AsyncEngine) -> AsyncConnection | None:
    """Hold a dedicated connection with the advisory lock. Returns the connection, or None if taken."""
    conn = await engine.connect()
    got = (await conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK_ID})).scalar()
    if not got:
        await conn.close()
        return None
    return conn


async def release_lock(conn: AsyncConnection) -> None:
    """Unlock explicitly: closing a pooled connection would keep the session-level lock alive."""
    await conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": LOCK_ID})
    await conn.close()


async def run_scheduler(
    engine: AsyncEngine, sm: async_sessionmaker[AsyncSession], stop: asyncio.Event
) -> bool:
    conn = await try_acquire_lock(engine)
    if conn is None:
        log.warning("another scheduler holds the lock; exiting")
        return False
    try:
        async with sm() as s:
            log.info("catch-up enqueued %d jobs", await enqueue_due(s, datetime.now(UTC)))

        async def tick() -> None:
            async with sm() as s:
                await enqueue_due(s, datetime.now(UTC))

        sched = AsyncIOScheduler()
        # Ticking every hour is enough: enqueue_due is idempotent per window, so only new windows enqueue.
        sched.add_job(tick, IntervalTrigger(hours=1), id="enqueue_due", coalesce=True)
        sched.start()
        await stop.wait()
        sched.shutdown(wait=False)
    finally:
        await release_lock(conn)
    return True
