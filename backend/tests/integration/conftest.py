from __future__ import annotations

import os
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config

BACKEND = Path(__file__).resolve().parents[2]
APP_SCHEMAS = (
    "catalog",
    "availability",
    "evidence",
    "experience",
    "taste",
    "signals",
    "reco",
    "ops",
)


def sync_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL (local test database) not set")
    for p in ("postgresql+asyncpg://", "postgresql+psycopg://"):
        url = url.replace(p, "postgresql://")
    host = url.split("@")[-1]
    if "supabase" in host or "pooler" in host:
        pytest.fail("refusing to run integration tests against Supabase")
    return url


def alembic_cfg() -> Config:
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "migrations"))
    return cfg


@pytest.fixture(scope="session")
def migrated_db() -> str:
    url = sync_url()
    cfg = alembic_cfg()
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    return url


@pytest.fixture
def conn(migrated_db: str):
    with psycopg.connect(migrated_db, autocommit=True) as c:
        yield c


from .m3 import session, sm  # noqa: E402, F401  (shared M3 fixtures)
