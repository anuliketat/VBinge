from __future__ import annotations

import argparse
import asyncio
from datetime import UTC, datetime
from pathlib import Path

import yaml

from vbinge.adapters.tmdb import TmdbAdapter
from vbinge.availability.audit import AuditFile, AuditRow, AuditTitle, render_markdown, run_audit
from vbinge.availability.registry import KeyMatch, fetch_in_providers, match_providers
from vbinge.settings import get_config, get_env, load_config

REPO = Path(__file__).resolve().parents[4]


def _tmdb() -> TmdbAdapter:
    token = get_env().tmdb_api_read_token
    if not token:
        raise SystemExit("TMDB_API_READ_TOKEN is not set in .env")
    return TmdbAdapter(token)  # raises SourceDisabled until the source register is confirmed


async def _match() -> list[KeyMatch]:
    tmdb = _tmdb()
    try:
        providers = await fetch_in_providers(tmdb, get_config().providers_in.region)
    finally:
        await tmdb.aclose()
    return match_providers(get_config().providers_in, providers)


def _print_matches(matches: list[KeyMatch]) -> None:
    for m in matches:
        extra = f"  review-hints: {list(m.related_unmapped)}" if m.related_unmapped else ""
        print(f"{m.key:14} {m.status:9} {list(zip(m.vendor_ids, m.vendor_names, strict=True))}{extra}")


async def sync_providers(dry_run: bool) -> int:
    matches = await _match()
    _print_matches(matches)
    if dry_run:
        return 0 if all(m.status == "MATCHED" for m in matches) else 1
    from vbinge.availability.registry import persist_matches
    from vbinge.db.session import get_sessionmaker

    async with get_sessionmaker()() as session:
        report = await persist_matches(session, matches)
    print("created:", report.created, "| conflicts:", report.conflicts, "| flagged:", report.flagged)
    return 0 if report.ok else 1


async def _audit_rows(titles: list[AuditTitle]) -> list[AuditRow]:
    matches = await _match()
    tmdb = _tmdb()
    try:
        return await run_audit(tmdb, titles, matches)
    finally:
        await tmdb.aclose()


def audit_providers(titles_file: Path, out_dir: Path) -> int:
    spec = AuditFile.model_validate(yaml.safe_load(titles_file.read_text()) or {"titles": []})
    if not spec.titles:
        raise SystemExit(f"{titles_file} has no titles; add ~30 (6 per service) first")
    rows = asyncio.run(_audit_rows(spec.titles))
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"provider-audit-{datetime.now(UTC):%Y-%m-%d}.md"
    path.write_text(render_markdown(rows))
    print(f"wrote {path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="vbinge-cli")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check-config")
    sp = sub.add_parser("sync-providers")
    sp.add_argument("--dry-run", action="store_true", help="match only; do not write to the database")
    ap = sub.add_parser("audit-providers")
    ap.add_argument("--titles", type=Path, default=REPO / "docs/audits/provider-audit-titles.yaml")
    ap.add_argument("--out", type=Path, default=REPO / "docs/audits")
    args = p.parse_args(argv)
    if args.cmd == "check-config":
        load_config()
        print("config OK")
        return 0
    if args.cmd == "sync-providers":
        return asyncio.run(sync_providers(args.dry_run))
    return audit_providers(args.titles, args.out)


if __name__ == "__main__":
    raise SystemExit(main())
