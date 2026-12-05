import time
import uuid

import httpx
import jwt
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from vbinge.api import auth, idempotency
from vbinge.api.app import create_app
from vbinge.db.session import get_session
from vbinge.settings import Env

from .conftest import sync_url

pytestmark = pytest.mark.integration
SECRET = "test-secret-test-secret-test-secret-1234"
ORIGIN = "http://localhost:3000"


def tok(email: str, sub: str | None = None) -> str:
    return jwt.encode(
        {
            "sub": sub or str(uuid.uuid4()),
            "email": email,
            "aud": "authenticated",
            "iss": "https://p.supabase.co/auth/v1",
            "exp": int(time.time()) + 600,
        },
        SECRET,
        algorithm="HS256",
    )


@pytest.fixture
async def api(migrated_db, monkeypatch):
    env = Env(
        supabase_url="https://p.supabase.co",
        supabase_jwt_secret=SECRET,
        app_origin=ORIGIN,
        auth_allowed_emails="a@x.test,b@x.test",
        _env_file=None,
    )
    monkeypatch.setattr(auth, "get_env", lambda: env)
    monkeypatch.setattr(idempotency, "get_env", lambda: env)
    engine = create_async_engine(sync_url().replace("postgresql://", "postgresql+asyncpg://"))
    maker = async_sessionmaker(engine, expire_on_commit=False)

    async def _session():
        async with maker() as s:
            yield s

    app = create_app()
    app.dependency_overrides[get_session] = _session
    verifier = auth.JwtVerifier(env)
    app.dependency_overrides[auth.get_verifier] = lambda: verifier
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        yield c, maker
    async with maker() as s:
        await s.execute(text("DELETE FROM ops.idempotency_keys"))
        await s.execute(text("DELETE FROM taste.user_profiles"))
        await s.commit()
    await engine.dispose()


async def test_empty_profile_created_on_first_login(api):
    c, _ = api
    r = await c.get("/api/v1/profile", headers={"authorization": f"Bearer {tok('a@x.test')}"})
    assert r.status_code == 200
    body = r.json()
    assert body["profile_version"] == 0 and body["region"] == "IN" and body["subscriptions"] == []
    assert body["motifs"] == [] and body["email"] == "a@x.test"


async def test_same_user_gets_same_profile_and_users_are_isolated(api):
    c, maker = api
    sub_a = str(uuid.uuid4())
    h = lambda t: {"authorization": f"Bearer {t}"}  # noqa: E731
    a1 = (await c.get("/api/v1/profile", headers=h(tok("a@x.test", sub_a)))).json()["profile_id"]
    a2 = (await c.get("/api/v1/profile", headers=h(tok("a@x.test", sub_a)))).json()["profile_id"]
    b = (await c.get("/api/v1/profile", headers=h(tok("b@x.test")))).json()["profile_id"]
    assert a1 == a2 and a1 != b
    # a client-supplied profile_id must be ignored (IDOR): the profile is derived from the token only
    r = await c.get(f"/api/v1/profile?profile_id={b}", headers=h(tok("a@x.test", sub_a)))
    assert r.json()["profile_id"] == a1
    async with maker() as s:
        assert (await s.execute(text("SELECT count(*) FROM taste.user_profiles"))).scalar() == 2


async def test_non_allowlisted_rejected_and_no_profile_created(api):
    c, maker = api
    r = await c.get("/api/v1/profile", headers={"authorization": f"Bearer {tok('evil@x.test')}"})
    assert r.status_code == 403
    async with maker() as s:
        assert (await s.execute(text("SELECT count(*) FROM taste.user_profiles"))).scalar() == 0


async def test_idempotent_replay_and_conflict(api):
    from vbinge.api.idempotency import run_idempotent

    _, maker = api
    calls = []
    async with maker() as s:
        pid = (
            await s.execute(
                text(
                    "INSERT INTO taste.user_profiles (auth_user_id,email) "
                    "VALUES (gen_random_uuid(),'a@x.test') RETURNING id"
                )
            )
        ).scalar()
        await s.commit()

    async def handler():
        calls.append(1)
        return 201, {"ok": len(calls)}

    async def call(body):
        async with maker() as s:
            return await run_idempotent(s, pid, "key-12345678", "POST", "/x", body, handler)

    assert await call({"a": 1}) == (201, {"ok": 1})
    assert await call({"a": 1}) == (201, {"ok": 1})  # replayed, handler not re-run
    assert len(calls) == 1
    from vbinge.api.errors import ApiError

    with pytest.raises(ApiError) as e:
        await call({"a": 2})
    assert e.value.code == "IDEMPOTENCY_KEY_REUSED"
