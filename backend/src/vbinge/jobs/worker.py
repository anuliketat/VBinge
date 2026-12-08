"""Worker loop: one coroutine per concurrency slot per queue (bulkheads). Failures are classified by error
type: CredentialInvalid and other non-retryable errors go straight to the dead-letter table."""

from __future__ import annotations

import asyncio
import logging

from sqlalchemy import text

from vbinge.adapters.errors import CredentialInvalid, SourceError
from vbinge.jobs import queue
from vbinge.jobs.handlers import HANDLERS, JobContext

log = logging.getLogger(__name__)


async def flush_usage(ctx: JobContext) -> None:
    """Move the in-memory request counters of the TMDB client into ops.api_usage (daily row)."""
    usage = getattr(getattr(ctx.tmdb, "client", None), "usage", None)
    if usage is None or not (usage.requests or usage.errors or usage.rate_limited):
        return
    req, err, rl = usage.requests, usage.errors, usage.rate_limited
    usage.requests = usage.errors = usage.rate_limited = 0
    async with ctx.sessionmaker() as s:
        await s.execute(
            text(
                "INSERT INTO ops.api_usage (source_key, requests, errors, rate_limited) VALUES ('tmdb',:a,:b,:c) "
                "ON CONFLICT (source_key, usage_date) DO UPDATE SET requests = ops.api_usage.requests + :a, "
                "errors = ops.api_usage.errors + :b, rate_limited = ops.api_usage.rate_limited + :c"
            ),
            {"a": req, "b": err, "c": rl},
        )
        await s.commit()


async def run_job(ctx: JobContext, job: queue.Job) -> str:
    try:
        return await _run_job(ctx, job)
    finally:
        await flush_usage(ctx)


async def _run_job(ctx: JobContext, job: queue.Job) -> str:
    handler = HANDLERS.get(job.job_type)
    async with ctx.sessionmaker() as s:
        if handler is None:
            await queue.fail(s, job, "UNKNOWN_JOB_TYPE", job.job_type, retryable=False)
            await s.commit()
            return "DEAD"
    try:
        counts = await handler(ctx, job.payload)
    except CredentialInvalid as exc:
        async with ctx.sessionmaker() as s:
            await s.execute(
                text("UPDATE evidence.sources SET status='CREDENTIAL_INVALID' WHERE key=:k"),
                {"k": exc.source or "tmdb"},
            )
            state = await queue.fail(s, job, exc.code, str(exc), retryable=False)
            await s.commit()
        return state
    except SourceError as exc:
        async with ctx.sessionmaker() as s:
            state = await queue.fail(s, job, exc.code, str(exc), retryable=exc.retryable)
            await s.commit()
        return state
    except Exception as exc:  # noqa: BLE001 - unknown errors retry, then dead-letter
        log.exception("job crashed", extra={"job_id": str(job.id), "job_type": job.job_type})
        async with ctx.sessionmaker() as s:
            state = await queue.fail(s, job, "UNEXPECTED_ERROR", f"{type(exc).__name__}: {exc}")
            await s.commit()
        return state
    async with ctx.sessionmaker() as s:
        await queue.succeed(s, job, counts)
        await s.commit()
    return "SUCCEEDED"


async def drain_once(ctx: JobContext, queue_name: str) -> str | None:
    """Take and run one job from the queue. Returns its final state, or None when the queue is empty."""
    async with ctx.sessionmaker() as s:
        job = await queue.dequeue(s, queue_name)
        await s.commit()
    return None if job is None else await run_job(ctx, job)


async def worker_slot(ctx: JobContext, queue_name: str, stop: asyncio.Event, idle_s: float = 2.0) -> None:
    while not stop.is_set():
        try:
            state = await drain_once(ctx, queue_name)
        except Exception:  # noqa: BLE001 - database blip: back off, keep the worker alive
            log.exception("worker slot error", extra={"queue": queue_name})
            state = None
        if state is None:
            try:
                await asyncio.wait_for(stop.wait(), timeout=idle_s)
            except TimeoutError:
                pass


async def run_worker(ctx: JobContext, stop: asyncio.Event) -> None:
    async with ctx.sessionmaker() as s:
        n = await queue.requeue_stuck(s)
        await s.commit()
    if n:
        log.warning("requeued stuck jobs", extra={"count": n})
    slots = [
        asyncio.create_task(worker_slot(ctx, q, stop)) for q, c in queue.CONCURRENCY.items() for _ in range(c)
    ]
    await stop.wait()
    await asyncio.gather(*slots, return_exceptions=True)
