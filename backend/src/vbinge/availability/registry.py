"""Provider registry bootstrap (spec 6.2): map TMDB IN providers to canonical keys by exact alias.

Rules: unmatched or multiply-matched keys are flagged and never auto-remapped; an existing active
mapping that disagrees with a new match is reported as a CONFLICT and left untouched.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from vbinge.adapters.tmdb import TmdbAdapter, WatchProviderInfo
from vbinge.settings import ProvidersIn

log = logging.getLogger(__name__)
VENDOR = "tmdb"
DISPLAY_NAMES = {
    "NETFLIX": "Netflix",
    "PRIME_VIDEO": "Prime Video",
    "ZEE5": "ZEE5",
    "APPLE_TV_PLUS": "Apple TV+",
    "JIOHOTSTAR": "JioHotstar",
}
Status = Literal["MATCHED", "UNMATCHED", "AMBIGUOUS"]


def _norm(name: str) -> str:
    return " ".join(name.casefold().split())


@dataclass(frozen=True)
class KeyMatch:
    key: str
    status: Status
    vendor_ids: tuple[int, ...] = ()
    vendor_names: tuple[str, ...] = ()
    related_unmapped: tuple[tuple[int, str], ...] = ()  # similar names we did NOT map (review hints)
    variant_ids: tuple[int, ...] = ()  # extra listings of the same service (exact names from config)
    variant_names: tuple[str, ...] = ()

    @property
    def all_vendor_ids(self) -> tuple[int, ...]:
        return (*self.vendor_ids, *self.variant_ids) if self.status == "MATCHED" else ()

    @property
    def vendor_id(self) -> int | None:
        return self.vendor_ids[0] if self.status == "MATCHED" else None


def match_providers(cfg: ProvidersIn, providers: list[WatchProviderInfo]) -> list[KeyMatch]:
    """Pure function. Exact (case/space-insensitive) alias match only; substring is never a match."""
    unique = {p.provider_id: p for p in providers}.values()
    out: list[KeyMatch] = []
    for key, aliases in cfg.providers.items():
        wanted = {_norm(a) for a in aliases}
        hits = sorted((p for p in unique if _norm(p.provider_name) in wanted), key=lambda p: p.provider_id)
        stems = {_norm(a).split()[0] for a in aliases}
        vwanted = {_norm(a) for a in cfg.variants.get(key, [])}
        vhits = sorted((p for p in unique if _norm(p.provider_name) in vwanted), key=lambda p: p.provider_id)
        hit_ids = {p.provider_id for p in hits} | {p.provider_id for p in vhits}
        related = tuple(
            sorted(
                (p.provider_id, p.provider_name)
                for p in unique
                if p.provider_id not in hit_ids
                and _norm(p.provider_name).split()[0:1]
                and _norm(p.provider_name).split()[0] in stems
            )
        )
        status: Status = "MATCHED" if len(hits) == 1 else ("UNMATCHED" if not hits else "AMBIGUOUS")
        out.append(
            KeyMatch(
                key,
                status,
                tuple(p.provider_id for p in hits),
                tuple(p.provider_name for p in hits),
                related,
                tuple(p.provider_id for p in vhits),
                tuple(p.provider_name for p in vhits),
            )
        )
    return out


@dataclass
class SyncReport:
    matches: list[KeyMatch]
    created: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    flagged: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.conflicts and not self.flagged


async def fetch_in_providers(tmdb: TmdbAdapter, region: str = "IN") -> list[WatchProviderInfo]:
    movie = await tmdb.provider_list("movie", region)
    tv = await tmdb.provider_list("tv", region)
    return [*movie, *tv]


async def persist_matches(session: AsyncSession, matches: list[KeyMatch]) -> SyncReport:
    report = SyncReport(matches)
    for m in matches:
        if m.status != "MATCHED":
            report.flagged.append(f"{m.key}: {m.status} {list(m.vendor_names)}")
            continue
        await session.execute(
            text(
                "INSERT INTO availability.providers (provider_key, display_name) VALUES (:k, :n) "
                "ON CONFLICT (provider_key) DO NOTHING"
            ),
            {"k": m.key, "n": DISPLAY_NAMES[m.key]},
        )
        pid = (
            await session.execute(
                text("SELECT id FROM availability.providers WHERE provider_key = :k"), {"k": m.key}
            )
        ).scalar_one()
        wanted = [(m.vendor_ids[0], m.vendor_names[0], "PRIMARY")] + [
            (i, n, "VARIANT") for i, n in zip(m.variant_ids, m.variant_names, strict=True)
        ]
        for vid, vname, kind in wanted:
            existing = (
                await session.execute(
                    text(
                        "SELECT provider_id, alias_kind FROM availability.provider_aliases "
                        "WHERE vendor = :v AND vendor_provider_id = :vid AND region = 'IN' "
                        "AND effective_to IS NULL"
                    ),
                    {"v": VENDOR, "vid": str(vid)},
                )
            ).first()
            if existing is not None:
                if existing[0] != pid:
                    report.conflicts.append(f"{m.key}: vendor id {vid} already mapped to another provider")
                continue
            if kind == "PRIMARY":
                other = (
                    await session.execute(
                        text(
                            "SELECT vendor_provider_id FROM availability.provider_aliases "
                            "WHERE provider_id = :p AND vendor = :v AND region = 'IN' "
                            "AND effective_to IS NULL AND alias_kind = 'PRIMARY'"
                        ),
                        {"p": pid, "v": VENDOR},
                    )
                ).scalar()
                if other is not None:
                    report.conflicts.append(f"{m.key}: stored {other}, TMDB now says {vid}")
                    continue
            await session.execute(
                text(
                    "INSERT INTO availability.provider_aliases "
                    "(provider_id, vendor, vendor_provider_id, vendor_display_name, region, "
                    "verified_at, alias_kind) "
                    "VALUES (:p, :v, :vid, :vn, 'IN', now(), :kind)"
                ),
                {"p": pid, "v": VENDOR, "vid": str(vid), "vn": vname, "kind": kind},
            )
            report.created.append(f"{m.key} -> {vid} ({kind})")
    for line in report.conflicts + report.flagged:
        log.warning("provider registry needs review: %s", line)
    if report.conflicts or report.flagged:
        await session.execute(
            text(
                "INSERT INTO ops.audit_events (actor, action, target, detail) "
                "VALUES ('system', 'provider_registry_review_needed', 'availability.providers', "
                "CAST(:d AS jsonb))"
            ),
            {"d": json.dumps({"conflicts": report.conflicts, "flagged": report.flagged})},
        )
    await session.commit()
    return report
