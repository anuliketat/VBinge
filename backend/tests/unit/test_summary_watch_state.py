from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from vbinge.availability.summary import Span, Status, summarize
from vbinge.domain.watch_state import EVENT_TYPES, POSITIVE_STATES, next_state

NOW = datetime(2026, 12, 8, 12, tzinfo=UTC)
INC = {"SUBSCRIPTION", "FREE_WITH_ADS", "FREE"}


def span(access="SUBSCRIPTION", hours=1.0, key="NETFLIX", first_days=30, known=False):
    return Span(
        key, key.title(), access, NOW - timedelta(hours=hours), NOW - timedelta(days=first_days), known
    )


def run(spans, last_ok=NOW, mine=frozenset()):
    return summarize(
        spans, last_ok_at=last_ok, now=NOW, stale_after_hours=24, included=INC, my_providers=set(mine)
    )


def test_fresh_counted_span_is_streaming_now():
    s = run([span()])
    assert s.status is Status.STREAMING_NOW and s.items[0].label == "Streaming now"


def test_free_with_ads_counts_and_is_labelled():
    s = run([span("FREE_WITH_ADS")])
    assert s.status is Status.STREAMING_NOW and s.items[0].label == "Free with ads"


def test_old_confirmation_needs_recheck_never_confirmed():
    assert run([span(hours=30)]).status is Status.NEEDS_RECHECK


def test_rent_or_buy_only_is_not_streaming():
    assert run([span("RENT")]).status is Status.RENT_OR_BUY_ONLY


def test_unknown_is_not_zero():
    assert run([], last_ok=None).status is Status.UNKNOWN
    assert run([], last_ok=NOW - timedelta(hours=1)).status is Status.NOT_STREAMING
    assert run([], last_ok=NOW - timedelta(hours=50)).status is Status.NEEDS_RECHECK


def test_new_to_ott_only_for_known_recent_arrivals():
    assert run([span(first_days=3, known=True)]).items[0].new_to_ott is True
    assert run([span(first_days=3, known=False)]).items[0].new_to_ott is False  # bootstrap: never "new"
    assert run([span(first_days=40, known=True)]).items[0].new_to_ott is False


def test_my_services_flag():
    s = run([span(key="NETFLIX"), span(key="ZEE5")], mine={"ZEE5"})
    assert {i.provider_key: i.on_my_services for i in s.items} == {"NETFLIX": False, "ZEE5": True}


# ---- watch state ----------------------------------------------------------------------------


def test_completed_never_implies_liked():
    assert next_state(None, False, "COMPLETED") == ("COMPLETED", True)
    assert next_state("WATCHING", True, "COMPLETED")[0] not in POSITIVE_STATES


def test_completed_but_disliked_stays_non_positive():
    assert next_state("DISLIKED", True, "COMPLETED") == ("DISLIKED", True)
    assert next_state("COMPLETED", True, "DISLIKED") == ("DISLIKED", True)


def test_engagement_cannot_overwrite_explicit_preference():
    for pref in ("LIKED", "DISLIKED", "HIDDEN"):
        for ev in ("STARTED", "COMPLETED", "ALREADY_WATCHED"):
            assert next_state(pref, True, ev)[0] == pref


def test_skip_changes_nothing_and_save_marks_watch_later():
    assert next_state(None, False, "SKIPPED") == ("UNSEEN", False)
    assert next_state(None, False, "SAVED") == ("WATCH_LATER", False)


def test_loved_maps_to_liked_and_not_for_me_is_non_positive():
    assert next_state(None, False, "LOVED")[0] == "LIKED"
    assert next_state("LIKED", True, "NOT_FOR_ME")[0] == "DISLIKED"


def test_unknown_event_rejected():
    with pytest.raises(ValueError):
        next_state(None, False, "BOGUS")


@given(
    st.sampled_from([None, "UNSEEN", "WATCH_LATER", "WATCHING", "COMPLETED", "LIKED", "DISLIKED", "HIDDEN"]),
    st.lists(st.sampled_from([e for e in EVENT_TYPES if e not in {"LIKED", "LOVED"}]), max_size=12),
)
def test_without_a_like_event_no_sequence_ever_becomes_liked(start, events):
    state, engaged = start, False
    for e in events:
        state, engaged = next_state(state, engaged, e)
    if start != "LIKED":
        assert state not in POSITIVE_STATES
