"""Persist a TMDB title: identity resolution, external ids, languages, availability spans, sync state.

Rules (spec 5.2, 6.3, plan M3): exact external id is authoritative; ambiguous identities become NEEDS_REVIEW;
availability uses the span model; only a COMPLETE successful snapshot may confirm or end a span; a failed or
partial fetch never refreshes a timestamp (it is logged only); unknown is never treated as removed.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from vbinge.adapters.tmdb import MediaType, RegionProviders, TitleDetails
from vbinge.availability.rules import BUCKET_TO_ACCESS, arrival_known, plan_spans
from vbinge.catalog.identity import Action, Candidate, Existing, normalize_title, resolve
from vbinge.settings import get_config

REGION = "IN"
MEDIA_TYPE = {"movie": "MOVIE", "tv": "SERIES"}


@dataclass
class IngestResult:
    title_id: UUID
    action: Action
    created_spans: int = 0
    confirmed_spans: int = 0
    ended_spans: int = 0
    partial: bool = False


async def ensure_source(session: AsyncSession, key: str) -> UUID:
    entry = get_config().sources.sources[key]
    row = await session.execute(
        text(
            "INSERT INTO evidence.sources (key, provider, dataset_or_api, enabled, status) "
            "VALUES (:k, :p, :d, :e, :s) "
            "ON CONFLICT (key) DO UPDATE SET enabled = EXCLUDED.enabled, status = EXCLUDED.status, "
            "provider = EXCLUDED.provider, dataset_or_api = EXCLUDED.dataset_or_api RETURNING id"
        ),
        {
            "k": key,
            "p": entry.provider,
            "d": entry.dataset_or_api,
            "e": entry.enabled,
            "s": "ACTIVE" if entry.enabled else "DISABLED",
        },
    )
    return UUID(str(row.scalar_one()))


async def load_alias_map(session: AsyncSession) -> dict[int, UUID]:
    """TMDB provider id -> availability.providers.id for every active alias (primary and variants)."""
    rows = await session.execute(
        text(
            "SELECT vendor_provider_id, provider_id FROM availability.provider_aliases "
            "WHERE vendor = 'tmdb' AND region = :r AND effective_to IS NULL"
        ),
        {"r": REGION},
    )
    return {int(v): UUID(str(p)) for v, p in rows.all()}


def snapshot_keys(region: RegionProviders | None, alias_map: dict[int, UUID]) -> set[tuple[str, str]]:
    """(provider uuid, access_type) for every MAPPED provider listed. Unmapped providers are ignored."""
    out: set[tuple[str, str]] = set()
    if region is None:
        return out
    for bucket, access in BUCKET_TO_ACCESS.items():
        for p in getattr(region, bucket):
            pid = alias_map.get(p.provider_id)
            if pid is not None:
                out.add((str(pid), access))
    return out


def snapshot_hash(keys: set[tuple[str, str]]) -> str:
    return hashlib.sha256(json.dumps(sorted(keys)).encode()).hexdigest()


async def _resolve_identity(
    session: AsyncSession, media: MediaType, d: TitleDetails
) -> tuple[Action, UUID | None, str, bool]:
    ns = f"tmdb_{media}"
    cand = Candidate(
        ns,
        str(d.id),
        MEDIA_TYPE[media],
        d.display_title,
        d.year,
        d.original_language,
        d.external_ids.imdb_id,
        tuple(d.directors),
    )
    ext = (
        await session.execute(
            text(
                "SELECT media_title_id FROM catalog.media_external_ids WHERE namespace = :n AND external_id = :e"
            ),
            {"n": ns, "e": str(d.id)},
        )
    ).scalar()
    by_external = {(ns, str(d.id)): str(ext)} if ext else {}
    imdb_owner = None
    if cand.imdb_id:
        owner = (
            await session.execute(
                text(
                    "SELECT media_title_id FROM catalog.media_external_ids "
                    "WHERE namespace = 'imdb' AND external_id = :e"
                ),
                {"e": cand.imdb_id},
            )
        ).scalar()
        if owner and str(owner) != str(ext):
            imdb_owner = str(owner)
    pool: list[Existing] = []
    if not ext and d.year:
        rows = await session.execute(
            text(
                "SELECT id, canonical_title, original_language FROM catalog.media_titles "
                "WHERE media_type = :t AND extract(year FROM release_date) = :y"
            ),
            {"t": cand.media_type, "y": d.year},
        )
        want = normalize_title(cand.title)
        pool = [
            Existing(str(i), cand.media_type, t, d.year, lang)
            for i, t, lang in rows.all()
            if normalize_title(t) == want
        ]
    dec = resolve(cand, by_external=by_external, imdb_owner=imdb_owner, pool=pool)
    return dec.action, UUID(dec.title_id) if dec.title_id else None, dec.reason, bool(imdb_owner)


def _title_params(media: MediaType, d: TitleDetails) -> dict[str, Any]:
    raw_date = d.release_date or d.first_air_date
    return {
        "mt": MEDIA_TYPE[media],
        "title": d.display_title,
        "orig": d.original_title or d.original_name,
        "rd": datetime.strptime(raw_date, "%Y-%m-%d").date() if raw_date and len(raw_date) == 10 else None,
        "lang": d.original_language,
        "oc": d.origin_country,
        "rt": d.runtime if d.runtime and d.runtime > 0 else None,
        "ov": d.overview or None,
        "pp": d.poster_path,
        "st": d.status,
    }


async def ingest_title(
    session: AsyncSession,
    media: MediaType,
    d: TitleDetails,
    *,
    source_id: UUID,
    alias_map: dict[int, UUID],
    now: datetime,
) -> IngestResult:
    action, title_id, reason, imdb_collision = await _resolve_identity(session, media, d)
    params = _title_params(media, d)
    ns = f"tmdb_{media}"
    if action is Action.MATCH_EXISTING and title_id:
        await session.execute(
            text(
                "UPDATE catalog.media_titles SET canonical_title=:title, original_title=:orig, release_date=:rd,"
                " original_language=:lang, origin_countries=:oc, runtime_minutes=:rt, overview=:ov,"
                " poster_path=:pp, status=:st WHERE id=:id"
            ),
            {**params, "id": title_id},
        )
    else:
        status = "VERIFIED" if action is Action.CREATE_VERIFIED else "NEEDS_REVIEW"
        title_id = UUID(
            str(
                (
                    await session.execute(
                        text(
                            "INSERT INTO catalog.media_titles (media_type, canonical_title, original_title, "
                            "release_date, original_language, origin_countries, runtime_minutes, overview, "
                            "poster_path, status, identity_status) VALUES (:mt,:title,:orig,:rd,:lang,:oc,:rt,"
                            ":ov,:pp,:st,:idst) RETURNING id"
                        ),
                        {**params, "idst": status},
                    )
                ).scalar_one()
            )
        )
        await session.execute(
            text(
                "INSERT INTO catalog.media_external_ids (media_title_id, namespace, external_id, source_id, "
                "match_method, match_confidence, verified_at) VALUES (:t,:n,:e,:s,'SOURCE_NATIVE',1.0,:now)"
            ),
            {"t": title_id, "n": ns, "e": str(d.id), "s": source_id, "now": now},
        )
        if action is Action.CREATE_NEEDS_REVIEW:
            await session.execute(
                text(
                    "INSERT INTO ops.audit_events (actor, action, target, detail) VALUES "
                    "('system','identity_needs_review', :t, CAST(:d AS jsonb))"
                ),
                {"t": str(title_id), "d": json.dumps({"reason": reason, "tmdb": f"{ns}:{d.id}"})},
            )
    for namespace, value in (("imdb", d.external_ids.imdb_id), ("wikidata", d.external_ids.wikidata_id)):
        if not value:
            continue
        if namespace == "imdb" and imdb_collision:
            await session.execute(
                text(
                    "INSERT INTO catalog.external_id_aliases (media_title_id, namespace, external_id, source_id, "
                    "note) VALUES (:t,:n,:e,:s,'collision with another title; needs review')"
                ),
                {"t": title_id, "n": namespace, "e": value, "s": source_id},
            )
            continue
        await session.execute(
            text(
                "INSERT INTO catalog.media_external_ids (media_title_id, namespace, external_id, source_id, "
                "match_method, match_confidence, verified_at) VALUES (:t,:n,:e,:s,'SOURCE_NATIVE',1.0,:now) "
                "ON CONFLICT (namespace, external_id) DO NOTHING"
            ),
            {"t": title_id, "n": namespace, "e": value, "s": source_id, "now": now},
        )
    await session.execute(
        text(
            "INSERT INTO catalog.title_languages (media_title_id, language, kind) VALUES (:t,:l,'ORIGINAL') "
            "ON CONFLICT DO NOTHING"
        ),
        {"t": title_id, "l": d.original_language},
    )
    result = IngestResult(title_id, action)
    if d.has_watch_providers:
        region = d.watch_providers.results.get(REGION)
        await _apply_availability(session, title_id, region, alias_map, source_id, now, result)
    else:
        result.partial = True
        await record_fetch(session, title_id, source_id, ok=False, error_code="PARTIAL_RESPONSE", now=now)
    return result


async def _apply_availability(
    session: AsyncSession,
    title_id: UUID,
    region: RegionProviders | None,
    alias_map: dict[int, UUID],
    source_id: UUID,
    now: datetime,
    result: IngestResult,
) -> None:
    prior = (
        await session.execute(
            text("SELECT last_ok_at IS NOT NULL FROM catalog.title_sync WHERE media_title_id = :t"),
            {"t": title_id},
        )
    ).scalar()
    known = arrival_known(had_prior_complete_snapshot=bool(prior))
    snap = snapshot_keys(region, alias_map)
    open_rows = await session.execute(
        text(
            "SELECT provider_id, access_type FROM availability.observations "
            "WHERE media_title_id = :t AND country_code = :c AND ended_at IS NULL"
        ),
        {"t": title_id, "c": REGION},
    )
    open_spans = {(str(p), a) for p, a in open_rows.all()}
    plan = plan_spans(open_spans, snap)
    h = snapshot_hash(snap)
    link = region.link if region else None
    for pid, access in plan.confirm:
        await session.execute(
            text(
                "UPDATE availability.observations SET last_confirmed_at=:now, payload_hash=:h WHERE media_title_id=:t "
                "AND provider_id=:p AND country_code=:c AND access_type=:a AND ended_at IS NULL"
            ),
            {"now": now, "h": h, "t": title_id, "p": UUID(pid), "c": REGION, "a": access},
        )
    for pid, access in plan.end:
        await session.execute(
            text(
                "UPDATE availability.observations SET ended_at=:now, state='REMOVED', payload_hash=:h "
                "WHERE media_title_id=:t AND provider_id=:p AND country_code=:c AND access_type=:a "
                "AND ended_at IS NULL"
            ),
            {"now": now, "h": h, "t": title_id, "p": UUID(pid), "c": REGION, "a": access},
        )
    for pid, access in plan.create:
        await session.execute(
            text(
                "INSERT INTO availability.observations (media_title_id, provider_id, country_code, access_type, "
                "state, source_id, source_url, first_observed_at, last_confirmed_at, payload_hash, arrival_known) "
                "VALUES (:t,:p,:c,:a,'OBSERVED_AVAILABLE',:s,:u,:now,:now,:h,:k)"
            ),
            {
                "t": title_id,
                "p": UUID(pid),
                "c": REGION,
                "a": access,
                "s": source_id,
                "u": link,
                "now": now,
                "h": h,
                "k": known,
            },
        )
    result.created_spans, result.confirmed_spans, result.ended_spans = (
        len(plan.create),
        len(plan.confirm),
        len(plan.end),
    )
    await record_fetch(session, title_id, source_id, ok=True, payload_hash=h, now=now)


async def record_fetch(
    session: AsyncSession,
    title_id: UUID,
    source_id: UUID,
    *,
    ok: bool,
    now: datetime,
    error_code: str | None = None,
    payload_hash: str | None = None,
) -> None:
    """Fetch log + sync state. Only ok=True moves last_ok_at; failures never refresh availability."""
    await session.execute(
        text(
            "INSERT INTO availability.fetch_log (fetched_at, media_title_id, source_id, ok, error_code, payload_hash) "
            "VALUES (:now,:t,:s,:ok,:e,:h)"
        ),
        {"now": now, "t": title_id, "s": source_id, "ok": ok, "e": error_code, "h": payload_hash},
    )
    await session.execute(
        text(
            "INSERT INTO catalog.title_sync (media_title_id, last_fetched_at, last_ok_at, fail_count, payload_hash) "
            "VALUES (:t,:now,CASE WHEN :ok THEN CAST(:now AS timestamptz) END,CASE WHEN :ok THEN 0 ELSE 1 END,:h) "
            "ON CONFLICT (media_title_id) DO UPDATE SET last_fetched_at = :now, "
            "last_ok_at = CASE WHEN :ok THEN CAST(:now AS timestamptz) ELSE catalog.title_sync.last_ok_at END, "
            "fail_count = CASE WHEN :ok THEN 0 ELSE catalog.title_sync.fail_count + 1 END, "
            "payload_hash = COALESCE(:h, catalog.title_sync.payload_hash)"
        ),
        {"t": title_id, "now": now, "ok": ok, "h": payload_hash},
    )
