# ADR 0001: Free-tier architecture

Status: accepted (2026-12-05). Source: `docs/IMPLEMENTATION_PLAN.md` sections 1 and 1.1.

## Context
The spec (v1.0.0) describes an AWS reference deployment. The user requires everything to be free until
end-to-end testing is complete, with Supabase as the database and the app running on their own machine.

## Decision
- Modular monolith in Python (FastAPI) with three entry points: api, worker, scheduler. Next.js PWA front end.
- Supabase free project (ap-south-1): Postgres + pgvector, Auth (email OTP + single-email allowlist), Storage.
  App tables live in non-`public` schemas with RLS enabled and no anon/authenticated policies; only the
  backend connects (session pooler, port 5432).
- Postgres-backed job queue (`FOR UPDATE SKIP LOCKED`) and APScheduler guarded by an advisory lock replace
  SQS/EventBridge. Queue, storage and scheduler sit behind interfaces so AWS can be adopted later.
- Availability uses a span model (new immutable row on change; repeated identical observations extend
  `last_confirmed_at`) plus a 30-day fetch log, to stay inside 500 MB.
- LLM access via a provider-agnostic gateway over free providers; embeddings run locally.
- Evidence is text-scope only (synopsis, Wikipedia plot, trailer metadata, user notes); no craft claims
  without user-reported or future licensed evidence.
- TMDB watch providers (JustWatch data) is the availability source; Watchmode is a disabled stub.

## Consequences
- Free-tier pauses (Supabase ~7 days idle) and a powered-off machine cause stale availability; the UI must
  show "recheck required" rather than a confirmed claim (spec 6.3).
- Backups are manual (`make backup`).
- Sources stay disabled until the source-gate register is reviewed and confirmed by the user (M2).
