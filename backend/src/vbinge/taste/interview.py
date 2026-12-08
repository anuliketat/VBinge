"""Interview loop (spec 8.2): resolve title -> ask scope -> LLM extraction -> at most one follow-up -> pending
proposal. Nothing here changes the profile; only taste.profile.resolve_proposal can, after the user confirms."""

from __future__ import annotations

import re
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from vbinge.contracts.taste import QuestionText, TasteExtraction
from vbinge.llm_gateway.errors import GatewayError
from vbinge.llm_gateway.gateway import ModelGateway, Prompt
from vbinge.llm_gateway.sanitize import wrap_untrusted
from vbinge.settings import get_config
from vbinge.taste import profile
from vbinge.taste.questions import Candidate, select_question

PROMPT_VERSION = "taste_extractor.v1"
SCOPES = ("WHOLE_TITLE", "SEQUENCE")
SCOPE_QUESTION = "Is this about the whole title, or about one specific scene or sequence in it?"


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().casefold()


def _system(kind: str) -> str:
    keys = ", ".join(sorted(get_config().ontology.features))
    goal = (
        "The user finished this title and is explaining what they felt about it."
        if kind == "DEBRIEF"
        else "The user is explaining what they like or dislike about this title."
    )
    return (
        f"You extract taste signals. {goal} Separate what the user STATED (user_stated, with the exact words they "
        "used as user_quote) from what you INFER (hypotheses, each with a confidence and the quote that prompted it). "
        "Group related features into motifs; keep unrelated tastes as separate motifs and never blend them. "
        "A motif feature may use only these feature_key values; anything else goes into proposed_concepts: "
        f"{keys}. Set explicit=true only if the user said it directly. Never invent quotes. "
        "Reply with one JSON object with keys user_stated, hypotheses, motifs, proposed_concepts."
    )


def clean_extraction(ex: TasteExtraction, user_text: str) -> dict[str, Any]:
    """Drop anything not grounded in the user's own words; route unknown ontology keys to proposed_concepts."""
    hay = _norm(user_text)

    def ok(q: str) -> bool:
        return _norm(q) in hay

    known = get_config().ontology.features
    concepts = list(ex.proposed_concepts)
    motifs: list[dict[str, Any]] = []
    for m in ex.motifs:
        if not ok(m.user_quote):
            continue
        feats = []
        for f in m.features:
            if not ok(f.user_quote):
                continue
            if f.feature_key not in known:
                concepts.append(f.feature_key)
                continue
            feats.append(f.model_dump())
        if feats:
            motifs.append(
                {
                    "label": m.label, "description": m.description, "importance": m.importance,
                    "confidence": max(f["confidence"] for f in feats), "features": feats, "user_quote": m.user_quote,
                    "explicit": any(f["explicit"] for f in feats),
                }
            )  # fmt: skip
    return {
        "user_stated": [s.model_dump() for s in ex.user_stated if ok(s.user_quote)],
        "hypotheses": [h.model_dump() for h in ex.hypotheses if ok(h.user_quote)],
        "motifs": motifs,
        "proposed_concepts": sorted(set(concepts)),
    }


def follow_up_candidates(patch: dict[str, Any], asked: int) -> list[Candidate]:
    cost = 0.15 + 0.1 * asked
    out = [
        Candidate(f"hyp:{i}", h["statement"], 1 - h["confidence"], 0.6, cost)
        for i, h in enumerate(patch["hypotheses"])
    ]
    for mi, m in enumerate(patch["motifs"]):
        for f in m["features"]:
            if f["direction"] == "CONDITIONAL":
                out.append(Candidate(f"cond:{mi}:{f['feature_key']}", f"when {f['feature_key']} works for you", 0.8, m["importance"], cost))  # fmt: skip
    return out


async def _phrase(gw: ModelGateway, cand: Candidate, title: str) -> str:
    try:
        r = await gw.run(
            "question_phraser",
            Prompt(
                "question_phraser", "v1",
                "Write ONE short, friendly question that asks the user to clarify the point below. Reply as JSON {\"question\": \"...\"}.",
                f"Title: {title}\nPoint to clarify: {cand.description}",
            ),
            QuestionText,
            input_payload={"t": title, "d": cand.description},
            interactive=True,
        )  # fmt: skip
        return r.output.question
    except GatewayError:
        return f"Can you say a bit more about this: {cand.description}?"


async def interact(
    session: AsyncSession,
    gw: ModelGateway,
    profile_id: UUID,
    *,
    title_id: UUID,
    scope: str | None,
    user_text: str,
    kind: str = "INTERVIEW",
    answer: str | None = None,
    previous_proposal: UUID | None = None,
) -> dict[str, Any]:
    row = (
        await session.execute(
            text(
                "SELECT canonical_title, extract(year FROM release_date)::int FROM catalog.media_titles "
                "WHERE id=:t AND identity_status='VERIFIED'"
            ),
            {"t": title_id},
        )
    ).first()
    if row is None:
        raise LookupError("title not found")
    if scope is None:
        return {"step": "ASK_SCOPE", "question": SCOPE_QUESTION, "options": list(SCOPES)}
    asked = 0
    full_text = user_text
    if previous_proposal is not None:
        prev = (
            await session.execute(
                text(
                    "SELECT patch FROM taste.interview_proposals WHERE id=:i AND profile_id=:p AND state='PENDING'"
                ),
                {"i": previous_proposal, "p": profile_id},
            )
        ).scalar()
        if prev is None:
            raise LookupError("proposal not found")
        meta = prev["meta"]
        asked = int(meta["follow_ups"]) + 1
        full_text = f"{meta['user_text']}\nFollow-up answer: {answer or ''}"
        await session.execute(
            text("UPDATE taste.interview_proposals SET state='REJECTED', resolved_at=now() WHERE id=:i"),
            {"i": previous_proposal},
        )
    title, year = row[0], row[1]
    # Title name and year only: TMDB overviews/keywords never reach a model (ADR 0002).
    user_prompt = (
        f"Title: {title} ({year or 'year unknown'})\nScope: {scope}\n"
        f"{wrap_untrusted('user_notes', full_text)}"
    )  # fmt: skip
    res = await gw.run(
        "taste_extractor",
        Prompt("taste_extractor", PROMPT_VERSION, _system(kind), user_prompt),
        TasteExtraction,
        input_payload={"title": title, "year": year, "scope": scope, "kind": kind, "text": full_text},
        private_notes=True,
        interactive=True,
    )
    patch = clean_extraction(res.output, full_text)
    patch["meta"] = {
        "title_id": str(title_id),
        "scope": scope,
        "kind": kind,
        "follow_ups": asked,
        "user_text": full_text,
    }
    question = None
    if asked == 0:  # at most one follow-up per interview
        cand = select_question(follow_up_candidates(patch, asked))
        if cand is not None:
            question = await _phrase(gw, cand, title)
    pid = await profile.create_proposal(session, profile_id, patch, question, res.run_id)
    await session.commit()
    public = {k: v for k, v in patch.items() if k != "meta"}
    return {"step": "PROPOSAL", "proposal_id": str(pid), "follow_up_question": question, "proposal": public,
            "title": title, "scope": scope}  # fmt: skip
