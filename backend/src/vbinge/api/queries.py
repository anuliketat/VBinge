"""Shared read queries for the API (parameterised SQL only)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from vbinge.availability.summary import Span, Summary, summarize
from vbinge.settings import get_config


async def my_provider_keys(session: AsyncSession, profile_id: UUID) -> set[str]:
    rows = await session.execute(
        text(
            "SELECT p.provider_key FROM availability.user_subscriptions s "
            "JOIN availability.providers p ON p.id = s.provider_id WHERE s.profile_id = :p"
        ),
        {"p": profile_id},
    )
    return set(rows.scalars().all())


async def summaries_for(
    session: AsyncSession, title_ids: list[UUID], my_providers: set[str]
) -> dict[UUID, Summary]:
    """Availability summary per title, computed from open spans + last good sync."""
    if not title_ids:
        return {}
    cfg = get_config().scoring.availability
    now = datetime.now(UTC)
    spans: dict[UUID, list[Span]] = {t: [] for t in title_ids}
    rows = await session.execute(
        text(
            "SELECT o.media_title_id, p.provider_key, p.display_name, o.access_type, o.last_confirmed_at, "
            "o.first_observed_at, o.arrival_known FROM availability.observations o "
            "JOIN availability.providers p ON p.id = o.provider_id "
            "WHERE o.media_title_id = ANY(:ids) AND o.ended_at IS NULL AND o.country_code = 'IN' "
            "AND o.state = 'OBSERVED_AVAILABLE'"
        ),
        {"ids": title_ids},
    )
    for tid, key, name, access, last, first, known in rows.all():
        spans[tid].append(Span(key, name, access, last, first, known))
    ok = {
        r[0]: r[1]
        for r in (
            await session.execute(
                text(
                    "SELECT media_title_id, last_ok_at FROM catalog.title_sync WHERE media_title_id = ANY(:ids)"
                ),
                {"ids": title_ids},
            )
        ).all()
    }
    return {
        t: summarize(
            spans[t],
            last_ok_at=ok.get(t),
            now=now,
            stale_after_hours=cfg.stale_after_hours,
            included=set(cfg.included_access_types),
            my_providers=my_providers,
        )
        for t in title_ids
    }


def summary_json(s: Summary) -> dict[str, Any]:
    return {
        "status": str(s.status),
        "checked_hours_ago": s.checked_hours_ago,
        "items": [
            {
                "provider_key": i.provider_key,
                "provider": i.display_name,
                "access_type": i.access_type,
                "label": i.label,
                "freshness": str(i.freshness),
                "checked_hours_ago": i.checked_hours_ago,
                "counts_as_available": i.counts_as_available,
                "on_my_services": i.on_my_services,
                "new_to_ott": i.new_to_ott,
            }
            for i in s.items
        ],
    }
