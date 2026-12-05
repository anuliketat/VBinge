"""Async SQLAlchemy engine/session. Backend connects directly (service role), never via PostgREST."""

from __future__ import annotations

from collections.abc import AsyncIterator
from functools import lru_cache

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from vbinge.settings import get_env


def _async_url(url: str) -> str:
    for prefix in ("postgresql+psycopg://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+asyncpg://" + url[len(prefix) :]
    return url


@lru_cache
def get_engine() -> AsyncEngine:
    url = get_env().database_url
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    url = _async_url(url)
    local = any(h in url for h in ("@localhost", "@127.0.0.1"))
    # Supabase session pooler (port 5432) over TLS. Do not use the transaction pooler (6543):
    # it breaks prepared statements.
    connect_args = {} if local else {"ssl": "require"}
    return create_async_engine(
        url, pool_size=5, max_overflow=2, pool_pre_ping=True, connect_args=connect_args
    )


@lru_cache
def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(get_engine(), expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    async with get_sessionmaker()() as session:
        yield session
