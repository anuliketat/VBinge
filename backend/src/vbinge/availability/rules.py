"""Pure availability rules (spec 6.3). No I/O: everything is a function of explicit inputs."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

BUCKET_TO_ACCESS = {
    "flatrate": "SUBSCRIPTION",
    "free": "FREE",
    "ads": "FREE_WITH_ADS",
    "rent": "RENT",
    "buy": "BUY",
}
ACCESS_LABEL = {
    "SUBSCRIPTION": "Streaming now",
    "FREE": "Free to watch",
    "FREE_WITH_ADS": "Free with ads",
    "RENT": "Rent",
    "BUY": "Buy",
    "UNKNOWN": "Unknown",
}


def normalize_access(bucket: str) -> str:
    return BUCKET_TO_ACCESS.get(bucket, "UNKNOWN")


class Freshness(StrEnum):
    FRESH_AVAILABLE = "FRESH_AVAILABLE"  # confirmed within the stale window
    NEEDS_RECHECK = "NEEDS_RECHECK"  # was confirmed, but too long ago: never shown as confirmed
    UNKNOWN = "UNKNOWN"  # never confirmed (unknown is not zero)
    ENDED = "ENDED"  # a confirmed snapshot no longer lists it


def freshness(
    *, last_confirmed_at: datetime | None, ended: bool, now: datetime, stale_after_hours: int
) -> Freshness:
    """Only a confirmation younger than the stale window is FRESH. A failed refresh never updates
    last_confirmed_at, so repeated failures age a span into NEEDS_RECHECK instead of keeping it fresh."""
    if last_confirmed_at is None:
        return Freshness.UNKNOWN
    if ended:
        return Freshness.ENDED
    if now - last_confirmed_at < timedelta(hours=stale_after_hours):
        return Freshness.FRESH_AVAILABLE
    return Freshness.NEEDS_RECHECK


@dataclass(frozen=True)
class SpanPlan:
    confirm: frozenset[tuple[str, str]]  # open and still listed: bump last_confirmed_at
    end: frozenset[tuple[str, str]]  # open but no longer listed in a complete snapshot
    create: frozenset[tuple[str, str]]  # newly listed: open a new span


def plan_spans(open_spans: set[tuple[str, str]], snapshot: set[tuple[str, str]]) -> SpanPlan:
    """Keys are (provider_id, access_type) for one title+country. `snapshot` must come from a COMPLETE,
    successful response; callers must not call this for partial or failed fetches."""
    return SpanPlan(
        confirm=frozenset(open_spans & snapshot),
        end=frozenset(open_spans - snapshot),
        create=frozenset(snapshot - open_spans),
    )


def arrival_known(*, had_prior_complete_snapshot: bool) -> bool:
    """A span is a genuine 'new to OTT' arrival only if we had already seen this title without it.
    Titles present at first sight (bootstrap) are never labelled new."""
    return had_prior_complete_snapshot
