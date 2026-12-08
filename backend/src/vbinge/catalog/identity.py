"""Identity resolution (spec 5.2). Exact external-ID match is authoritative; otherwise a normalized
secondary key can only flag NEEDS_REVIEW, never auto-merge. Remakes and same-name titles stay separate."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum


class Action(StrEnum):
    MATCH_EXISTING = "MATCH_EXISTING"  # exact external id: update that title
    CREATE_VERIFIED = "CREATE_VERIFIED"  # nothing similar: new verified title
    CREATE_NEEDS_REVIEW = "CREATE_NEEDS_REVIEW"  # ambiguous: new title excluded from joins until resolved


@dataclass(frozen=True)
class Candidate:
    namespace: str  # tmdb_movie | tmdb_tv
    external_id: str
    media_type: str
    title: str
    year: int | None
    original_language: str | None
    imdb_id: str | None = None
    directors: tuple[str, ...] = ()


@dataclass(frozen=True)
class Existing:
    title_id: str
    media_type: str
    title: str
    year: int | None
    original_language: str | None
    directors: tuple[str, ...] = ()


@dataclass(frozen=True)
class Decision:
    action: Action
    title_id: str | None = None
    reason: str = ""
    review_against: tuple[str, ...] = ()


def normalize_title(title: str) -> str:
    t = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().casefold()
    t = re.sub(r"\(.*?\)|\[.*?\]", " ", t)
    t = re.sub(r"[^a-z0-9]+", " ", t)
    t = re.sub(r"^(the|a|an) ", "", t.strip())
    return t.strip()


def secondary_matches(c: Candidate, pool: list[Existing]) -> list[Existing]:
    """Same normalized title, year, media type and language (and a shared director when both are known)."""
    out = []
    for e in pool:
        if e.media_type != c.media_type or e.year != c.year or e.year is None:
            continue
        if normalize_title(e.title) != normalize_title(c.title):
            continue
        if c.original_language and e.original_language and c.original_language != e.original_language:
            continue
        if c.directors and e.directors and not set(c.directors) & set(e.directors):
            continue
        out.append(e)
    return out


def resolve(
    c: Candidate,
    *,
    by_external: dict[tuple[str, str], str],
    imdb_owner: str | None,
    pool: list[Existing],
) -> Decision:
    """by_external maps (namespace, external_id) -> title_id. imdb_owner is the title_id that already owns
    c.imdb_id under a DIFFERENT TMDB id (a collision). pool holds same-normalized-title candidates."""
    hit = by_external.get((c.namespace, c.external_id))
    if hit:
        return Decision(Action.MATCH_EXISTING, hit, "exact external id")
    if imdb_owner:
        return Decision(
            Action.CREATE_NEEDS_REVIEW, None, "imdb id already owned by another title", (imdb_owner,)
        )
    similar = secondary_matches(c, pool)
    if similar:
        return Decision(
            Action.CREATE_NEEDS_REVIEW,
            None,
            "same title/year/type/language under a different external id",
            tuple(e.title_id for e in similar),
        )
    return Decision(Action.CREATE_VERIFIED, None, "no similar title")
