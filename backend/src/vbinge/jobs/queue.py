"""Postgres job queue (spec 2.4): at-least-once delivery via FOR UPDATE SKIP LOCKED, idempotent enqueue,
bounded attempts with exponential backoff, dead letters with attempt history, replay.

All timestamps use the database clock so workers on different machines cannot skew the schedule."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

QUEUES = ("catalog", "availability", "signals", "analysis", "reco")
CONCURRENCY = {"catalog": 2, "availability": 3, "signals": 1, "analysis": 1, "reco": 1}  # bulkheads
PIPELINE_VERSION = "m3.1"
MAX_BACKOFF_S = 3600


@dataclass(frozen=True)
class Job:
    id: UUID
    queue: str
    job_type: str
    payload: dict[str, Any]
    attempts: int
    max_attempts: int


def backoff_seconds(attempt: int) -> int:
    """30s, 60s, 120s ... capped at one hour."""
    return int(min(30 * 2 ** max(attempt - 1, 0), MAX_BACKOFF_S))


async def enqueue(
    session: AsyncSession,
    queue: str,
    job_type: str,
    idempotency_key: str,
    payload: dict[str, Any] | None = None,
    *,
    priority: int = 5,
    delay_s: int = 0,
    max_attempts: int = 5,
) -> UUID | None:
    """Returns the new job id, or None when (job_type, idempotency_key) already exists (duplicate delivery)."""
    if queue not in QUEUES:
        raise ValueError(f"unknown queue {queue!r}")
    row = await session.execute(
        text(
            "INSERT INTO ops.jobs (queue, job_type, idempotency_key, payload, priority, run_after, max_attempts) "
            "VALUES (:q,:t,:k,CAST(:p AS jsonb),:pr, now() + make_interval(secs => :d), :m) "
            "ON CONFLICT (job_type, idempotency_key) DO NOTHING RETURNING id"
        ),
        {
            "q": queue,
            "t": job_type,
            "k": f"{idempotency_key}:{PIPELINE_VERSION}",
            "p": json.dumps(payload or {}),
            "pr": priority,
            "d": delay_s,
            "m": max_attempts,
        },
    )
    found = row.scalar()
    return UUID(str(found)) if found else None


async def dequeue(session: AsyncSession, queue: str) -> Job | None:
    row = (
        await session.execute(
            text(
                "UPDATE ops.jobs SET state='RUNNING', locked_at=now(), attempts=attempts+1 WHERE id = ("
                " SELECT id FROM ops.jobs WHERE queue=:q AND state='QUEUED' AND run_after <= now() "
                " ORDER BY priority, run_after FOR UPDATE SKIP LOCKED LIMIT 1) "
                "RETURNING id, queue, job_type, payload, attempts, max_attempts"
            ),
            {"q": queue},
        )
    ).first()
    if row is None:
        return None
    await session.execute(
        text("INSERT INTO ops.job_attempts (job_id, attempt) VALUES (:j,:a)"), {"j": row[0], "a": row[4]}
    )
    return Job(UUID(str(row[0])), row[1], row[2], row[3], row[4], row[5])


async def succeed(session: AsyncSession, job: Job, counts: dict[str, Any] | None = None) -> None:
    await session.execute(
        text(
            "UPDATE ops.jobs SET state='SUCCEEDED', finished_at=now(), error_code=NULL, "
            "output_counts=CAST(:c AS jsonb) WHERE id=:id"
        ),
        {"id": job.id, "c": json.dumps(counts or {})},
    )
    await session.execute(
        text("UPDATE ops.job_attempts SET finished_at=now() WHERE job_id=:id AND attempt=:a"),
        {"id": job.id, "a": job.attempts},
    )


async def fail(
    session: AsyncSession, job: Job, error_code: str, summary: str, *, retryable: bool = True
) -> str:
    """Returns the new state: QUEUED (will retry) or DEAD (moved to the dead-letter table)."""
    await session.execute(
        text(
            "UPDATE ops.job_attempts SET finished_at=now(), error_code=:e, error_summary=:s "
            "WHERE job_id=:id AND attempt=:a"
        ),
        {"id": job.id, "a": job.attempts, "e": error_code, "s": summary[:500]},
    )
    if retryable and job.attempts < job.max_attempts:
        await session.execute(
            text(
                "UPDATE ops.jobs SET state='QUEUED', locked_at=NULL, error_code=:e, "
                "run_after = now() + make_interval(secs => :d) WHERE id=:id"
            ),
            {"id": job.id, "e": error_code, "d": backoff_seconds(job.attempts)},
        )
        return "QUEUED"
    await session.execute(
        text("UPDATE ops.jobs SET state='DEAD', finished_at=now(), error_code=:e WHERE id=:id"),
        {"id": job.id, "e": error_code},
    )
    await session.execute(
        text(
            "INSERT INTO ops.dead_letters (job_id, error_code, attempt_history) SELECT :id, :e, "
            "COALESCE(jsonb_agg(jsonb_build_object('attempt', attempt, 'error_code', error_code, "
            "'error_summary', error_summary, 'started_at', started_at) ORDER BY attempt), '[]'::jsonb) "
            "FROM ops.job_attempts WHERE job_id = :id"
        ),
        {"id": job.id, "e": error_code},
    )
    return "DEAD"


async def requeue_stuck(session: AsyncSession, older_than_minutes: int = 15) -> int:
    """Visibility timeout: a worker that died mid-job leaves it RUNNING; give it back (at-least-once)."""
    row = await session.execute(
        text(
            "UPDATE ops.jobs SET state='QUEUED', locked_at=NULL WHERE state='RUNNING' "
            "AND locked_at < now() - make_interval(mins => :m) RETURNING id"
        ),
        {"m": older_than_minutes},
    )
    return len(row.all())


async def replay_dead(session: AsyncSession, job_id: UUID) -> bool:
    """Operator action: put a DEAD job back on the queue with a fresh attempt budget."""
    row = await session.execute(
        text(
            "UPDATE ops.jobs SET state='QUEUED', attempts=0, locked_at=NULL, finished_at=NULL, "
            "run_after=now() WHERE id=:id AND state='DEAD' RETURNING id"
        ),
        {"id": job_id},
    )
    if not row.all():
        return False
    await session.execute(
        text("UPDATE ops.dead_letters SET replayed_at=now() WHERE job_id=:id AND replayed_at IS NULL"),
        {"id": job_id},
    )
    await session.execute(text("DELETE FROM ops.job_attempts WHERE job_id=:id"), {"id": job_id})
    return True
