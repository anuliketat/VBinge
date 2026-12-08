import uuid
from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from vbinge.api import auth, idempotency
from vbinge.api.app import create_app
from vbinge.availability.registry import persist_matches
from vbinge.catalog.ingest import ingest_title
from vbinge.db.session import get_session
from vbinge.settings import Env

from .conftest import sync_url
from .m3 import MATCHES, details, inception, reset, setup, with_region
from .test_api_db import ORIGIN, SECRET, tok

pytestmark = pytest.mark.integration
EMAIL = "a@x.test"


@pytest.fixture
async def app4(migrated_db, monkeypatch):
    reset(migrated_db)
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
    async with maker() as s:
        await persist_matches(s, MATCHES)
        src, amap = await setup(s)
        raw = with_region(inception(), flatrate=[(8, "Netflix")], rent=[(350, "Apple TV")])
        res = await ingest_title(
            s, "movie", details(raw), source_id=src, alias_map=amap, now=datetime.now(UTC)
        )
        await s.commit()
    title_id = str(res.title_id)

    async def _session():
        async with maker() as s:
            yield s

    app = create_app()
    app.dependency_overrides[get_session] = _session
    verifier = auth.JwtVerifier(env)
    app.dependency_overrides[auth.get_verifier] = lambda: verifier
    sub = str(uuid.uuid4())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        yield c, maker, title_id, sub
    await engine.dispose()


def get_h(sub):
    return {"authorization": f"Bearer {tok(EMAIL, sub)}"}


def mut_h(sub, key=None):
    return {**get_h(sub), "origin": ORIGIN, "idempotency-key": key or uuid.uuid4().hex}


async def test_search_shows_availability_and_follows_my_services(app4):
    c, _, tid, sub = app4
    r = (await c.get("/api/v1/titles", params={"query": "Incep"}, headers=get_h(sub))).json()
    assert [x["id"] for x in r["results"]] == [tid] and r["ingest_queued"] is True  # few hits: lookup queued
    av = r["results"][0]["availability"]
    assert av["status"] == "NOT_STREAMING" or av["status"] in {"STREAMING_NOW", "RENT_OR_BUY_ONLY"}
    assert [i["provider_key"] for i in av["items"] if i["counts_as_available"]] == ["NETFLIX"]
    assert not any(i["on_my_services"] for i in av["items"])
    put = await c.put("/api/v1/profile/subscriptions", json={"providers": ["NETFLIX"]}, headers=mut_h(sub))
    assert put.status_code == 200 and put.json()["eligible_titles"] == 1
    r2 = (await c.get("/api/v1/titles", params={"query": "Incep"}, headers=get_h(sub))).json()
    assert any(i["on_my_services"] for i in r2["results"][0]["availability"]["items"])


async def test_search_lookup_job_is_deduplicated(app4):
    c, maker, _, sub = app4
    for _ in range(2):
        await c.get("/api/v1/titles", params={"query": "zzzz nothing"}, headers=get_h(sub))
    async with maker() as s:
        n = (
            await s.execute(text("SELECT count(*) FROM ops.jobs WHERE job_type='catalog_search_ingest'"))
        ).scalar()
    assert n == 1


async def test_subscriptions_reject_unknown_provider_and_need_origin_and_key(app4):
    c, _, _, sub = app4
    bad = await c.put("/api/v1/profile/subscriptions", json={"providers": ["HBO"]}, headers=mut_h(sub))
    assert bad.status_code == 422
    no_origin = await c.put("/api/v1/profile/subscriptions", json={"providers": []}, headers=get_h(sub))
    assert no_origin.status_code == 403
    no_key = await c.put(
        "/api/v1/profile/subscriptions", json={"providers": []}, headers={**get_h(sub), "origin": ORIGIN}
    )
    assert no_key.status_code == 400 and no_key.json()["error"]["code"] == "IDEMPOTENCY_KEY_REQUIRED"


async def test_title_detail_has_links_attribution_and_honest_placeholders(app4):
    c, _, tid, sub = app4
    d = (await c.get(f"/api/v1/titles/{tid}", headers=get_h(sub))).json()
    assert {x["label"] for x in d["external_links"]} >= {"TMDB", "IMDb"}
    assert d["attribution"] and d["experience"]["coverage"] == "NONE" and d["quality"]["evidence"] == []
    missing = await c.get(f"/api/v1/titles/{uuid.uuid4()}", headers=get_h(sub))
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "NOT_FOUND"


async def test_feedback_is_idempotent_and_completed_is_not_liked(app4):
    c, maker, tid, sub = app4
    h = mut_h(sub, "same-key-1234")
    body = {"title_id": tid, "event_type": "COMPLETED"}
    a = await c.post("/api/v1/feedback", json=body, headers=h)
    b = await c.post("/api/v1/feedback", json=body, headers=h)
    assert a.status_code == b.status_code == 200 and a.json() == b.json()
    assert a.json()["watch_state"] == "COMPLETED"
    async with maker() as s:
        assert (await s.execute(text("SELECT count(*) FROM taste.user_feedback"))).scalar() == 1
    d = await c.post("/api/v1/feedback", json={"title_id": tid, "event_type": "DISLIKED"}, headers=mut_h(sub))
    assert d.json()["watch_state"] == "DISLIKED"
    again = await c.post(
        "/api/v1/feedback", json={"title_id": tid, "event_type": "COMPLETED"}, headers=mut_h(sub)
    )
    assert again.json()["watch_state"] == "DISLIKED"  # finishing something you disliked stays negative
    reused = await c.post("/api/v1/feedback", json={**body, "event_type": "LIKED"}, headers=h)
    assert reused.status_code >= 400  # same key, different request


async def test_watchlist_lists_saved_titles(app4):
    c, _, tid, sub = app4
    assert (await c.get("/api/v1/watchlist", headers=get_h(sub))).json()["results"] == []
    await c.post("/api/v1/feedback", json={"title_id": tid, "event_type": "SAVED"}, headers=mut_h(sub))
    wl = (await c.get("/api/v1/watchlist", headers=get_h(sub))).json()["results"]
    assert [x["id"] for x in wl] == [tid] and wl[0]["watch_state"] == "WATCH_LATER"


async def test_constraints_are_user_set_hard_exclusions_only(app4):
    c, _, _, sub = app4
    body = {"languages": ["hi", "en"], "excluded_genres": ["Horror"], "excluded_keywords": []}
    assert (await c.put("/api/v1/profile/constraints", json=body, headers=mut_h(sub))).status_code == 200
    p = (await c.get("/api/v1/profile", headers=get_h(sub))).json()
    assert p["languages"] == ["en", "hi"]
    assert [(x["kind"], x["rule"]) for x in p["constraints"]] == [
        ("HARD", {"exclude": "genre", "value": "Horror"})
    ]
    assert all(x["user_set"] for x in p["constraints"])


async def test_admin_jobs_allowlist_status_and_no_payload_leak(app4):
    c, _, _, sub = app4
    bad = await c.post("/api/v1/admin/jobs", json={"job_type": "drop_everything"}, headers=mut_h(sub))
    assert bad.status_code == 422
    ok = await c.post(
        "/api/v1/admin/jobs",
        json={"job_type": "storage_budget_check", "payload": {"secret": "x"}},
        headers=mut_h(sub),
    )
    assert ok.status_code == 200 and ok.json()["job_id"]
    j = (await c.get(f"/api/v1/admin/jobs/{ok.json()['job_id']}", headers=get_h(sub))).json()
    assert j["state"] == "QUEUED" and "payload" not in j
    st = (await c.get("/api/v1/admin/status", headers=get_h(sub))).json()
    assert {"jobs", "dead_letters", "api_usage", "sources", "storage", "catalog"} <= st.keys()
    assert st["catalog"]["titles"] == 1 and any(s["key"] == "tmdb" and s["enabled"] for s in st["sources"])


async def test_export_then_delete_erases_everything(app4):
    c, maker, tid, sub = app4
    await c.post("/api/v1/feedback", json={"title_id": tid, "event_type": "LIKED"}, headers=mut_h(sub))
    ex = (await c.get("/api/v1/profile/export", headers=get_h(sub))).json()
    assert ex["email"] == EMAIL and ex["feedback"][0]["event_type"] == "LIKED"
    assert (await c.delete("/api/v1/profile", headers=mut_h(sub))).status_code == 200
    async with maker() as s:
        for t in (
            "taste.user_profiles",
            "taste.user_feedback",
            "taste.user_watch_states",
            "ops.idempotency_keys",
        ):
            assert (await s.execute(text(f"SELECT count(*) FROM {t}"))).scalar() == 0
