from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from vbinge.api.auth import AuthUser, current_profile_id, current_user
from vbinge.api.errors import ApiError
from vbinge.api.idempotency import MutationKey, run_idempotent
from vbinge.db.session import get_session
from vbinge.jobs.queue import enqueue
from vbinge.settings import get_config

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])

# Only these can be started by hand; each is idempotent per request key.
ALLOWED_JOBS: dict[str, str] = {
    "provider_registry_sync": "catalog",
    "catalog_bootstrap": "catalog",
    "availability_refresh": "availability",
    "catalog_delta_sync": "catalog",
    "availability_reconcile": "availability",
    "storage_budget_check": "catalog",
}


class JobIn(BaseModel):
    job_type: str
    payload: dict[str, Any] = Field(default_factory=dict)


@router.post("/jobs")
async def create_job(
    body: JobIn,
    request: Request,
    key: MutationKey,
    _user: Annotated[AuthUser, Depends(current_user)],
    profile_id: Annotated[UUID, Depends(current_profile_id)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Any:
    queue = ALLOWED_JOBS.get(body.job_type)
    if queue is None:
        raise ApiError("VALIDATION_ERROR", "Job type is not allowed.", 422)

    async def handler() -> tuple[int, dict[str, Any]]:
        job_id = await enqueue(session, queue, body.job_type, f"manual:{key}", body.payload, priority=1)
        await session.execute(
            text("INSERT INTO ops.audit_events (actor, action, target) VALUES ('admin','job_enqueued',:t)"),
            {"t": body.job_type},
        )
        return 202, {"job_id": str(job_id) if job_id else None, "job_type": body.job_type}

    return (
        await run_idempotent(
            session, profile_id, key, request.method, request.url.path, body.model_dump(), handler
        )
    )[1]


@router.get("/jobs/{job_id}")
async def get_job(
    job_id: UUID,
    _user: Annotated[AuthUser, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict[str, Any]:
    """Status only: no payload, no error text beyond the code."""
    row = (
        await session.execute(
            text(
                "SELECT id::text, queue, job_type, state, attempts, max_attempts, error_code, output_counts, "
                "created_at, finished_at FROM ops.jobs WHERE id = :i"
            ),
            {"i": job_id},
        )
    ).first()
    if row is None:
        raise ApiError("NOT_FOUND", "Job not found.", 404)
    keys = ["id", "queue", "job_type", "state", "attempts", "max_attempts", "error_code", "output_counts", "created_at", "finished_at"]  # fmt: skip
    return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in zip(keys, row, strict=True)}


@router.get("/status")
async def status(
    _user: Annotated[AuthUser, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict[str, Any]:
    async def rows(sql: str) -> list[dict[str, Any]]:
        res = await session.execute(text(sql))
        return [
            {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r._mapping.items()}
            for r in res.all()
        ]

    jobs = await rows("SELECT queue, state, count(*)::int AS n FROM ops.jobs GROUP BY 1, 2 ORDER BY 1, 2")
    dead = await rows(
        "SELECT j.id::text AS job_id, j.job_type, d.error_code, d.created_at, d.replayed_at FROM ops.dead_letters d "
        "JOIN ops.jobs j ON j.id = d.job_id ORDER BY d.created_at DESC LIMIT 20"
    )
    usage = await rows(
        "SELECT source_key, usage_date, requests, errors, rate_limited FROM ops.api_usage "
        "ORDER BY usage_date DESC LIMIT 14"
    )
    db_mb = (
        await session.execute(text("SELECT pg_database_size(current_database()) / 1048576.0"))
    ).scalar_one()
    paused = (
        await session.execute(text("SELECT enabled FROM ops.feature_flags WHERE key = 'ingestion_paused'"))
    ).scalar()
    cfg = get_config().sources.sources
    sources = [
        {"key": k, "enabled": v.enabled, "reviewed": v.reviewed_by is not None}
        for k, v in sorted(cfg.items())
    ]
    counts = await rows(
        "SELECT (SELECT count(*) FROM catalog.media_titles)::int AS titles, "
        "(SELECT count(*) FROM availability.observations WHERE ended_at IS NULL)::int AS open_spans"
    )
    return {
        "jobs": jobs,
        "dead_letters": dead,
        "api_usage": usage,
        "sources": sources,
        "storage": {
            "db_mb": round(float(db_mb), 1),
            "warn_mb": 350,
            "stop_mb": 450,
            "ingestion_paused": bool(paused),
        },
        "catalog": counts[0],
    }
