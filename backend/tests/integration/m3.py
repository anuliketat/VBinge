"""Shared helpers for M3 integration tests (not collected: no test_ prefix)."""

from __future__ import annotations

import json
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from vbinge.adapters.tmdb import TitleDetails
from vbinge.availability.registry import KeyMatch, persist_matches
from vbinge.catalog.ingest import ensure_source, load_alias_map

FIX = Path(__file__).parents[1] / "fixtures"
T0 = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)

MATCHES = [
    KeyMatch("NETFLIX", "MATCHED", (8,), ("Netflix",)),
    KeyMatch(
        "PRIME_VIDEO",
        "MATCHED",
        (119,),
        ("Amazon Prime Video",),
        variant_ids=(2100,),
        variant_names=("Amazon Prime Video with Ads",),
    ),
    KeyMatch("ZEE5", "MATCHED", (232,), ("Zee5",)),
    KeyMatch("APPLE_TV_PLUS", "MATCHED", (350,), ("Apple TV",)),
    KeyMatch("JIOHOTSTAR", "MATCHED", (2336,), ("JioHotstar",)),
]


def inception() -> dict[str, Any]:
    return json.loads((FIX / "tmdb_movie_27205.json").read_text())


def details(raw: dict[str, Any]) -> TitleDetails:
    return TitleDetails.model_validate(raw)


def with_region(raw: dict[str, Any], **buckets: list[tuple[int, str]]) -> dict[str, Any]:
    out = deepcopy(raw)
    out["watch/providers"]["results"]["IN"] = {
        "link": "https://example.test/watch",
        **{
            b: [{"provider_id": i, "provider_name": n, "display_priority": 1} for i, n in v]
            for b, v in buckets.items()
        },
    }
    return out


def reset(url: str) -> None:
    with psycopg.connect(url, autocommit=True) as c:
        c.execute(
            "TRUNCATE catalog.media_titles, availability.providers, taste.user_profiles, evidence.sources, "
            "ops.jobs, ops.audit_events, ops.feature_flags, ops.provider_cursors, ops.idempotency_keys, ops.model_runs, ops.api_usage CASCADE"
        )


@pytest.fixture
async def sm(migrated_db: str):
    reset(migrated_db)
    eng = create_async_engine(migrated_db.replace("postgresql://", "postgresql+asyncpg://"))
    maker = async_sessionmaker(eng, expire_on_commit=False)
    async with maker() as s:
        await persist_matches(s, MATCHES)
    yield maker
    await eng.dispose()


@pytest.fixture
async def session(sm: async_sessionmaker[AsyncSession]):
    async with sm() as s:
        yield s


async def setup(s: AsyncSession) -> tuple[Any, dict[int, Any]]:
    return await ensure_source(s, "tmdb"), await load_alias_map(s)


async def open_spans(s: AsyncSession, title_id: Any) -> list[tuple[str, str, bool]]:
    rows = await s.execute(
        text(
            "SELECT p.provider_key, o.access_type, o.arrival_known FROM availability.observations o "
            "JOIN availability.providers p ON p.id=o.provider_id WHERE o.media_title_id=:t AND o.ended_at IS NULL "
            "ORDER BY 1,2"
        ),
        {"t": title_id},
    )
    return [(a, b, c) for a, b, c in rows.all()]
