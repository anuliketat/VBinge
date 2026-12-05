"""CSRF origin check + idempotency keys for mutating endpoints (spec 12, 15.1)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from vbinge.api.errors import ApiError
from vbinge.settings import get_env

MUTATING = {"POST", "PUT", "PATCH", "DELETE"}


def require_mutation_guards(request: Request) -> str:
    """Browser-originated mutations must come from the app origin and carry an Idempotency-Key."""
    if request.headers.get("origin") != get_env().app_origin:
        raise ApiError("FORBIDDEN_ORIGIN", "Origin not allowed.", 403)
    key = request.headers.get("idempotency-key", "")
    if not (8 <= len(key) <= 128):
        raise ApiError("IDEMPOTENCY_KEY_REQUIRED", "Idempotency-Key header (8-128 chars) required.", 400)
    return key


MutationKey = Annotated[str, Depends(require_mutation_guards)]


async def run_idempotent(
    session: AsyncSession,
    profile_id: UUID,
    key: str,
    method: str,
    path: str,
    body: Any,
    handler: Callable[[], Awaitable[tuple[int, dict[str, Any]]]],
) -> tuple[int, dict[str, Any]]:
    """Execute `handler` once per (profile_id, key); replay the stored response on retry."""
    req_hash = hashlib.sha256(
        json.dumps([method, path, body], sort_keys=True, default=str).encode()
    ).hexdigest()
    inserted = (
        await session.execute(
            text(
                """INSERT INTO ops.idempotency_keys (profile_id, key, method, path, request_hash)
                   VALUES (:p, :k, :m, :path, :h) ON CONFLICT DO NOTHING RETURNING key"""
            ),
            {"p": profile_id, "k": key, "m": method, "path": path, "h": req_hash},
        )
    ).first()
    if inserted is None:
        row = (
            await session.execute(
                text(
                    "SELECT request_hash, response_status, response_body FROM ops.idempotency_keys "
                    "WHERE profile_id = :p AND key = :k"
                ),
                {"p": profile_id, "k": key},
            )
        ).one()
        await session.rollback()
        if row[0] != req_hash:
            raise ApiError("IDEMPOTENCY_KEY_REUSED", "Idempotency-Key reused with a different request.", 422)
        if row[1] is None:
            raise ApiError("REQUEST_IN_PROGRESS", "A request with this key is still in progress.", 409, True)
        return int(row[1]), dict(row[2])
    status, payload = await handler()
    await session.execute(
        text(
            "UPDATE ops.idempotency_keys SET response_status = :s, response_body = CAST(:b AS jsonb) "
            "WHERE profile_id = :p AND key = :k"
        ),
        {"s": status, "b": json.dumps(payload, default=str), "p": profile_id, "k": key},
    )
    await session.commit()
    return status, payload
