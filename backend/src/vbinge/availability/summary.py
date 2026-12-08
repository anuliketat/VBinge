"""Pure availability summary for a title (spec 6.3): what the UI may claim, never more than the evidence."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum

from vbinge.availability.rules import ACCESS_LABEL, Freshness, freshness

NEW_TO_OTT_DAYS = 14


class Status(StrEnum):
    STREAMING_NOW = "STREAMING_NOW"  # a counted access type confirmed within the stale window
    NEEDS_RECHECK = "NEEDS_RECHECK"  # we have data, but it is too old to claim
    NOT_STREAMING = "NOT_STREAMING"  # a recent complete snapshot lists nothing for IN
    RENT_OR_BUY_ONLY = "RENT_OR_BUY_ONLY"
    UNKNOWN = "UNKNOWN"  # never successfully checked: unknown is not zero


@dataclass(frozen=True)
class Span:
    provider_key: str
    display_name: str
    access_type: str
    last_confirmed_at: datetime
    first_observed_at: datetime
    arrival_known: bool


@dataclass(frozen=True)
class Item:
    provider_key: str
    display_name: str
    access_type: str
    label: str
    freshness: Freshness
    checked_hours_ago: float
    counts_as_available: bool
    on_my_services: bool
    new_to_ott: bool


@dataclass(frozen=True)
class Summary:
    status: Status
    items: list[Item] = field(default_factory=list)
    checked_hours_ago: float | None = None


def _hours(now: datetime, then: datetime) -> float:
    return round((now - then).total_seconds() / 3600, 1)


def summarize(
    spans: list[Span],
    *,
    last_ok_at: datetime | None,
    now: datetime,
    stale_after_hours: int,
    included: set[str],
    my_providers: set[str],
) -> Summary:
    items = [
        Item(
            s.provider_key,
            s.display_name,
            s.access_type,
            ACCESS_LABEL.get(s.access_type, "Unknown"),
            freshness(
                last_confirmed_at=s.last_confirmed_at,
                ended=False,
                now=now,
                stale_after_hours=stale_after_hours,
            ),
            _hours(now, s.last_confirmed_at),
            s.access_type in included,
            s.provider_key in my_providers,
            # Only a genuine arrival (we saw the title without it before) may be called new.
            s.arrival_known and now - s.first_observed_at <= timedelta(days=NEW_TO_OTT_DAYS),
        )
        for s in sorted(spans, key=lambda x: (x.provider_key, x.access_type))
    ]
    checked = _hours(now, last_ok_at) if last_ok_at else None
    counted = [i for i in items if i.counts_as_available]
    if counted:
        status = (
            Status.STREAMING_NOW
            if any(i.freshness is Freshness.FRESH_AVAILABLE for i in counted)
            else Status.NEEDS_RECHECK
        )
    elif items:
        status = Status.RENT_OR_BUY_ONLY
    elif last_ok_at is None:
        status = Status.UNKNOWN
    elif now - last_ok_at < timedelta(hours=stale_after_hours):
        status = Status.NOT_STREAMING
    else:
        status = Status.NEEDS_RECHECK
    return Summary(status, items, checked)
