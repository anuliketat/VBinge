"""Watch-state transitions (spec 12.3 / FR-004). Engagement is not preference: finishing a title never
implies liking it, and an engagement event can never overwrite an explicit preference."""

from __future__ import annotations

EVENT_TYPES = (
    "SAVED",
    "SKIPPED",
    "ALREADY_WATCHED",
    "STARTED",
    "COMPLETED",
    "LIKED",
    "LOVED",
    "DISLIKED",
    "NOT_FOR_ME",
    "HIDDEN",
)
PREFERENCE_EVENTS = {"SAVED": "WATCH_LATER", "LIKED": "LIKED", "LOVED": "LIKED", "DISLIKED": "DISLIKED",
                     "NOT_FOR_ME": "DISLIKED", "HIDDEN": "HIDDEN"}  # fmt: skip
ENGAGEMENT_EVENTS = {"STARTED": "WATCHING", "COMPLETED": "COMPLETED", "ALREADY_WATCHED": "COMPLETED"}
ENGAGED_BY = {"STARTED", "COMPLETED", "ALREADY_WATCHED", "LIKED", "LOVED", "DISLIKED"}
PREFERENCE_STATES = {"LIKED", "DISLIKED", "HIDDEN"}
POSITIVE_STATES = {"LIKED"}


def next_state(current: str | None, engaged: bool, event: str) -> tuple[str, bool]:
    """Return (state, engaged) after `event`. `current` None means no row yet (UNSEEN)."""
    if event not in EVENT_TYPES:
        raise ValueError(f"unknown event type {event!r}")
    state = current or "UNSEEN"
    engaged = engaged or event in ENGAGED_BY
    if event == "SKIPPED":
        return state, engaged  # a skip is feedback only
    if event in PREFERENCE_EVENTS:
        return PREFERENCE_EVENTS[event], engaged  # explicit preference always wins
    target = ENGAGEMENT_EVENTS[event]
    if state in PREFERENCE_STATES:
        return state, engaged  # COMPLETED never implies LIKED; completed-but-disliked stays non-positive
    if event == "STARTED" and state in {"COMPLETED", "WATCHING"}:
        return state, engaged
    return target, engaged
