from __future__ import annotations

import hashlib
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from vbinge.api.auth import AuthUser, current_profile_id, current_user
from vbinge.api.errors import ApiError
from vbinge.api.queries import my_provider_keys, summaries_for, summary_json
from vbinge.db.session import get_session
from vbinge.jobs.queue import enqueue
from vbinge.settings import get_config

router = APIRouter(prefix="/api/v1", tags=["titles"])


class TitleCard(BaseModel):
    id: UUID
    title: str
    media_type: str
    year: int | None
    original_language: str | None
    poster_path: str | None
    availability: dict[str, Any]
    watch_state: str | None


class SearchOut(BaseModel):
    query: str
    results: list[TitleCard]
    ingest_queued: bool  # not enough local results: a background lookup was queued


class TitleOut(TitleCard):
    overview: str | None
    status: str | None
    external_links: list[dict[str, str]]
    experience: dict[str, Any]
    quality: dict[str, Any]
    attribution: list[dict[str, str]]
    identity_status: str


def _poster(path: str | None) -> str | None:
    return f"https://image.tmdb.org/t/p/w342{path}" if path else None


async def cards(session: AsyncSession, profile_id: UUID, rows: Sequence[Any]) -> list[TitleCard]:
    ids = [r[0] for r in rows]
    mine = await my_provider_keys(session, profile_id)
    sums = await summaries_for(session, ids, mine)
    states = {
        r[0]: r[1]
        for r in (
            await session.execute(
                text(
                    "SELECT media_title_id, state FROM taste.user_watch_states "
                    "WHERE profile_id = :p AND media_title_id = ANY(:ids)"
                ),
                {"p": profile_id, "ids": ids},
            )
        ).all()
    }
    return [
        TitleCard(
            id=r[0],
            title=r[1],
            media_type=r[2],
            year=r[3].year if r[3] else None,
            original_language=r[4],
            poster_path=_poster(r[5]),
            availability=summary_json(sums[r[0]]),
            watch_state=states.get(r[0]),
        )
        for r in rows
    ]


@router.get("/titles", response_model=SearchOut)
async def search_titles(
    _user: Annotated[AuthUser, Depends(current_user)],
    profile_id: Annotated[UUID, Depends(current_profile_id)],
    session: Annotated[AsyncSession, Depends(get_session)],
    query: Annotated[str, Query(min_length=2, max_length=100)],
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> SearchOut:
    pattern = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    rows = (
        await session.execute(
            text(
                "SELECT id, canonical_title, media_type, release_date, original_language, poster_path "
                "FROM catalog.media_titles WHERE identity_status = 'VERIFIED' "
                "AND (canonical_title ILIKE :q OR original_title ILIKE :q) "
                "ORDER BY (canonical_title ILIKE :prefix) DESC, release_date DESC NULLS LAST LIMIT :lim"
            ),
            {"q": pattern, "prefix": pattern[1:], "lim": limit},
        )
    ).all()
    queued = False
    if len(rows) < 3:
        day = datetime.now(UTC).date().isoformat()
        qhash = hashlib.sha256(query.casefold().encode()).hexdigest()[:16]
        job = await enqueue(
            session, "catalog", "catalog_search_ingest", f"{qhash}:{day}", {"query": query}, priority=2
        )
        await session.commit()
        queued = job is not None
    return SearchOut(query=query, results=await cards(session, profile_id, rows), ingest_queued=queued)


@router.get("/titles/{title_id}", response_model=TitleOut)
async def get_title(
    title_id: UUID,
    _user: Annotated[AuthUser, Depends(current_user)],
    profile_id: Annotated[UUID, Depends(current_profile_id)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> TitleOut:
    row = (
        await session.execute(
            text(
                "SELECT id, canonical_title, media_type, release_date, original_language, poster_path, "
                "overview, status, identity_status FROM catalog.media_titles WHERE id = :i"
            ),
            {"i": title_id},
        )
    ).first()
    if row is None:
        raise ApiError("NOT_FOUND", "Title not found.", 404)
    card = (await cards(session, profile_id, [row[:6]]))[0]
    ext = (
        await session.execute(
            text("SELECT namespace, external_id FROM catalog.media_external_ids WHERE media_title_id = :i"),
            {"i": title_id},
        )
    ).all()
    links: list[dict[str, str]] = []
    for ns, eid in ext:
        if ns == "tmdb_movie":
            links.append({"label": "TMDB", "url": f"https://www.themoviedb.org/movie/{eid}"})
        elif ns == "tmdb_tv":
            links.append({"label": "TMDB", "url": f"https://www.themoviedb.org/tv/{eid}"})
        elif ns == "imdb":
            links.append({"label": "IMDb", "url": f"https://www.imdb.com/title/{eid}/"})
        elif ns == "wikidata":
            links.append({"label": "Wikidata", "url": f"https://www.wikidata.org/wiki/{eid}"})
    tmdb = get_config().sources.sources["tmdb"]
    return TitleOut(
        **card.model_dump(),
        overview=row[6],
        status=row[7],
        identity_status=row[8],
        external_links=links,
        # Filled by later milestones; stated plainly instead of implying coverage that does not exist.
        experience={"coverage": "NONE", "note": "Experience analysis is not available for this title yet."},
        quality={"evidence": [], "note": "Quality evidence is not collected yet."},
        attribution=[{"source": "TMDB / JustWatch", "text": tmdb.attribution_text}],
    )
