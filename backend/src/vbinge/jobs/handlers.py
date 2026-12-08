"""Job handlers. Each takes a JobContext and the job payload and returns output counts.
Handlers raise SourceError subclasses; the runner maps them to retry / dead-letter decisions."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from vbinge.adapters.errors import NotFound
from vbinge.adapters.tmdb import MediaType, TmdbAdapter
from vbinge.availability.registry import fetch_in_providers, match_providers, persist_matches
from vbinge.catalog.ingest import ensure_source, ingest_title, load_alias_map, record_fetch
from vbinge.jobs.queue import enqueue
from vbinge.settings import get_config

log = logging.getLogger(__name__)
MEDIA: tuple[MediaType, ...] = ("movie", "tv")
MONETIZATION = ("flatrate", "free", "ads")  # rent/buy are never discovered (not default-eligible)
WARN_MB, STOP_MB, RESUME_MB = 350, 450, 400
FETCH_WINDOW_HOURS = 6
PAUSE_FLAG = "ingestion_paused"


@dataclass
class JobContext:
    sessionmaker: async_sessionmaker[AsyncSession]
    tmdb: TmdbAdapter
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))


Handler = Callable[[JobContext, dict[str, Any]], Awaitable[dict[str, Any]]]


def fetch_key(media: str, tmdb_id: int, now: datetime) -> str:
    bucket = int(now.timestamp() // (FETCH_WINDOW_HOURS * 3600))
    return f"{media}:{tmdb_id}:{bucket}"


async def _flag(session: AsyncSession, key: str) -> bool:
    return bool(
        (
            await session.execute(text("SELECT enabled FROM ops.feature_flags WHERE key=:k"), {"k": key})
        ).scalar()
    )


async def _set_flag(session: AsyncSession, key: str, enabled: bool, why: str) -> None:
    await session.execute(
        text(
            "INSERT INTO ops.feature_flags (key, enabled, description) VALUES (:k,:e,:d) "
            "ON CONFLICT (key) DO UPDATE SET enabled=:e, description=:d"
        ),
        {"k": key, "e": enabled, "d": why},
    )


async def provider_registry_sync(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    cfg = get_config().providers_in
    matches = match_providers(cfg, await fetch_in_providers(ctx.tmdb, cfg.region))
    async with ctx.sessionmaker() as s:
        report = await persist_matches(s, matches)
    return {
        "created": len(report.created),
        "conflicts": len(report.conflicts),
        "flagged": len(report.flagged),
    }


async def catalog_bootstrap(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    """Fan out page-1 discover jobs for every mapped TMDB provider x media x monetization type."""
    max_pages = int(payload.get("max_pages", 10))
    day = ctx.clock().date().isoformat()
    n = 0
    async with ctx.sessionmaker() as s:
        alias_map = await load_alias_map(s)
        for vendor_id in sorted(alias_map):
            for media in MEDIA:
                for mon in MONETIZATION:
                    job = await enqueue(
                        s,
                        "catalog",
                        "catalog_discover_page",
                        f"{media}:{vendor_id}:{mon}:1:{day}:{max_pages}",
                        {
                            "media": media,
                            "vendor_id": vendor_id,
                            "monetization": mon,
                            "page": 1,
                            "max_pages": max_pages,
                        },
                        priority=6,
                    )
                    n += job is not None
        await s.commit()
    return {"page_jobs": n, "providers": len(alias_map)}


async def catalog_discover_page(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    media: MediaType = payload["media"]
    page_no = int(payload["page"])
    page = await ctx.tmdb.discover(
        media, provider_ids=[int(payload["vendor_id"])], monetization=payload["monetization"], page=page_no
    )
    now = ctx.clock()
    fresh_cut = now - timedelta(hours=FETCH_WINDOW_HOURS)
    queued = skipped = 0
    async with ctx.sessionmaker() as s:
        paused = await _flag(s, PAUSE_FLAG)
        for item in page.results:
            row = (
                await s.execute(
                    text(
                        "SELECT t.last_ok_at FROM catalog.media_external_ids e "
                        "LEFT JOIN catalog.title_sync t ON t.media_title_id = e.media_title_id "
                        "WHERE e.namespace = :n AND e.external_id = :e"
                    ),
                    {"n": f"tmdb_{media}", "e": str(item.id)},
                )
            ).first()
            known = row is not None
            last_ok = row[0] if row is not None else None
            if (known and last_ok is not None and last_ok > fresh_cut) or (paused and not known):
                skipped += 1
                continue
            job = await enqueue(
                s,
                "catalog",
                "catalog_fetch_title",
                fetch_key(media, item.id, now),
                {"media": media, "tmdb_id": item.id},
                priority=5,
            )
            queued += job is not None
        last = min(page.total_pages, 500, int(payload["max_pages"]))
        if page_no < last:
            nxt = {**payload, "page": page_no + 1}
            await enqueue(
                s,
                "catalog",
                "catalog_discover_page",
                f"{media}:{payload['vendor_id']}:{payload['monetization']}:{page_no + 1}:{now.date()}:{payload['max_pages']}",
                nxt,
                priority=6,
            )
        await s.commit()
    return {"queued": queued, "skipped": skipped, "page": page_no, "total_pages": page.total_pages}


async def catalog_fetch_title(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    media: MediaType = payload["media"]
    tmdb_id = int(payload["tmdb_id"])
    now = ctx.clock()
    async with ctx.sessionmaker() as s:
        known = (
            await s.execute(
                text(
                    "SELECT media_title_id FROM catalog.media_external_ids WHERE namespace=:n AND external_id=:e"
                ),
                {"n": f"tmdb_{media}", "e": str(tmdb_id)},
            )
        ).scalar()
        if not known and await _flag(s, PAUSE_FLAG):
            return {"skipped": "ingestion_paused"}
        source_id = await ensure_source(s, "tmdb")
        try:
            details = await ctx.tmdb.details(media, tmdb_id)
        except NotFound:
            if known:
                await record_fetch(s, UUID(str(known)), source_id, ok=False, error_code="NOT_FOUND", now=now)
                await s.commit()
            return {"gone": 1}
        alias_map = await load_alias_map(s)
        res = await ingest_title(s, media, details, source_id=source_id, alias_map=alias_map, now=now)
        await s.commit()
    return {
        "action": str(res.action),
        "created": res.created_spans,
        "confirmed": res.confirmed_spans,
        "ended": res.ended_spans,
        "partial": res.partial,
    }


async def _enqueue_fetches(s: AsyncSession, rows: list[Any], now: datetime, priority: int) -> int:
    n = 0
    for namespace, external_id in rows:
        media = namespace.removeprefix("tmdb_")
        job = await enqueue(
            s,
            "availability",
            "catalog_fetch_title",
            fetch_key(media, int(external_id), now),
            {"media": media, "tmdb_id": int(external_id)},
            priority=priority,
        )
        n += job is not None
    return n


async def availability_refresh(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    """Refresh titles whose last good snapshot is older than the tier interval (hot 12h, warm 48h)."""
    tier = payload.get("tier", "hot")
    cfg = get_config().scoring.availability
    hours = cfg.hot_refresh_hours if tier == "hot" else cfg.warm_refresh_hours
    limit = int(payload.get("limit", 500))
    now = ctx.clock()
    async with ctx.sessionmaker() as s:
        await s.execute(
            text(
                "UPDATE catalog.title_sync ts SET tier = CASE WHEN EXISTS ("
                " SELECT 1 FROM availability.observations o JOIN availability.user_subscriptions us "
                "  ON us.provider_id = o.provider_id WHERE o.media_title_id = ts.media_title_id "
                "  AND o.ended_at IS NULL) OR EXISTS ("
                " SELECT 1 FROM taste.user_watch_states w WHERE w.media_title_id = ts.media_title_id "
                "  AND w.state IN ('WATCH_LATER','WATCHING')) THEN 'hot' ELSE 'warm' END"
            )
        )
        rows = (
            await s.execute(
                text(
                    "SELECT e.namespace, e.external_id FROM catalog.title_sync s "
                    "JOIN catalog.media_external_ids e ON e.media_title_id = s.media_title_id "
                    " AND e.namespace IN ('tmdb_movie','tmdb_tv') "
                    "WHERE s.tier = :tier AND (s.last_ok_at IS NULL OR s.last_ok_at < :cut) "
                    "ORDER BY s.last_ok_at NULLS FIRST LIMIT :lim"
                ),
                {"tier": tier, "cut": now - timedelta(hours=hours), "lim": limit},
            )
        ).all()
        n = await _enqueue_fetches(s, list(rows), now, 3 if tier == "hot" else 6)
        await s.commit()
    return {"tier": tier, "due": len(rows), "queued": n}


async def catalog_delta_sync(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    """Re-fetch catalogue titles that TMDB reports as changed, and look for new arrivals."""
    now = ctx.clock()
    end = now.date()
    queued = 0
    async with ctx.sessionmaker() as s:
        for media in MEDIA:
            name = f"changes_{media}"
            cur = (
                await s.execute(
                    text(
                        "SELECT cursor_value FROM ops.provider_cursors WHERE source_key='tmdb' AND cursor_name=:n"
                    ),
                    {"n": name},
                )
            ).scalar()
            start = max(date.fromisoformat(cur) if cur else end - timedelta(days=1), end - timedelta(days=13))
            page = 1
            while page <= 20:
                ch = await ctx.tmdb.changes(
                    media, start_date=start.isoformat(), end_date=end.isoformat(), page=page
                )
                ids = [str(i.id) for i in ch.results]
                if ids:
                    rows = (
                        await s.execute(
                            text(
                                "SELECT namespace, external_id FROM catalog.media_external_ids "
                                "WHERE namespace=:n AND external_id = ANY(:ids)"
                            ),
                            {"n": f"tmdb_{media}", "ids": ids},
                        )
                    ).all()
                    queued += await _enqueue_fetches(s, list(rows), now, 4)
                if page >= ch.total_pages:
                    break
                page += 1
            await s.execute(
                text(
                    "INSERT INTO ops.provider_cursors (source_key, cursor_name, cursor_value) "
                    "VALUES ('tmdb', :n, :v) ON CONFLICT (source_key, cursor_name) "
                    "DO UPDATE SET cursor_value=:v, updated_at=now()"
                ),
                {"n": name, "v": end.isoformat()},
            )
        await enqueue(
            s, "catalog", "catalog_bootstrap", f"delta-discover:{end}", {"max_pages": 3}, priority=7
        )
        await s.commit()
    return {"changed_queued": queued}


async def availability_reconcile(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    """Weekly: re-fetch titles whose open spans have not been confirmed for 7 days; trim the 30-day fetch log."""
    now = ctx.clock()
    async with ctx.sessionmaker() as s:
        rows = (
            await s.execute(
                text(
                    "SELECT DISTINCT e.namespace, e.external_id FROM availability.observations o "
                    "JOIN catalog.media_external_ids e ON e.media_title_id = o.media_title_id "
                    " AND e.namespace IN ('tmdb_movie','tmdb_tv') "
                    "WHERE o.ended_at IS NULL AND o.last_confirmed_at < :cut LIMIT 1000"
                ),
                {"cut": now - timedelta(days=7)},
            )
        ).all()
        n = await _enqueue_fetches(s, list(rows), now, 2)
        deleted = (
            await s.execute(
                text(
                    "DELETE FROM availability.fetch_log WHERE fetched_at < now() - interval '30 days' RETURNING 1"
                )
            )
        ).all()
        await s.commit()
    return {"stale_titles": len(rows), "queued": n, "fetch_log_deleted": len(deleted)}


async def storage_budget_check(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    """Warn at 350 MB; pause new-title ingestion at 450 MB; resume below 400 MB (free tier is 500 MB)."""
    async with ctx.sessionmaker() as s:
        mb = float(
            (await s.execute(text("SELECT pg_database_size(current_database())/1048576.0"))).scalar_one()
        )
        paused = await _flag(s, PAUSE_FLAG)
        action = "ok"
        if mb >= STOP_MB and not paused:
            await _set_flag(s, PAUSE_FLAG, True, f"db {mb:.0f} MB >= {STOP_MB} MB")
            action = "paused"
        elif paused and mb < RESUME_MB:
            await _set_flag(s, PAUSE_FLAG, False, f"db {mb:.0f} MB < {RESUME_MB} MB")
            action = "resumed"
        elif mb >= WARN_MB:
            action = "warn"
        if action != "ok":
            await s.execute(
                text(
                    "INSERT INTO ops.audit_events (actor, action, target, detail) VALUES "
                    "('system','storage_budget', 'database', CAST(:d AS jsonb))"
                ),
                {"d": f'{{"mb": {mb:.1f}, "action": "{action}"}}'},
            )
        await s.commit()
    return {"mb": round(mb, 1), "action": action}


async def catalog_search_ingest(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    """A user search found few local titles: look the query up on TMDB and queue the top matches."""
    query = str(payload["query"])[:100]
    now = ctx.clock()
    queued = 0
    async with ctx.sessionmaker() as s:
        if await _flag(s, PAUSE_FLAG):
            return {"skipped": "ingestion_paused"}
        for media in MEDIA:
            page = await ctx.tmdb.search(media, query)
            for item in page.results[:5]:
                job = await enqueue(
                    s,
                    "catalog",
                    "catalog_fetch_title",
                    fetch_key(media, item.id, now),
                    {"media": media, "tmdb_id": item.id},
                    priority=2,
                )
                queued += job is not None
        await s.commit()
    return {"queued": queued}


HANDLERS: dict[str, Handler] = {
    "provider_registry_sync": provider_registry_sync,
    "catalog_bootstrap": catalog_bootstrap,
    "catalog_discover_page": catalog_discover_page,
    "catalog_fetch_title": catalog_fetch_title,
    "availability_refresh": availability_refresh,
    "catalog_delta_sync": catalog_delta_sync,
    "availability_reconcile": availability_reconcile,
    "storage_budget_check": storage_budget_check,
    "catalog_search_ingest": catalog_search_ingest,
}
