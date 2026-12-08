from __future__ import annotations

from functools import lru_cache
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from vbinge.api.auth import AuthUser, current_profile_id, current_user
from vbinge.api.errors import ApiError
from vbinge.api.idempotency import MutationKey, run_idempotent
from vbinge.db.session import get_session, get_sessionmaker
from vbinge.llm_gateway.errors import (
    AllProvidersExhausted,
    CapabilityNotConfigured,
    NoPermittedProvider,
    OutputQuarantined,
)
from vbinge.llm_gateway.gateway import ModelGateway
from vbinge.taste import interview, profile

router = APIRouter(prefix="/api/v1", tags=["taste"])
ANCHOR_TARGET = (8, 12)


@lru_cache
def _gateway() -> ModelGateway:
    return ModelGateway(get_sessionmaker())


def get_gateway() -> ModelGateway:
    return _gateway()


class InteractionIn(BaseModel):
    title_id: UUID
    scope: Literal["WHOLE_TITLE", "SEQUENCE"] | None = None
    text: str = Field(default="", max_length=4000)
    kind: Literal["INTERVIEW", "DEBRIEF"] = "INTERVIEW"
    answer: str | None = Field(default=None, max_length=2000)
    previous_proposal_id: UUID | None = None


class ConfirmIn(BaseModel):
    proposal_id: UUID
    action: Literal["ACCEPT", "EDIT", "REJECT"]
    accepted_motifs: list[int] | None = Field(default=None, max_length=5)
    labels: dict[str, str] | None = None


@router.post("/profile/interactions")
async def post_interaction(
    body: InteractionIn,
    request: Request,
    key: MutationKey,
    _user: Annotated[AuthUser, Depends(current_user)],
    profile_id: Annotated[UUID, Depends(current_profile_id)],
    session: Annotated[AsyncSession, Depends(get_session)],
    gw: Annotated[ModelGateway, Depends(get_gateway)],
) -> Any:
    if body.scope is not None and len(body.text.strip()) < 3:
        raise ApiError("VALIDATION_ERROR", "Tell me a little about what you felt.", 422)

    async def handler() -> tuple[int, dict[str, Any]]:
        try:
            out = await interview.interact(
                session, gw, profile_id, title_id=body.title_id, scope=body.scope, user_text=body.text,
                kind=body.kind, answer=body.answer, previous_proposal=body.previous_proposal_id,
            )  # fmt: skip
        except LookupError:
            raise ApiError("NOT_FOUND", "Title or proposal not found.", 404) from None
        except CapabilityNotConfigured:
            raise ApiError(
                "LLM_NOT_CONFIGURED", "No language model is configured yet (see config/models.yaml).", 503
            ) from None
        except NoPermittedProvider:
            raise ApiError(
                "LLM_NOT_PERMITTED", "No configured provider may receive your notes.", 503
            ) from None
        except AllProvidersExhausted:
            raise ApiError(
                "LLM_BUSY", "Language models are busy or out of budget. Try again later.", 503, True
            ) from None
        except OutputQuarantined:
            raise ApiError(
                "LLM_BAD_OUTPUT", "The model's answer could not be used. Nothing was changed.", 502, True
            ) from None
        return 200, out

    return (
        await run_idempotent(
            session, profile_id, key, request.method, request.url.path, body.model_dump(mode="json"), handler
        )
    )[1]


@router.post("/profile/confirm")
async def confirm(
    body: ConfirmIn,
    request: Request,
    key: MutationKey,
    _user: Annotated[AuthUser, Depends(current_user)],
    profile_id: Annotated[UUID, Depends(current_profile_id)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Any:
    async def handler() -> tuple[int, dict[str, Any]]:
        try:
            out = await profile.resolve_proposal(
                session, profile_id, body.proposal_id, body.action, body.accepted_motifs, body.labels
            )
        except LookupError:
            raise ApiError("NOT_FOUND", "Proposal not found.", 404) from None
        except ValueError:
            raise ApiError("CONFLICT", "That proposal was already resolved.", 409) from None
        return 200, out

    return (
        await run_idempotent(
            session, profile_id, key, request.method, request.url.path, body.model_dump(mode="json"), handler
        )
    )[1]


class AnchorOut(BaseModel):
    title_id: UUID
    title: str
    stance: Literal["POSITIVE", "CONTRAST"]


class AnchorsOut(BaseModel):
    anchors: list[AnchorOut]
    positives: int
    contrasts: int
    target_min: int
    target_max: int
    ready: bool


@router.get("/profile/anchors", response_model=AnchorsOut)
async def anchors(
    _user: Annotated[AuthUser, Depends(current_user)],
    profile_id: Annotated[UUID, Depends(current_profile_id)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> AnchorsOut:
    """Anchor titles = the latest LOVED/LIKED (positive) or NOT_FOR_ME/DISLIKED (contrast) feedback per title."""
    rows = (
        await session.execute(
            text(
                "SELECT DISTINCT ON (f.media_title_id) f.media_title_id, t.canonical_title, f.event_type "
                "FROM taste.user_feedback f JOIN catalog.media_titles t ON t.id=f.media_title_id "
                "WHERE f.profile_id=:p AND f.event_type IN ('LOVED','LIKED','NOT_FOR_ME','DISLIKED') "
                "ORDER BY f.media_title_id, f.created_at DESC"
            ),
            {"p": profile_id},
        )
    ).all()
    items = [
        AnchorOut(title_id=r[0], title=r[1], stance="POSITIVE" if r[2] in ("LOVED", "LIKED") else "CONTRAST")
        for r in rows
    ]
    pos = sum(a.stance == "POSITIVE" for a in items)
    con = len(items) - pos
    return AnchorsOut(
        anchors=items, positives=pos, contrasts=con, target_min=ANCHOR_TARGET[0], target_max=ANCHOR_TARGET[1],
        ready=len(items) >= ANCHOR_TARGET[0] and pos >= 3 and con >= 2,
    )  # fmt: skip
