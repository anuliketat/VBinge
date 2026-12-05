from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from vbinge.api.auth import AuthUser, current_profile_id, current_user
from vbinge.db.session import get_session

router = APIRouter(prefix="/api/v1", tags=["profile"])


class ProfileOut(BaseModel):
    profile_id: UUID
    email: str
    region: str
    profile_version: int
    languages: list[str]
    subscriptions: list[str]
    motifs: list[dict[str, object]]
    preference_features: list[dict[str, object]]
    preference_interactions: list[dict[str, object]]
    constraints: list[dict[str, object]]


@router.get("/profile", response_model=ProfileOut)
async def get_profile(
    user: Annotated[AuthUser, Depends(current_user)],
    profile_id: Annotated[UUID, Depends(current_profile_id)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ProfileOut:
    row = (
        await session.execute(
            text("SELECT region, current_profile_version, languages FROM taste.user_profiles WHERE id = :p"),
            {"p": profile_id},
        )
    ).one()
    subs = (
        (
            await session.execute(
                text(
                    "SELECT p.provider_key FROM availability.user_subscriptions s "
                    "JOIN availability.providers p ON p.id = s.provider_id WHERE s.profile_id = :p "
                    "ORDER BY p.provider_key"
                ),
                {"p": profile_id},
            )
        )
        .scalars()
        .all()
    )
    return ProfileOut(
        profile_id=profile_id,
        email=user.email,
        region=row[0],
        profile_version=row[1],
        languages=list(row[2]),
        subscriptions=list(subs),
        motifs=[],
        preference_features=[],
        preference_interactions=[],
        constraints=[],
    )
