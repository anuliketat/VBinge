from __future__ import annotations

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from vbinge.api.auth import AuthUser, current_profile_id, current_user
from vbinge.api.errors import ApiError
from vbinge.api.idempotency import MutationKey, run_idempotent
from vbinge.api.routes_titles import TitleCard, cards
from vbinge.db.session import get_session
from vbinge.domain.watch_state import next_state

router = APIRouter(prefix="/api/v1", tags=["feedback"])
EventType = Literal[
    "SAVED", "SKIPPED", "ALREADY_WATCHED", "STARTED", "COMPLETED", "LIKED", "LOVED", "DISLIKED", "NOT_FOR_ME", "HIDDEN"
]  # fmt: skip


class FeedbackIn(BaseModel):
    title_id: UUID
    event_type: EventType
    rating: int | None = Field(default=None, ge=1, le=10)
    reason: str | None = Field(default=None, max_length=500)
    content_unit_id: UUID | None = None
    note: str | None = Field(default=None, max_length=2000)


class FeedbackOut(BaseModel):
    feedback_id: UUID
    title_id: UUID
    event_type: str
    watch_state: str
    engaged: bool


class WatchlistOut(BaseModel):
    results: list[TitleCard]


@router.post("/feedback", response_model=FeedbackOut)
async def post_feedback(
    body: FeedbackIn,
    request: Request,
    key: MutationKey,
    _user: Annotated[AuthUser, Depends(current_user)],
    profile_id: Annotated[UUID, Depends(current_profile_id)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Any:
    async def handler() -> tuple[int, dict[str, Any]]:
        exists = (
            await session.execute(
                text("SELECT 1 FROM catalog.media_titles WHERE id = :t AND identity_status = 'VERIFIED'"),
                {"t": body.title_id},
            )
        ).first()
        if exists is None:
            raise ApiError("NOT_FOUND", "Title not found.", 404)
        cur = (
            await session.execute(
                text(
                    "SELECT state, engaged FROM taste.user_watch_states WHERE profile_id=:p AND media_title_id=:t"
                ),
                {"p": profile_id, "t": body.title_id},
            )
        ).first()
        state, engaged = next_state(cur[0] if cur else None, bool(cur[1]) if cur else False, body.event_type)
        fid = (
            await session.execute(
                text(
                    "INSERT INTO taste.user_feedback (profile_id, media_title_id, event_type, rating, reason, "
                    "content_unit_id, note, idempotency_key) VALUES (:p,:t,:e,:r,:why,:cu,:n,:k) RETURNING id"
                ),
                {
                    "p": profile_id,
                    "t": body.title_id,
                    "e": body.event_type,
                    "r": body.rating,
                    "why": body.reason,
                    "cu": body.content_unit_id,
                    "n": body.note,
                    "k": key,
                },
            )  # fmt: skip
        ).scalar_one()
        await session.execute(
            text(
                "INSERT INTO taste.user_watch_states (profile_id, media_title_id, state, engaged) VALUES (:p,:t,:s,:g) "
                "ON CONFLICT (profile_id, media_title_id) DO UPDATE SET state=:s, engaged=:g, updated_at=now()"
            ),
            {"p": profile_id, "t": body.title_id, "s": state, "g": engaged},
        )
        out = FeedbackOut(
            feedback_id=fid,
            title_id=body.title_id,
            event_type=body.event_type,
            watch_state=state,
            engaged=engaged,
        )
        return 200, out.model_dump(mode="json")

    _, payload = await run_idempotent(
        session, profile_id, key, request.method, request.url.path, body.model_dump(mode="json"), handler
    )
    return payload


@router.get("/watchlist", response_model=WatchlistOut)
async def watchlist(
    _user: Annotated[AuthUser, Depends(current_user)],
    profile_id: Annotated[UUID, Depends(current_profile_id)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> WatchlistOut:
    rows = (
        await session.execute(
            text(
                "SELECT t.id, t.canonical_title, t.media_type, t.release_date, t.original_language, t.poster_path "
                "FROM taste.user_watch_states w JOIN catalog.media_titles t ON t.id = w.media_title_id "
                "WHERE w.profile_id = :p AND w.state IN ('WATCH_LATER','WATCHING') ORDER BY w.updated_at DESC"
            ),
            {"p": profile_id},
        )
    ).all()
    return WatchlistOut(results=await cards(session, profile_id, rows))
