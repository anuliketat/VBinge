"""Profile rules (spec 8.4) as pure, unit-tested functions. No I/O."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

EXPLICIT_WEIGHT = 1.0
INFERRED_WEIGHT = 0.4
INFERRED_CONFIDENCE_CAP = 0.6


def evidence_weight(explicit: bool) -> float:
    """Explicit user statements outrank inferred ones."""
    return EXPLICIT_WEIGHT if explicit else INFERRED_WEIGHT


def constraint_for_avoidance(*, user_set: bool) -> str:
    """Inferred avoidances are soft only; a hard exclusion exists only when the user set it."""
    return "HARD" if user_set else "SOFT"


def not_for_me_effect(reason: str | None) -> str:
    """'Not for me' without a reason affects only that title; with a reason it may seed a proposal."""
    return "PROPOSE_FROM_REASON" if reason and reason.strip() else "TITLE_ONLY"


def can_change_stable_profile(*, confirmed_by_user: bool) -> bool:
    """Only confirmed or explicit user input changes the stable profile; model output never does."""
    return confirmed_by_user


def merge_feature(existing: dict[str, Any] | None, new: dict[str, Any]) -> dict[str, Any]:
    """Merge one feature (same feature_key within one motif).

    Explicit beats inferred. Same direction keeps the stronger evidence. Opposite directions are never
    averaged: the result becomes CONDITIONAL so the user is asked what the condition is.
    """
    new = {
        **new,
        "confidence": new["confidence"]
        if new.get("explicit")
        else min(new["confidence"], INFERRED_CONFIDENCE_CAP),
    }
    if existing is None:
        return new
    if existing.get("explicit") != new.get("explicit"):
        return new if new.get("explicit") else existing
    if existing["direction"] == new["direction"]:
        return new if new["confidence"] >= existing["confidence"] else existing
    return {**new, "direction": "CONDITIONAL", "strength": max(existing["strength"], new["strength"]),
            "confidence": min(existing["confidence"], new["confidence"])}  # fmt: skip


def apply_motif(snapshot: dict[str, Any], motif: dict[str, Any]) -> dict[str, Any]:
    """Add or update one motif. Motifs with different labels stay separate: they are never merged or averaged."""
    snap = deepcopy(snapshot)
    key = motif["label"].strip().casefold()
    for m in snap["motifs"]:
        if m["label"].strip().casefold() == key:
            by_key = {f["feature_key"]: f for f in m["features"]}
            for f in motif["features"]:
                by_key[f["feature_key"]] = merge_feature(by_key.get(f["feature_key"]), f)
            m["features"] = list(by_key.values())
            m["importance"] = max(m["importance"], motif["importance"])
            m["state"] = "CONFIRMED"
            return snap
    snap["motifs"].append({**motif, "motif_key": motif.get("motif_key"), "state": "CONFIRMED"})
    return snap


def empty_snapshot() -> dict[str, Any]:
    return {"motifs": [], "interactions": []}
