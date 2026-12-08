"""Profile persistence: immutable versions, proposals, confirmation (spec 8.4)."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from vbinge.taste import rules


async def current_version(session: AsyncSession, profile_id: UUID) -> int:
    return int(
        (
            await session.execute(
                text("SELECT current_profile_version FROM taste.user_profiles WHERE id=:p"), {"p": profile_id}
            )
        ).scalar_one()
    )


async def load_snapshot(session: AsyncSession, profile_id: UUID, version: int) -> dict[str, Any]:
    snap = rules.empty_snapshot()
    if version == 0:
        return snap
    motifs = (
        await session.execute(
            text(
                "SELECT id, motif_key, label, description, importance::float, confidence::float, state "
                "FROM taste.taste_motifs WHERE profile_id=:p AND profile_version=:v ORDER BY created_at, label"
            ),
            {"p": profile_id, "v": version},
        )
    ).all()
    for m in motifs:
        feats = (
            await session.execute(
                text(
                    "SELECT feature_key, direction, strength::float, confidence::float FROM taste.preference_features "
                    "WHERE motif_id=:m ORDER BY feature_key"
                ),
                {"m": m[0]},
            )
        ).all()
        snap["motifs"].append(
            {
                "motif_key": str(m[1]), "label": m[2], "description": m[3] or "", "importance": m[4],
                "confidence": m[5], "state": m[6],
                "features": [{"feature_key": f[0], "direction": f[1], "strength": f[2], "confidence": f[3], "explicit": True} for f in feats],
            }
        )  # fmt: skip
    return snap


async def create_proposal(
    session: AsyncSession, profile_id: UUID, patch: dict[str, Any], follow_up: str | None, run_id: str | None
) -> UUID:
    base = await current_version(session, profile_id)
    pid = (
        await session.execute(
            text(
                "INSERT INTO taste.interview_proposals (profile_id, base_profile_version, patch, follow_up_question, model_run_id) "
                "VALUES (:p,:b,CAST(:patch AS jsonb),:q,CAST(:r AS uuid)) RETURNING id"
            ),
            {"p": profile_id, "b": base, "patch": json.dumps(patch), "q": follow_up, "r": run_id},
        )
    ).scalar_one()
    return UUID(str(pid))


async def write_version(session: AsyncSession, profile_id: UUID, snap: dict[str, Any], reason: str) -> int:
    """Write `snap` as a new immutable profile version and make it current."""
    new = await current_version(session, profile_id) + 1
    await session.execute(
        text("INSERT INTO taste.profile_versions (profile_id, version, snapshot, reason) VALUES (:p,:v,CAST(:s AS jsonb),:r)"),
        {"p": profile_id, "v": new, "s": json.dumps(snap), "r": reason},
    )  # fmt: skip
    for m in snap["motifs"]:
        key = m.get("motif_key") or str(uuid4())
        mid = (
            await session.execute(
                text(
                    "INSERT INTO taste.taste_motifs (motif_key, profile_id, profile_version, label, description, importance, "
                    "confidence, state) VALUES (CAST(:k AS uuid),:p,:v,:l,:d,:i,:c,:s) RETURNING id"
                ),
                {
                    "k": key,
                    "p": profile_id,
                    "v": new,
                    "l": m["label"],
                    "d": m.get("description", ""),
                    "i": m["importance"],
                    "c": m.get("confidence", 0.5),
                    "s": m["state"],
                },
            )  # fmt: skip
        ).scalar_one()
        for f in m["features"]:
            await session.execute(
                text(
                    "INSERT INTO taste.preference_features (profile_id, profile_version, motif_id, scope, feature_key, direction, "
                    "strength, confidence) VALUES (:p,:v,:m,'MOTIF',:k,:d,:s,:c)"
                ),
                {"p": profile_id, "v": new, "m": mid, "k": f["feature_key"], "d": f["direction"],
                 "s": f["strength"], "c": f["confidence"]},
            )  # fmt: skip
    await session.execute(
        text("UPDATE taste.user_profiles SET current_profile_version=:v, updated_at=now() WHERE id=:p"),
        {"v": new, "p": profile_id},
    )
    return new


async def resolve_proposal(
    session: AsyncSession, profile_id: UUID, proposal_id: UUID, action: str, accepted_motifs: list[int] | None = None,
    labels: dict[str, str] | None = None,
) -> dict[str, Any]:  # fmt: skip
    """ACCEPT / EDIT / REJECT. Only ACCEPT and EDIT (an explicit user action) can create a version."""
    row = (
        await session.execute(
            text(
                "SELECT state, patch FROM taste.interview_proposals WHERE id=:i AND profile_id=:p FOR UPDATE"
            ),
            {"i": proposal_id, "p": profile_id},
        )
    ).first()
    if row is None:
        raise LookupError("proposal not found")
    if row[0] != "PENDING":
        raise ValueError("proposal already resolved")
    if action == "REJECT":
        await session.execute(
            text("UPDATE taste.interview_proposals SET state='REJECTED', resolved_at=now() WHERE id=:i"),
            {"i": proposal_id},
        )
        return {"state": "REJECTED", "profile_version": await current_version(session, profile_id)}
    motifs = row[1].get("motifs", [])
    idx = range(len(motifs)) if action == "ACCEPT" or accepted_motifs is None else accepted_motifs
    version = await current_version(session, profile_id)
    snap = await load_snapshot(session, profile_id, version)
    applied = 0
    for i in idx:
        if not 0 <= i < len(motifs):
            continue
        m = dict(motifs[i])
        if labels and str(i) in labels and labels[str(i)].strip():
            m["label"] = labels[str(i)].strip()[:80]
        snap = rules.apply_motif(snap, m)
        applied += 1
    state = "ACCEPTED" if action == "ACCEPT" else "EDITED"
    new_version = version
    if applied:
        new_version = await write_version(session, profile_id, snap, f"interview:{proposal_id}")
    await session.execute(
        text("UPDATE taste.interview_proposals SET state=:s, resolved_at=now() WHERE id=:i"),
        {"s": state, "i": proposal_id},
    )
    return {"state": state, "profile_version": new_version, "applied": applied}
