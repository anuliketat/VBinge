from __future__ import annotations

import json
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
from vbinge.taste.profile import load_snapshot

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
    confirmed_motifs: list[dict[str, object]] = []
    uncertain: list[dict[str, object]] = []
    pending_proposals: list[dict[str, object]] = []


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
    cons = (
        await session.execute(
            text(
                "SELECT id::text AS id, kind, rule, user_set FROM taste.preference_constraints "
                "WHERE profile_id = :p AND (expires_at IS NULL OR expires_at > now()) ORDER BY created_at"
            ),
            {"p": profile_id},
        )
    ).all()
    snap = await load_snapshot(session, profile_id, row[1])
    props = (
        await session.execute(
            text(
                "SELECT id::text, patch, follow_up_question FROM taste.interview_proposals "
                "WHERE profile_id=:p AND state='PENDING' ORDER BY created_at DESC"
            ),
            {"p": profile_id},
        )
    ).all()
    pend = [{"proposal_id": r[0], "follow_up_question": r[2], "motifs": r[1]["motifs"]} for r in props]
    # Hypotheses are the model's guesses: shown as uncertain, never part of the confirmed profile.
    unc = [
        {"statement": h["statement"], "confidence": h["confidence"], "quote": h["user_quote"]}
        for r in props
        for h in r[1]["hypotheses"]
    ]
    return ProfileOut(
        profile_id=profile_id,
        email=user.email,
        region=row[0],
        profile_version=row[1],
        languages=list(row[2]),
        subscriptions=list(subs),
        motifs=snap["motifs"],
        confirmed_motifs=[m for m in snap["motifs"] if m["state"] == "CONFIRMED"],
        uncertain=[m for m in snap["motifs"] if m["state"] == "PROPOSED"] + unc,
        pending_proposals=pend,
        preference_features=[],
        preference_interactions=[],
        constraints=[dict(r._mapping) for r in cons],
    )


PROVIDER_KEYS = ("NETFLIX", "PRIME_VIDEO", "ZEE5", "APPLE_TV_PLUS", "JIOHOTSTAR")


class SubscriptionsIn(BaseModel):
    providers: list[str] = Field(max_length=5)


class SubscriptionsOut(BaseModel):
    subscriptions: list[str]
    eligible_titles: int


class ConstraintsIn(BaseModel):
    languages: list[str] = Field(max_length=20)
    excluded_genres: list[str] = Field(default_factory=list, max_length=30)
    excluded_keywords: list[str] = Field(default_factory=list, max_length=30)


@router.put("/profile/subscriptions", response_model=SubscriptionsOut)
async def put_subscriptions(
    body: SubscriptionsIn,
    request: Request,
    key: MutationKey,
    _user: Annotated[AuthUser, Depends(current_user)],
    profile_id: Annotated[UUID, Depends(current_profile_id)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Any:
    wanted = sorted(set(body.providers))
    bad = [k for k in wanted if k not in PROVIDER_KEYS]
    if bad:
        raise ApiError("VALIDATION_ERROR", f"Unknown provider: {', '.join(bad)}", 422)

    async def handler() -> tuple[int, dict[str, Any]]:
        await session.execute(
            text("DELETE FROM availability.user_subscriptions WHERE profile_id = :p"), {"p": profile_id}
        )
        for k in wanted:
            await session.execute(
                text(
                    "INSERT INTO availability.user_subscriptions (profile_id, provider_id) "
                    "SELECT :p, id FROM availability.providers WHERE provider_key = :k"
                ),
                {"p": profile_id, "k": k},
            )
        n = (
            await session.execute(
                text("SELECT count(*) FROM reco.eligible_titles_v WHERE profile_id = :p"), {"p": profile_id}
            )
        ).scalar_one()
        return 200, {"subscriptions": wanted, "eligible_titles": int(n)}

    return (
        await run_idempotent(
            session, profile_id, key, request.method, request.url.path, body.model_dump(), handler
        )
    )[1]


@router.put("/profile/constraints")
async def put_constraints(
    body: ConstraintsIn,
    request: Request,
    key: MutationKey,
    _user: Annotated[AuthUser, Depends(current_user)],
    profile_id: Annotated[UUID, Depends(current_profile_id)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Any:
    """Languages plus explicit user-set HARD exclusions. Nothing else becomes a hard rule (spec 8.4)."""

    async def handler() -> tuple[int, dict[str, Any]]:
        await session.execute(
            text("UPDATE taste.user_profiles SET languages = :l, updated_at = now() WHERE id = :p"),
            {"l": sorted(set(body.languages)), "p": profile_id},
        )
        await session.execute(
            text(
                "DELETE FROM taste.preference_constraints WHERE profile_id = :p AND user_set AND kind = 'HARD'"
            ),
            {"p": profile_id},
        )
        for kind, values in (("genre", body.excluded_genres), ("keyword", body.excluded_keywords)):
            for v in sorted({x.strip() for x in values if x.strip()}):
                await session.execute(
                    text(
                        "INSERT INTO taste.preference_constraints (profile_id, kind, rule, user_set) "
                        "VALUES (:p, 'HARD', CAST(:r AS jsonb), true)"
                    ),
                    {"p": profile_id, "r": json.dumps({"exclude": kind, "value": v})},
                )
        return 200, {"languages": sorted(set(body.languages)), "excluded_genres": body.excluded_genres,
                     "excluded_keywords": body.excluded_keywords}  # fmt: skip

    return (
        await run_idempotent(
            session, profile_id, key, request.method, request.url.path, body.model_dump(), handler
        )
    )[1]


@router.get("/profile/export")
async def export_profile(
    user: Annotated[AuthUser, Depends(current_user)],
    profile_id: Annotated[UUID, Depends(current_profile_id)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict[str, Any]:
    async def rows(sql: str) -> list[dict[str, Any]]:
        res = await session.execute(text(sql), {"p": profile_id})
        return [json.loads(json.dumps(dict(r._mapping), default=str)) for r in res.all()]

    return {
        "email": user.email,
        "profile": await rows("SELECT region, languages, created_at FROM taste.user_profiles WHERE id = :p"),
        "subscriptions": await rows(
            "SELECT p.provider_key FROM availability.user_subscriptions s "
            "JOIN availability.providers p ON p.id = s.provider_id WHERE s.profile_id = :p"
        ),
        "constraints": await rows(
            "SELECT kind, rule, user_set FROM taste.preference_constraints WHERE profile_id = :p"
        ),
        "watch_states": await rows(
            "SELECT t.canonical_title AS title, w.state, w.engaged, w.updated_at FROM taste.user_watch_states w "
            "JOIN catalog.media_titles t ON t.id = w.media_title_id WHERE w.profile_id = :p"
        ),
        "feedback": await rows(
            "SELECT t.canonical_title AS title, f.event_type, f.rating, f.reason, f.note, f.created_at "
            "FROM taste.user_feedback f JOIN catalog.media_titles t ON t.id = f.media_title_id "
            "WHERE f.profile_id = :p ORDER BY f.created_at"
        ),
    }


@router.delete("/profile")
async def delete_profile(
    request: Request,
    key: MutationKey,
    _user: Annotated[AuthUser, Depends(current_user)],
    profile_id: Annotated[UUID, Depends(current_profile_id)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Any:
    """Erase the user's profile and everything hanging off it (feedback, watch states, constraints)."""

    async def handler() -> tuple[int, dict[str, Any]]:
        await session.execute(text("DELETE FROM taste.user_profiles WHERE id = :p"), {"p": profile_id})
        await session.execute(
            text("INSERT INTO ops.audit_events (actor, action, target) VALUES ('user','profile_deleted',:t)"),
            {"t": str(profile_id)},
        )
        return 200, {"deleted": True}

    status, payload = await run_idempotent(
        session, profile_id, key, request.method, request.url.path, None, handler
    )
    await session.execute(text("DELETE FROM ops.idempotency_keys WHERE profile_id = :p"), {"p": profile_id})
    await session.commit()
    return payload
