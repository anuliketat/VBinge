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


async def _enqueue_cli(job_type: str, key: str, payload: dict[str, object]) -> None:
    from vbinge.db.session import get_sessionmaker
    from vbinge.jobs.queue import enqueue

    async with get_sessionmaker()() as s:
        job = await enqueue(s, "catalog", job_type, key, payload, priority=4)
        await s.commit()
    print("queued" if job else "already queued for this window", job_type)


async def _dlq(replay: str | None) -> None:
    from uuid import UUID

    from sqlalchemy import text

    from vbinge.db.session import get_sessionmaker
    from vbinge.jobs.queue import replay_dead

    async with get_sessionmaker()() as s:
        if replay:
            ok = await replay_dead(s, UUID(replay))
            await s.commit()
            print("replayed" if ok else "not a DEAD job")
            return
        rows = await s.execute(
            text(
                "SELECT j.id, j.job_type, d.error_code, d.created_at, d.replayed_at FROM ops.dead_letters d "
                "JOIN ops.jobs j ON j.id = d.job_id ORDER BY d.created_at DESC LIMIT 50"
            )
        )
        for r in rows.all():
            print(*r, sep="  ")


def list_models() -> int:
    """Print each configured provider's live model list so config/models.yaml can be filled in by hand."""
    import httpx

    from vbinge.settings import get_env

    cfg, env = load_config().models, get_env()
    for name, prov in cfg.providers.items():
        base = prov.base_url or (env.ollama_base_url if name == "ollama" else None)
        key = getattr(env, prov.api_key_env.lower(), None) if prov.api_key_env else None
        if not base or (prov.api_key_env and not key):
            print(f"{name}: skipped (no base URL or API key in .env)")
            continue
        try:
            r = httpx.get(
                f"{base.rstrip('/')}/models",
                headers={"authorization": f"Bearer {key}"} if key else {},
                timeout=20,
            )
            r.raise_for_status()
            ids = sorted(m.get("id", "?") for m in r.json().get("data", []))
        except (httpx.HTTPError, ValueError) as exc:
            print(f"{name}: failed ({type(exc).__name__})")
            continue
        print(f"{name}: {len(ids)} models")
        for i in ids:
            print(f"  {i}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="vbinge-cli")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check-config")
    sub.add_parser("list-models", help="print live model ids per configured LLM provider")
    sp = sub.add_parser("sync-providers")
    sp.add_argument("--dry-run", action="store_true", help="match only; do not write to the database")
    bp = sub.add_parser("bootstrap", help="queue the catalogue bootstrap (the worker processes it)")
    bp.add_argument("--max-pages", type=int, default=10, help="discover pages per provider/media/type")
    dp = sub.add_parser("dlq", help="list dead-lettered jobs, or replay one")
    dp.add_argument("--replay", metavar="JOB_ID")
    ap = sub.add_parser("audit-providers")
    ap.add_argument("--titles", type=Path, default=REPO / "docs/audits/provider-audit-titles.yaml")
    ap.add_argument("--out", type=Path, default=REPO / "docs/audits")
    args = p.parse_args(argv)
    if args.cmd == "check-config":
        load_config()
        print("config OK")
        return 0
    if args.cmd == "list-models":
        return list_models()
    if args.cmd == "sync-providers":
        return asyncio.run(sync_providers(args.dry_run))
    if args.cmd == "bootstrap":
        key = f"manual:{datetime.now(UTC):%Y%m%d%H}"
        asyncio.run(_enqueue_cli("catalog_bootstrap", key, {"max_pages": args.max_pages}))
        return 0
    if args.cmd == "dlq":
        asyncio.run(_dlq(args.replay))
        return 0
    return audit_providers(args.titles, args.out)


if __name__ == "__main__":
    raise SystemExit(main())
