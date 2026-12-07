"""30-title provider audit: print TMDB's IN availability per title so the user can verify by hand."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from pydantic import BaseModel

from vbinge.adapters.tmdb import MediaType, RegionProviders, TmdbAdapter
from vbinge.availability.registry import KeyMatch

BUCKETS = ("flatrate", "free", "ads", "rent", "buy")


class AuditTitle(BaseModel):
    title: str
    media: MediaType
    year: int | None = None
    expected_service: str  # canonical key the user believes streams it (subscription)


class AuditFile(BaseModel):
    titles: list[AuditTitle]


@dataclass
class AuditRow:
    spec: AuditTitle
    tmdb_id: int | None
    tmdb_title: str
    by_key: dict[str, list[str]]  # canonical key -> access buckets TMDB reports
    other_flatrate: list[str]  # flatrate providers we do NOT map (e.g. "... with Ads")

    @property
    def tmdb_says_expected(self) -> bool:
        return "flatrate" in self.by_key.get(self.spec.expected_service, [])


def classify(region: RegionProviders, matches: list[KeyMatch]) -> tuple[dict[str, list[str]], list[str]]:
    id_to_key = {m.vendor_id: m.key for m in matches if m.vendor_id is not None}
    by_key: dict[str, list[str]] = {}
    other: list[str] = []
    for bucket in BUCKETS:
        for p in getattr(region, bucket):
            key = id_to_key.get(p.provider_id)
            if key:
                by_key.setdefault(key, []).append(bucket)
            elif bucket == "flatrate":
                other.append(p.provider_name)
    return by_key, other


async def run_audit(tmdb: TmdbAdapter, titles: list[AuditTitle], matches: list[KeyMatch]) -> list[AuditRow]:
    rows: list[AuditRow] = []
    for t in titles:
        hits = (await tmdb.search(t.media, t.title, t.year)).results
        if not hits:
            rows.append(AuditRow(t, None, "(no TMDB match)", {}, []))
            continue
        d = await tmdb.details(t.media, hits[0].id)
        region = d.watch_providers.results.get("IN", RegionProviders())
        by_key, other = classify(region, matches)
        rows.append(AuditRow(t, d.id, d.display_title, by_key, other))
    return rows


def render_markdown(rows: list[AuditRow], *, checked_at: datetime | None = None) -> str:
    when = (checked_at or datetime.now(UTC)).strftime("%Y-%m-%d %H:%M UTC")
    out = [
        f"# Provider audit (TMDB / JustWatch, region IN), checked {when}",
        "",
        "Fill the last two columns by opening each service in India. "
        "Mark `FP` (TMDB says yes, service says no) or `FN` (TMDB misses it).",
        "",
        "| # | Title | Expected | TMDB id | TMDB: expected service | All mapped services (buckets) "
        "| Unmapped flatrate | You verified | FP/FN |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for i, r in enumerate(rows, 1):
        mapped = "; ".join(f"{k}: {','.join(v)}" for k, v in sorted(r.by_key.items())) or "none"
        flag = "yes" if r.tmdb_says_expected else "NO"
        out.append(
            f"| {i} | {r.tmdb_title} ({r.spec.year or '?'}, {r.spec.media}) | {r.spec.expected_service} | "
            f"{r.tmdb_id or '-'} | {flag} | {mapped} | {', '.join(r.other_flatrate) or '-'} |  |  |"
        )
    agree = sum(r.tmdb_says_expected for r in rows)
    out += [
        "",
        f"TMDB agrees with the expected service for {agree}/{len(rows)} titles (before your manual check).",
        "",
    ]
    return "\n".join(out)
