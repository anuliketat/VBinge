# VBinge — Implementation Plan

Source spec: *OTT Experience Intelligence Engine — Technical Product Specification v1.0.0 (2026-12-05)*.
Section references below (§x.y) point to that spec. This plan is the executable, free-tier adaptation of it.

---

## 0. How to execute this plan

- Work milestone by milestone (M0 → M10), in order. Each milestone has **tasks**, **files**, **tests** and **exit criteria**.
- **Stop at the end of every milestone** and report to the user: what was built, test results, anything skipped, and any keys/accounts the next milestone needs. Do not start the next milestone without the user's go-ahead.
- Ask the user whenever a decision is not covered here. Do not invent scope beyond the spec + this plan.
- Never commit secrets. All keys live in `.env` (git-ignored); `.env.example` lists names only.
- Commit at the end of each milestone (and at sensible points within it) on the development branch, then push.
- Business logic (weights, thresholds, windows) lives in `config/*.yaml`, never in prompt text or hard-coded constants (§17.2).

---

## 1. Decisions locked with the user

| Topic | Decision |
|---|---|
| Cost | **Everything free** until end-to-end testing is complete. No paid plan, no paid API. |
| Database | **Supabase** — new free project `vbinge`, region `ap-south-1`, Postgres + `pgvector`. Ask the user before creating it. |
| Runtime | API, workers, scheduler and web app run on the **user's own machine** against Supabase. Hosting is a later, optional step. |
| Auth | **Supabase Auth** (email OTP / magic link) + **single-email allowlist** (env var). Backend verifies the Supabase JWT on every route. |
| LLM | Free/open models via a provider-agnostic **ModelGateway** (OpenAI-compatible). Providers: Google Gemini free tier (primary), Groq free tier, OpenRouter `:free` models, local Ollama. Per-capability routing + fallback chain + per-provider daily budgets. |
| Embeddings | Local open-source sentence-transformers model (free, deterministic, CPU). |
| Availability | **TMDB watch-providers (JustWatch data) for region IN**. Watchmode adapter is designed-for but disabled (optional free dev plan later). |
| Evidence sources | TMDB (metadata, keywords, reviews, votes, trending, videos), **Wikipedia** (plot sections + pageviews), **Wikidata** (awards, nominations, franchise), **IMDb non-commercial datasets** (ratings/votes, personal use only), **YouTube Data API** (trailer metadata + view counts, no video), and the **user's own input**. |
| Not used | Rotten Tomatoes, Reddit, MovieNet, VACD, CinePile, MovieLens, scraping of any kind, video/audio/subtitle ingestion. |
| Plan delivery | This file, committed to the repo. |

### 1.1 Deviations from the spec (and why)

| Spec | This plan | Reason |
|---|---|---|
| AWS ECS/RDS/SQS/EventBridge/S3/CloudWatch (§3.2–3.3) | Supabase Postgres + Supabase Storage; Postgres-backed job queue (`SELECT … FOR UPDATE SKIP LOCKED`); in-process scheduler (APScheduler) with Postgres advisory lock; structured JSON logs + metrics tables | Free tier; single user. Queue/storage/scheduler sit behind interfaces so AWS can be added later. |
| Secrets Manager | `.env` on the user's machine, never in git, never sent to the browser | Free / local. |
| Watchmode as preferred availability source (§4.1) | TMDB watch providers primary; Watchmode adapter stub behind a feature flag | Free; Watchmode's free plan (2,500 credits/month) cannot sustain 12-hour refresh. |
| TMDB gives no provider deep links | Card links to the TMDB watch page (JustWatch-attributed) + provider homepage fallback | §4.2 "always retain a web-link fallback". |
| Every availability check stored as an immutable row (§4.2) | **Span model**: a new immutable observation row whenever the observed state/payload hash changes; repeated identical observations bump `last_confirmed_at` on the current span; each fetch is also logged in a compact `availability_fetch_log` with 30-day retention | Supabase free tier is 500 MB; per-check rows for ~10k titles × 2/day would exhaust it. History of every state change is still retained, nothing is overwritten. |
| Licensed video/audio/script scene analysis (§7.4, §14.2) | Text-scope only: TMDB overview + keywords, Wikipedia plot sections (`PLOT_SUMMARY_SCOPE`), trailer metadata (`TRAILER_METADATA_SCOPE`), user scene notes (`USER_REPORTED`). No sound/shot/editing claims unless the user reports them. | No free licensed media source. Spec explicitly requires coverage-limited claims. |
| Daily backups / PITR (§2.4) | Supabase free tier daily backups are not user-downloadable → add `make backup` (`pg_dump` to a local file) and document it | Free. |

---

## 2. Target architecture (free version)

```
User's machine                                         Supabase (free, ap-south-1)
┌──────────────────────────────────────┐              ┌───────────────────────────────┐
│ apps/web  (Next.js PWA, :3000)       │──auth──────▶ │ Supabase Auth (email OTP)     │
│   └─ server-side calls with JWT ─┐   │              │                               │
│ backend API (FastAPI, :8000) ◀───┘   │──SQL───────▶ │ Postgres + pgvector           │
│ backend worker  (job consumer)       │──SQL───────▶ │   schemas: catalog, avail,    │
│ backend scheduler (APScheduler)      │              │   evidence, experience, taste,│
│ local embedding model (CPU)          │              │   signals, reco, ops          │
└──────────┬───────────────────────────┘              │ Storage: private bucket       │
           │ HTTPS                                    │   raw-payloads (gzip JSON)    │
           ▼                                          └───────────────────────────────┘
 TMDB · Wikipedia/Wikimedia · Wikidata · IMDb datasets · YouTube Data API
 LLM providers: Gemini · Groq · OpenRouter · Ollama (local)
```

- **Modular monolith** (§3.1): one Python package, three entry points (`api`, `worker`, `scheduler`).
- **Supabase security**: all application tables live in **non-`public` schemas** that are not exposed through PostgREST, and RLS is enabled on every table with no anon/authenticated policies. Only the backend (direct Postgres connection) reads/writes data. The browser talks only to Next.js and Supabase Auth.
- **DB connection**: use the Supabase **session pooler** connection string (port 5432) with SQLAlchemy async + asyncpg. Do not use the transaction pooler (6543) — it breaks prepared statements.
- **Free-tier caveat**: Supabase pauses a free project after ~1 week of inactivity. Document how to resume it. If the user's machine is off for more than 24 hours, availability goes stale and the feed must honestly show "recheck required" (§6.3).

---

## 3. Tech stack

| Layer | Choice |
|---|---|
| Python | 3.12, `uv` for env/deps, `ruff` (lint+format), `mypy --strict` on `domain`/`ranking`/`contracts`, `pytest`, `pytest-asyncio`, `respx` (HTTP fixtures), `hypothesis` (score invariants) |
| API | FastAPI, Pydantic v2, `pydantic-settings` |
| DB | SQLAlchemy 2.x (async) + asyncpg, Alembic, `pgvector` Python package |
| HTTP | `httpx` (async) with a shared rate-limit/backoff/circuit-breaker wrapper |
| Scheduler | APScheduler, guarded by `pg_try_advisory_lock` |
| Embeddings | `sentence-transformers` with a small open model (e.g. a 384-dim BGE/MiniLM-class model; pick one with an MIT/Apache licence and record name+revision in `config/models.yaml`) |
| LLM client | `openai` Python SDK pointed at each provider's OpenAI-compatible base URL; JSON-schema structured output; Pydantic validation |
| Soft-DTW | Own NumPy implementation (small, testable, no heavy dependency) |
| Web | Next.js (App Router) + TypeScript + Tailwind, `@supabase/ssr` (HTTP-only cookie session), `openapi-typescript` generated client, PWA manifest |
| Local test DB | Docker `pgvector/pgvector` image for integration tests (never test against the Supabase project) |
| CI | GitHub Actions (free): lint, type check, unit, contract, integration (with service container), web build |

---

## 4. Repository layout

Adapted from Appendix C to fit this repo's root:

```
VBinge/
  apps/
    web/                          # Next.js PWA
  backend/
    pyproject.toml
    alembic.ini
    migrations/                   # Alembic versions
    src/vbinge/
      settings.py                 # pydantic-settings; reads .env + config/*.yaml
      domain/                     # entities, enums, invariants (pure, no I/O)
      contracts/                  # Pydantic API + LLM JSON schemas (versioned)
      db/                         # SQLAlchemy models, session, repositories
      adapters/
        http.py                   # rate limit, retry, backoff+jitter, circuit breaker
        tmdb/  wikipedia/  wikidata/  imdb_datasets/  youtube/  watchmode/ (stub)
      catalog/                    # identity resolution, ingestion
      availability/               # provider registry, observations, freshness
      evidence/                   # source register, documents, claims, rights gate, deletion
      experience/                 # ontology, segmentation, fingerprinting
      taste/                      # feedback, interview, motifs, profile versions
      ranking/                    # all_time, radar, quality, buzz, soft_dtw, rrf, diversity
      feed/                       # merge, feed snapshots
      explanation/                # packet builder, writer, claim validator
      llm_gateway/                # providers, routing, budgets, model_runs
      jobs/                       # queue, handlers, scheduler definitions
      api/                        # FastAPI app, routers, auth, errors, idempotency
      entrypoints/                # api.py, worker.py, scheduler.py, cli.py
    prompts/                      # versioned prompt templates (*.v1.md)
    tests/  unit/ contract/ integration/ golden/ security/ fixtures/
  config/
    scoring.v1.yaml
    ontology.v0.1.yaml
    models.yaml
    sources.yaml                  # source register (§4 gate)
    providers.in.yaml             # canonical provider keys + known aliases
  docs/
    IMPLEMENTATION_PLAN.md        # this file
    source-register.md            # human-readable licence/terms review per source
    runbooks/                     # §18.3 A/B/C + supabase-resume + backup
    adr/                          # architecture decision records
  .github/workflows/ci.yml
  docker-compose.test.yml         # local pgvector for tests
  Makefile                        # dev, test, migrate, backup, seed, audit
  .env.example
  README.md
```

Module boundaries follow §3.4 (e.g. `radar` never mutates the profile; `explanation` never invents facts). Add an import-lint test (`import-linter` or a simple AST test) that enforces these boundaries.

---

## 5. Keys and accounts the user needs (all free), by milestone

| Needed at | Item | Env var |
|---|---|---|
| M1 | Supabase project `vbinge` (created via connector after the user confirms) | `DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_JWT_SECRET` / JWKS URL, `SUPABASE_SERVICE_ROLE_KEY` (backend only, for Storage) |
| M1 | Allowlisted login email | `AUTH_ALLOWED_EMAILS` |
| M2 | TMDB API key (free developer account) | `TMDB_API_READ_TOKEN` |
| M2 | Contact string for Wikimedia User-Agent (user-supplied; Wikimedia policy asks for one) | `WIKIMEDIA_CONTACT` |
| M5 | Gemini API key (free tier) | `GEMINI_API_KEY` |
| M5 | Groq API key (free tier) — fallback | `GROQ_API_KEY` |
| M5 | OpenRouter API key (free) — optional fallback | `OPENROUTER_API_KEY` |
| M5 | Ollama installed locally — optional | `OLLAMA_BASE_URL` |
| M8 | YouTube Data API key (free quota) | `YOUTUBE_API_KEY` |

IMDb datasets, Wikipedia, Wikidata and pageviews need no key.

---

## 6. Configuration files (create in M0, filled progressively)

`config/scoring.v1.yaml` — exactly the Appendix C1 values, plus:
```yaml
version: scoring.v1
region: IN
availability: {hot_refresh_hours: 12, warm_refresh_hours: 48, stale_after_hours: 24,
               included_access_types: [SUBSCRIPTION]}
all_time:
  weights: {personal_fit: 0.65, quality: 0.25, evidence: 0.10}
  motif_fit_weights: {component: 0.30, interaction: 0.25, sequence: 0.35, narrative: 0.10}
  min_personal_fit: 0.55
  min_evidence: 0.45
  candidate_pool_size: 300            # §9.2 step 5 (200–500)
current:
  weights: {quality: 0.40, buzz: 0.30, recency: 0.15, personal_fit: 0.10, evidence: 0.05}
  min_quality: 0.65
  min_evidence: 0.50
  min_buzz_for_momentum_route: 0.60
  new_to_ott_window_days: 45
  newly_released_window_days: 90
  min_independent_source_families: 2  # §10.6; else label EARLY_SIGNAL
merge: {method: weighted_rrf, k: 60, all_time_weight: 0.60, current_weight: 0.40,
        exploration_every_n: 10, max_per_franchise_in_top10: 2}
unknown_policy: renormalize_and_penalize_confidence   # see §8.3 of this plan
```
`config/models.yaml` — per capability: ordered provider chain, model name, temperature (0 for extraction), max tokens, timeout, and per-provider daily request/token budgets. **Model names are chosen at M5 from each provider's current free-model list and recorded here** — do not hard-code from memory.

`config/sources.yaml` — one entry per source with every field required by the §4 source gate: provider, dataset/API, permitted purpose, commercial status, attribution text, cache/retention rule, derivative-data rights, AI-processing rights, deletion obligations, rate limits, reviewer, reviewed_at, `enabled`. **The adapter factory refuses to build any adapter whose source entry is missing, disabled or has an incomplete gate.** The executing session fills in facts by reading each source's current terms page (Appendix A URLs + Wikimedia/Wikidata/IMDb/YouTube terms) and the user is asked to confirm before `enabled: true`.

`config/ontology.v0.1.yaml` — feature keys from §7.2, namespaced: `affective.*`, `cognitive.*`, `narrative.*`, `craft.*`, `relational.*`, `context.*`. Each key: description, value type (intensity 0..1 / bool / categorical), which **evidence scopes may assert it** (e.g. `craft.cross_cutting` only from `USER_REPORTED` or a future licensed video scope; never from synopsis).

---

## 7. Milestones

### M0 — Repository scaffold & tooling  *(no keys needed)*

Tasks
1. Create the layout in §4; `backend/pyproject.toml` with uv; `apps/web` via `create-next-app` (TS, App Router, Tailwind, ESLint).
2. Makefile targets: `dev` (api+worker+scheduler+web), `test`, `test-integration`, `lint`, `typecheck`, `migrate`, `backup`, `openapi` (export schema + regenerate TS client).
3. `docker-compose.test.yml` with `pgvector/pgvector:pg16`.
4. `settings.py` loading `.env` + YAML configs, validated by Pydantic (fail fast on missing/invalid config).
5. Structured JSON logging with `request_id`/`trace_id`/`run_id`/`job_id` context vars; redaction filter for secrets and free text (§15.1).
6. CI workflow: ruff, mypy, pytest unit+contract, integration with Postgres service container, `next build`.
7. Write the config files from §6 (ontology keys and source register entries filled as far as possible; all sources `enabled: false`).
8. `docs/adr/0001-free-tier-architecture.md` capturing §1.1.

Exit: `make lint typecheck test` green locally and in CI; empty FastAPI `/healthz` and Next.js page render.

---

### M1 — Supabase project, schema, auth  *(spec P1 part)*

Tasks
1. **Ask the user**, then create Supabase project `vbinge` (free, `ap-south-1`) via the Supabase connector; enable `vector` extension. User copies connection details into `.env`.
2. Alembic migrations for all schema groups in §13.1, as real Postgres schemas: `catalog`, `availability`, `evidence`, `experience`, `taste`, `signals`, `reco`, `ops`. Use the representative DDL in §13.3 as the base and add:
   - all foreign keys, `created_at`/`updated_at` + trigger, version columns (§13.2);
   - `catalog.media_titles.identity_status` ∈ {VERIFIED, NEEDS_REVIEW, QUARANTINED};
   - `availability.observations` span columns: `first_observed_at`, `last_confirmed_at`, `ended_at`, `state` (§6.3 states), `payload_hash`, `raw_payload_ref`; `availability.fetch_log` (30-day retention);
   - `availability.providers`, `provider_aliases` (vendor, vendor_provider_id, effective_from/to, verified_at);
   - `evidence.sources` mirrors `config/sources.yaml` (synced on startup), `evidence.documents`, `evidence.claims`, `evidence.document_deletions` (tombstones);
   - `experience.content_units` (parent_unit_id, unit_type, ordinal, start/end optional for text-scope units, `evidence_scope`), `experience.observations` (layer OBSERVED|AFFECTIVE_POTENTIAL|USER_REPORTED), `experience.fingerprints` (+ `embedding vector(384)`), `fingerprint_evidence_links`, `ontology_concepts` (incl. PROPOSED concepts);
   - `taste.*` per §8.3 incl. `profile_versions` (immutable snapshots as JSONB + version int), `interview_proposals` (pending patches);
   - `signals.quality_observations/aggregates`, `signals.buzz_observations/aggregates`, `signals.popularity_snapshots`;
   - `reco.runs`, `reco.candidates` (§13.3), `reco.engine_rankings`, `reco.feed_items`, `reco.explanation_claims`;
   - `ops.jobs` (queue), `ops.job_attempts`, `ops.dead_letters`, `ops.model_runs`, `ops.provider_cursors`, `ops.api_usage`, `ops.audit_events`, `ops.feature_flags`, `ops.scoring_configs`, `ops.idempotency_keys`.
   - Indexes from §13.2. HNSW index on fingerprint embeddings, scoped per `fingerprint_version` (partial index).
   - `ALTER TABLE … ENABLE ROW LEVEL SECURITY` on every table, no policies; `REVOKE ALL` from `anon`/`authenticated` on these schemas.
3. Every migration has a working `downgrade()` (§17.2).
4. Auth:
   - Web: `@supabase/ssr` email-OTP login page; session in HTTP-only, Secure, SameSite=Lax cookies; Next.js middleware protects all routes.
   - Web → API calls happen **server-side** (route handlers / server components) with the user's access token as Bearer. The browser never holds API secrets.
   - API: dependency that verifies the Supabase JWT (signature, `exp`, `aud`, issuer), checks the email against `AUTH_ALLOWED_EMAILS`, then maps to `taste.user_profiles` (create on first login). `profile_id` is **never** taken from the client (§15.1).
   - CSRF: mutations require `Origin` header matching the app origin + idempotency key.
5. API skeleton: `/api/v1` router, error contract (§12.4) with stable codes, request-id middleware, idempotency-key middleware for mutations (store response by `(profile_id, key)`).

Tests: migration up/down/up on test DB; RLS check (anon role cannot select); JWT verification (valid, expired, wrong audience, non-allowlisted email → 403); IDOR test (cannot reach another profile_id); error contract shape.

Exit: user can log in on the web app with their email; `/api/v1/profile` returns an empty profile; non-allowlisted email is rejected.

---

### M2 — Source adapters & provider registry  *(spec P0)*

Tasks
1. `adapters/http.py`: per-source token-bucket rate limit, bounded retries with exponential backoff + jitter, honour `Retry-After` on 429, stop on 401/403 and mark the connector `CREDENTIAL_INVALID` (keep last good data), circuit breaker per source, timeouts (§6.4, §15.3). Records `ops.api_usage`.
2. Raw payload store: gzip JSON to Supabase Storage private bucket `raw-payloads/<source>/<yyyy-mm-dd>/<hash>.json.gz`; content hash = SHA-256 of canonical JSON. Quarantine path for schema-drift payloads. Retention job (30 days unless the payload backs an evidence document).
3. **TMDB adapter** (Pydantic response models with `extra="forbid"` on fields we depend on; tolerate extra unknown fields elsewhere but log them):
   - configuration, `/watch/providers/{movie|tv}?watch_region=IN`, `/watch/providers/regions`;
   - `/discover/{movie|tv}` with `watch_region=IN`, `with_watch_providers`, `with_watch_monetization_types`;
   - details with `append_to_response=external_ids,keywords,credits,videos,release_dates|content_ratings,reviews,watch/providers`;
   - `/trending/{movie|tv}/{day|week}`, `/{movie|tv}/changes`.
   - Attribution text for TMDB and JustWatch exposed to the web footer and the title page.
4. **Wikidata adapter**: entity lookup by QID (TMDB `external_ids.wikidata_id`); extract enwiki sitelink, awards received (P166), nominations (P1411), director (P57), part of series (P179), based on (P144). SPARQL only for batch lookups, with the endpoint's rate rules respected.
5. **Wikipedia adapter**: plot section extraction via MediaWiki Action API (`action=parse`, locate "Plot"/"Synopsis"/"Premise" section), returns paragraphs in order with revision ID (store revision ID + CC BY-SA attribution + URL). Pageviews REST API (per-article daily views). User-Agent: `VBinge/0.1 (personal non-commercial; <WIKIMEDIA_CONTACT>)`.
6. **IMDb datasets adapter**: download `title.ratings.tsv.gz` (and `title.basics` only if needed for disambiguation) to a temp dir; stream-filter to IMDb IDs present in our catalogue; never persist the full dataset; personal-use flag in the source register.
7. **YouTube adapter**: `videos.list?part=snippet,statistics` for YouTube trailer keys from TMDB `videos` (batched, 50 IDs per call, 1 quota unit). Metadata only.
8. **Watchmode adapter**: interface + stub, disabled.
9. Provider registry bootstrap job `provider_registry_sync`: fetch TMDB IN providers, match to canonical keys `NETFLIX, PRIME_VIDEO, ZEE5, APPLE_TV_PLUS, JIOHOTSTAR` via `config/providers.in.yaml` alias lists (e.g. Hotstar/JioHotstar/Disney+ Hotstar; Apple TV+/Apple TV Plus). Unmatched or multiply-matched → flag and alert, never auto-remap (§6.2). Persist with effective dates.
10. **30-title provider audit** script (`make audit-providers`): the user supplies ~30 known titles across the five services (6 each); the script prints TMDB IN availability per title for the user to verify by hand; results saved to `docs/audits/provider-audit-<date>.md` with false positives/negatives.
11. Fill `docs/source-register.md` + `config/sources.yaml` from current terms pages; ask the user to confirm and enable each source.

Tests: contract tests per adapter using recorded fixtures (respx); 429/5xx/401/malformed/partial-outage behaviour (§6.4); alias mapping (each canonical key maps to exactly one vendor ID); disabled source cannot be constructed.

M2 build notes (found against live TMDB): `watch_region=IN` on `/watch/providers/movie` returns an empty list, so the
adapter fetches the full list and filters on `display_priorities`; aliases are matched exactly because TMDB also lists
"Netflix Kids", "Apple TV Store" (rent/buy) and "Amazon Prime Video with Ads"; unmapped look-alikes are reported as
review hints, never auto-mapped.

Terms decision (ADR 0002): TMDB text is never sent to an LLM or embedded; M6/M8 evidence comes from Wikipedia plots,
Wikidata, user notes only; TMDB data is re-fetched within 6 months; YouTube counts are not used in scores.

Exit (spec P0): all five providers map to TMDB IN provider IDs; provider audit written; source register confirmed by user; no blocked critical data dependency.

---

### M3 — Catalogue ingestion, identity, availability, jobs  *(spec P1)*

Tasks
1. **Job system** (`jobs/`): `ops.jobs` table queue; dequeue with `FOR UPDATE SKIP LOCKED`; at-least-once semantics; idempotency key = `source_id + source_version/hash + target_id + pipeline_version` (§2.4); bounded attempts → `ops.dead_letters` with error code + attempt history + payload ref; replay CLI. Separate named queues with concurrency limits (bulkhead): `catalog`, `availability`, `signals`, `analysis`, `reco`.
2. **Scheduler**: APScheduler jobs from §6.2 (provider_registry_sync weekly; catalog_delta_sync daily; availability_refresh_hot 12h; availability_refresh_warm 48h; release_calendar_sync daily; quality_refresh daily/weekly; trend_collect 6h; availability_reconcile weekly). Global run guarded by `pg_try_advisory_lock`. On startup, run any job whose last successful run is older than its interval (catch-up, once).
3. **Catalogue bootstrap**: for each subscribed/required provider, paginate TMDB discover (movie + tv, `watch_region=IN`) → candidate TMDB IDs; fetch details only for titles not yet ingested or changed (§6.1 step 6).
4. **Identity resolution** (§5.2): exact external-ID match (namespace known) is authoritative; otherwise normalized title + year + media type + original language + director as secondary; ambiguous → `NEEDS_REVIEW`, excluded from cross-source joins until resolved. Remakes/same-name titles never auto-merged. Merge decisions are versioned and reversible (`catalog.merge_decisions`). Admin CLI to resolve.
5. **Availability observations**: normalize TMDB monetization types → `SUBSCRIPTION` (flatrate), `FREE`, `FREE_WITH_ADS` (ads), `RENT`, `BUY`, else `UNKNOWN`. Span model (§1.1). Freshness state machine (§6.3) implemented as a pure function of (last_confirmed_at, now, last fetch result): `FRESH_AVAILABLE` only if confirmed < 24h. A failed refresh never refreshes a timestamp. A provider missing from a partial response → `UNKNOWN`, not `REMOVED`.
6. **First-seen tracking** for "new to OTT": record `first_observed_on_provider_at`; titles present at bootstrap get `arrival_known=false` so they are **never** labelled "new" (avoids a false flood of "new" on day one). Also ingest TMDB release dates type 4 (digital) for IN where present.
7. **Eligibility view** (`reco.eligible_titles_v`): identity VERIFIED + ≥1 fresh SUBSCRIPTION observation on a user-subscribed provider + not hidden/completed/disliked/abandoned.
8. Catalogue delta sync via TMDB changes endpoints + weekly reconciliation.
9. Storage budget guard: nightly job reports DB size; warn at 350 MB, stop non-critical ingestion at 450 MB.

Tests: duplicate delivery of the same job is a no-op (§16.4 last bullet); stale state never `FRESH`; rent/buy-only excluded from default feed (§16.4); remake not joined to wrong row (§16.4); partial provider outage keeps other providers visible (§16.4); DLQ + replay.

M3 build notes
- Access types counted as available by default: SUBSCRIPTION, FREE_WITH_ADS, FREE (owner decision, 2026-12-08). RENT/BUY are stored but never eligible.
- "Amazon Prime Video with Ads" (TMDB 2100) is a VARIANT alias of PRIME_VIDEO (`provider_aliases.alias_kind`), not a separate provider; one Prime span results.
- Bootstrap pages TMDB discover in popularity order, capped by `max_pages` per provider/media/type (default 10 = 200 titles each) to stay inside the free tier. Raise it with `make bootstrap MAX_PAGES=N`.
- Deferred: TMDB digital release dates (type 4) and director-based identity checks (credits are not stored yet); `release_calendar_sync`, `quality_refresh` and `trend_collect` schedules arrive with M7 and M9.
- Live smoke run (real TMDB, scratch DB): 373 jobs, 0 failures, 336 titles, 541 spans, 22 MB; no span flagged as a new arrival (bootstrap titles are never labelled new).

Exit: catalogue for the five services in IN is ingested; availability refreshes on schedule; stale and unknown states are correct.

---

### M4 — Core API + web app: catalogue, subscriptions, watch state, feedback  *(spec P1 exit)*

API (§12.1)
- `GET /api/v1/profile`, `PUT /api/v1/profile/subscriptions` (returns effective eligibility counts), `PUT /api/v1/profile/constraints` (languages, hard exclusions — only user-set ones are hard, §8.4).
- `GET /api/v1/titles?query=` (search over ingested catalogue; fallback TMDB search → enqueue ingestion), `GET /api/v1/titles/{id}` (metadata, external IDs, current availability with freshness, experience coverage, quality evidence, source links + attributions).
- `POST /api/v1/feedback` with event types from §12.3 (`SAVED, SKIPPED, ALREADY_WATCHED, STARTED, COMPLETED, LIKED, LOVED, DISLIKED, NOT_FOR_ME, HIDDEN`), optional rating, reason, content_unit_id, note; idempotency key. Watch-state transitions follow §12.3 / FR-004 — **COMPLETED never implies LIKED**.
- `POST /api/v1/admin/jobs`, `GET /api/v1/admin/jobs/{id}` (§12.1; no secrets or raw payloads in responses).
- `GET /api/v1/profile/export`, `DELETE /api/v1/profile` (privacy, §15.1).
- `make openapi` regenerates the TS client; contract test checks the committed client is up to date.

Web
- Login, Settings (subscribed services, languages, exclusions), Search, Title detail (with evidence drill-down + attribution), Watchlist, Admin (jobs, DLQ, source status, budgets).
- Availability badge states: "Streaming now on X (checked N h ago)", "Availability needs recheck", "Unknown". Status is never shown by colour alone (§2.4).
- Accessibility: semantic headings, keyboard navigation, poster alt text, contrast.

Tests: API contract tests; feedback idempotency; "completed but disliked" stays non-positive (§16.4); Playwright smoke test (login stubbed in test mode, search, view title, mark watched).

Exit (spec P1): user can search and see accurate current subscription availability for all five providers; false positives audited (re-run audit script).

**M4 status (built, tested locally):** all API routes above plus `GET /watchlist`, `GET /admin/status`, the `catalog_search_ingest` job (search with few hits queues a TMDB lookup, deduplicated per query per day) and the `ops.api_usage` flush. Web pages: Search, Title detail, Watchlist, Settings (with data export), Admin. Known gaps: the TMDB logo file is not added (attribution text is in the footer; the logo must come from TMDB's brand page), no poster alt-text yet because posters are not rendered, and the Playwright smoke test is deferred (it needs a login bypass that must not live in production code). Experience/quality sections show an honest "not collected yet" until M6+.

---

### M5 — LLM gateway & taste model  *(spec P2)*

LLM gateway (§14.1, §14.3–14.5)
1. `ModelGateway.run(capability, input_model, output_schema)` → validated Pydantic output + `ops.model_runs` row (provider, model, prompt_id/version, schema_version, ontology_version, params, input hash, output hash, tokens, latency, retries, validation status, cost=0).
2. Providers: Gemini, Groq, OpenRouter, Ollama — all through the OpenAI-compatible client with per-provider base URL. Capability routing + fallback chain from `config/models.yaml`. Before writing model names, the executing session checks each provider's current free model list and confirms choices with the user.
3. Structured output: request JSON-schema output where supported; always validate with Pydantic (`extra="forbid"` on critical payloads, bounded floats, no NaN/inf, unknown ontology keys only as `proposed_concepts`). One constrained repair attempt, then quarantine (§14.3).
4. Prompt-injection boundary: retrieved text is wrapped in clearly delimited data blocks; system prompt states it is data; strip instruction-like patterns from source text (§14.3).
5. Budgets: per-provider daily request/token caps tracked in `ops.api_usage`; free-tier 429s fall through the chain; when all chains are exhausted, non-critical analysis pauses and an admin alert is raised (§14.5). Interactive (interview) capability has its own reserved budget so batch work never starves it.
6. Cache by `(source_hash, model, prompt_version, schema_version)`.
7. Privacy: send only minimal, pseudonymized payloads; no profile IDs or emails to providers; private notes only to providers whose terms the user has accepted (flag in `config/models.yaml`, §15.1).

Taste model (§8)
1. Onboarding flow (§8.1): collect 8–12 anchor titles (3–5 strong positives, 2–3 negative/neutral contrasts) via title search + free text.
2. Interview loop (§8.2) via `POST /api/v1/profile/interactions`: resolve title → ask whole-title vs specific sequence → LLM proposes extraction (separating user-stated facts from hypotheses, each linked to the user's own words) → at most one follow-up question → pending `interview_proposal` returned.
3. **Question selection is deterministic** (§8.5): compute `question_value = uncertainty_reduction × recommendation_impact − interaction_cost` over unresolved attributes; ask only above the threshold; the LLM only phrases the chosen question.
4. `POST /api/v1/profile/confirm`: user accepts/edits/rejects → new immutable `profile_version`; motifs (`PROPOSED → CONFIRMED`), preference features (SEEK/AVOID/CONDITIONAL), interactions (SYNERGY/ANTAGONISM/CONDITIONAL), temporal motifs, constraints. Only confirmed or explicit evidence changes the stable profile.
5. Profile rules (§8.4) encoded as unit-tested pure functions: completion ≠ preference; explicit > inferred; independent motifs never averaged; inferred avoidances are soft only; "not for me" without a reason only affects that title.
6. Post-watch debrief (§1.3 step 4): after LOVED / NOT_FOR_ME, offer a short debrief through the same interview endpoint.
7. Web: Taste interview chat panel; Profile page showing motifs, features, interactions, constraints with **confirmed vs uncertain shown separately**, and edit/reject controls.
8. Golden set scaffold (§16.2): `tests/golden/anchors.yaml` (private; git-ignored real data, committed example only), recording the user's own assessments.

Tests: gateway fallback on 429/timeout; schema-invalid output → repair → quarantine; injection fixture ("ignore previous instructions…" inside a review) does not change output structure; profile mutation never happens without confirmation; Inception-like and Fast Five-like motifs remain two separate motifs (§16.4 first bullet).

Exit (spec P2): user can explain why they loved/disliked anchors; profile shows confirmed and uncertain signals separately; profile versions are immutable.

**M5 status (built, tested against fakes; no real model call has been made):** `llm_gateway/` (OpenAI-compatible client, chain fallback on 429/timeout, budgets in `ops.api_usage` with an interactive reserve, one repair then quarantine, cache, privacy filter, injection boundary, `ops.model_runs` row per call); `taste/` (pure profile rules, deterministic question selection, interview, immutable versions via migration 0010, applied to Supabase); `POST /profile/interactions`, `POST /profile/confirm`, `GET /profile/anchors`, fuller `GET /profile`; web Taste and Profile pages; `make list-models`; golden-set scaffold. **Before first use:** put API keys in `.env`, run `make list-models`, replace every `TODO_SELECT_MODEL` in `config/models.yaml`. Until then the interview returns a clear 503. Known gaps: confirmed motifs cannot yet be retired or edited after saving (only proposals can be edited/discarded), interactions between features are not extracted yet, temporal motifs wait for M6 scene data, and the titles-only fallback for private notes is a clear error rather than a structured questionnaire (not reachable while all providers are marked private-notes-OK).

---

### M6 — Evidence store & experience fingerprints  *(spec P3, text-scope)*

1. **Rights gate** (§14.2 step 1): every analysis input must reference an `evidence.documents` row whose source has `ai_processing_allowed=true`; otherwise the job refuses to run.
2. Evidence documents: TMDB overview + keywords (`SYNOPSIS_SCOPE`), Wikipedia plot paragraphs with revision ID (`PLOT_SUMMARY_SCOPE`), trailer metadata (`TRAILER_METADATA_SCOPE`), user notes (`USER_REPORTED`). Store permitted text + hash + URL + licence/attribution + collected_at.
3. **Hierarchical text pipeline** (§14.2 adapted):
   - Segmentation: Wikipedia plot paragraphs → ordered `SEQUENCE` units (ordinal only, no timestamps; `start_ms/end_ms` null for text scope); synopsis-only titles get a single `TITLE` unit.
   - Sequence pass (LLM): per sequence, narrative mechanics (`narrative.*`), relational (`relational.*`), cognitive (`cognitive.*`) observations with evidence spans (paragraph + char offsets), and affective **potential** (L2) with confidence. Only ontology keys allowed for that scope (e.g. no `craft.*` from plot text).
   - Title pass: experience arc across ordered sequences (temporal motif vector sequence), variability, notable sequences — never a single emotion (§14.2 step 6).
   - Validation: schema, evidence-span existence (span text must occur in the cited document), contradiction checks, confidence scoring; low-confidence → unknown.
   - Persist immutable `fingerprint_version` with `coverage_ratio` and `evidence_confidence` from a deterministic coverage table (§7.4): synopsis-only low; plot-summary medium for narrative/cognitive, none for craft; user-reported scene notes high for that user's motif evidence.
4. L3 (user response) lives in `taste`, never in `experience` (§7.1).
5. Embeddings: local model over a canonical text rendering of the fingerprint feature summary (not raw copyrighted text); stored per fingerprint version.
6. Prioritized analysis queue (§14.5): user anchors → high-quality eligible titles → new arrivals → trending; daily budget from `config/models.yaml`.
7. Evidence viewer in the web title page: each claim → scope label, source, URL, observed date, confidence (FR-013).
8. Human review tooling (§16.5): admin page to sample fingerprints, mark claims supported/unsupported, store corrections as labelled eval data, bump fingerprint version on material correction.

Tests: rights gate refusal; craft claim from plot text rejected; evidence span mismatch rejected; idempotent re-run produces no duplicate fingerprints; character emotion vs audience potential kept separate (fixture).

Exit (spec P3): ≥30 anchor/candidate titles have evidence-backed multi-level fingerprints; user has reviewed a sample and it passes.

---

### M7 — Quality consensus (shared by both engines)  *(§9.5, §10.6)*

1. Source families: `TMDB_AUDIENCE` (vote_average, vote_count), `IMDB_AUDIENCE` (rating, votes), `WIKIDATA_AWARDS` (awards/nominations from a configured list of major awards incl. Indian national/film awards). Each family is independent.
2. Calibrate each source score to 0..1 within cohorts (format × original language × release era; genre only when the cohort is large enough). Shrink low-sample scores toward the cohort prior (Bayesian average). Robust weighted aggregate (weighted median). `source_weight = reliability × rights_status × freshness × independence`.
3. `Q_confidence = f(sample_size, source_count, independence, freshness, dispersion, title_match_confidence)` — deterministic, unit-tested.
4. Review themes: TMDB user reviews → LLM aspect extraction ("source X praises Y", §10.4) with evidence spans; stored as claims, never as facts.
5. Consensus labels: ≥2 independent families positive → eligible for "strong reviews"; one family → `EARLY_SIGNAL` with lowered confidence (§10.6). Thresholds configurable per language/market.

Tests: one anomalous source cannot dominate; low-sample shrinkage; single-source → EARLY_SIGNAL (§16.4); NEEDS_REVIEW identity excluded.

---

### M8 — All-time personal engine  *(spec P4)*

1. Eligibility (§9.1) via `reco.eligible_titles_v` + minimum evidence threshold; watch-later shown separately.
2. Retrieval paths (§9.2), each recorded per candidate: (a) pgvector ANN over fingerprint embeddings per active positive motif; (b) structured SQL over narrative/cognitive feature intensities; (c) quality-ranked set; (d) creator/genre/language as secondary. Union → dedupe → reject ambiguous identity / stale availability → "analysis incomplete" goes to the backfill queue, not the list → top-N pool (config, default 300).
3. Per-motif components (§9.3), each a pure function returning `(value ∈ [0,1] | UNKNOWN, confidence)`:
   - C: weighted feature utility over SEEK/AVOID strengths.
   - I: interaction utility over explicit pairs/triples (SYNERGY/ANTAGONISM/CONDITIONAL).
   - T: `exp(-soft_dtw(motif.sequence, candidate.sequence)/tau_m)` with subsequence alignment and allowed skips (own NumPy soft-DTW).
   - N: narrative/craft structured match.
   - **Unknown policy** (spec "unknown is not zero"): if a component is UNKNOWN, renormalize the remaining motif weights and multiply `fingerprint_confidence` by the available weight share. Persist which components were unknown.
4. `personal_fit = max_m motif_fit(m,c) × motif_confidence(m,c)`; keep the winning motif and runner-ups (§9.3).
5. `A(c) = 0.65·personal_fit + 0.25·quality + 0.10·evidence_confidence`; display gates per §9.6; weak quality → label "promising personal match"; editorial-quality override separately labelled.
6. Persist `reco.runs` (input snapshot refs, scoring config version, profile version, fingerprint versions, model/prompt versions) + `reco.candidates` with full score breakdown (§2.4 traceability). Reproducibility test: re-running a run from its snapshot gives identical ranks (§1.2).
7. Utility learning (§9.4) is **designed but disabled**: pairwise logistic model with per-motif θ and priors behind a feature flag; enabled only when ≥ the configured number of labelled comparisons exists and held-out pairwise accuracy ≥ 70%.
8. Optional LLM "candidate judge" (§14.1) as secondary evidence only — off by default to save free quota.

Tests (exact fixtures, §16.1): score formulas; max-over-motifs (strong fit to one motif not penalized by the other, §16.4); high-genre-similarity/weak-sequence ranks below cross-genre/strong-motif (§16.4); unknown ≠ zero; reproducibility; baseline comparison harness (genre/embedding-only vs ours) over the golden set.

Exit (spec P4): blind evaluation on the golden set beats the genre/embedding-only baseline; pairwise target met or reported as provisional with sample size.

---

### M9 — Current radar  *(spec P5)*

1. Discovery routes (§10.1): NEW_TO_OTT (first observed on a subscribed provider within 45 days and `arrival_known=true`), NEWLY_RELEASED (original release within 90 days and available now), MOMENTUM, RESURFACING (labelled as such, never "new").
2. Buzz signals (§10.3) from **independent source families**: Wikipedia pageviews (daily), YouTube trailer view-count deltas (6-hourly snapshots), TMDB popularity/trending snapshots (own time series), TMDB review count growth. Per family: volume, 7d-vs-prior-7d and 30d-baseline log-ratio with smoothing + winsorization, minimum absolute count or `EARLY_SIGNAL`, persistence across consecutive windows, source-diversity entropy, aggregate concentration discount (never per-person).
3. Recency score from arrival/release dates (config windows).
4. `R(c)` and gate exactly as §10.5; high momentum + mixed reviews → excluded, optionally to a "watch the conversation" tray (separate API field, not in the feed).
5. Card must say plainly when personal fit is moderate (§10.5 last paragraph).

Tests: viral title with mixed reviews fails the gate (§16.4); one-day spike ≠ "gaining popularity"; low base rate does not create absurd momentum; bootstrap titles never flagged NEW_TO_OTT.

Exit (spec P5): false-hype filtering works on fixtures; new-to-OTT dates and current availability validated against real data for a sample.

---

### M10 — Unified feed, explanations, hardening  *(spec P6)*

1. Merge (§11.1): weighted RRF (0.60/0.40, k=60), both engine rankings persisted; exploration slot 1-in-10 for high-confidence out-of-motif discoveries; hard exclusions always win.
2. Diversity (§11.2): collapse provider duplicates into one card with multiple badges; collapse editions; ≤2 per franchise in top 10 (Wikidata P179 + TMDB collection); deterministic MMR over fingerprint embeddings; keep multiple motifs on page one; **never pad with weak candidates**.
3. Feed snapshots: precomputed by `recommendation_build` job after profile/availability/signal changes; `GET /api/v1/home` serves the latest snapshot (p95 ≤ 2.5 s, no LLM on the request path); availability freshness is re-evaluated at read time and badges downgrade to "recheck" if the snapshot aged past 24 h; fallback to last good snapshot with stale flags (§15.3).
4. Explanations (§11.3–11.4):
   - Packet builder: metadata, score breakdown, winning motif, evidence IDs, permitted snippets, availability record.
   - Writer (LLM) returns versioned JSON: verdict labels, `why_good`, `why_you`, `why_now`, each sentence with claim IDs.
   - Validator: every sentence's claim IDs must exist in the packet and support the claim type; AVAILABILITY claims require fresh observations; PERSONAL_MATCH claims require confirmed motifs; unsupported sentences removed or rewritten as explicit hypotheses; trailer/plot-scope wording enforced ("The plot summary suggests…"); spoiler-level text hidden by default.
   - Deterministic fields not written by the LLM: confidence band (High/Medium/Low from coverage + agreement), personal-fit band (Strong/Good/Uncertain — no numeric probability until calibrated, §16.3), availability block, labels.
   - Template fallback if the LLM budget is exhausted (still evidence-only).
5. Home page UI (§1.3): single ranked list, provider badges + access type + freshness, labels, why-sections, confidence, evidence drill-down, fast feedback buttons ("Watched", "Loved it", "Liked it", "Not for me", "Not interested", "Already watched", "Why this recommendation?"), filters (provider, access type).
6. Source deletion (§15.2): deletion job purging documents, claims, snippets, fingerprints derived from them, embeddings and cached explanations; tombstone only; `deletion_job_lag` metric. (Wikipedia revisions and TMDB items can disappear — handle on refetch.)
7. Observability (§15.4): metrics in `ops.metrics` + admin dashboard page: availability_freshness_ratio, provider_mapping_coverage, identity_conflict_count, analysis_coverage_ratio, fingerprint_validation_failure_rate, evidence_claim_support_rate, feedback rates, API error/429 rates, model latency/tokens, queue age/DLQ size, deletion lag, DB size.
8. Runbooks in `docs/runbooks/`: A (availability drift), B (recommendation regression), C (unsupported explanation), Supabase resume after pause, backup/restore.
9. Security pass (§16.1): auth bypass, CSRF, IDOR, XSS (sanitize any rendered text), prompt injection, secret leakage in logs, deletion propagation. Run the security-review tooling and fix critical/high.
10. Evaluation report: Precision@10, nDCG@10, pairwise accuracy, availability precision (manual audit ≥98%), claim support rate (100% factual, ≥95% experiential) on the golden set, with sample sizes and "preliminary" labels where small (§16.3).

Tests: every §16.4 must-pass scenario has a named test (map in `tests/ACCEPTANCE.md`); invented director/quote/date/provider rejected by the validator; stale availability never shown as "streaming now"; feed shows fewer items instead of weak ones.

Exit (spec P6): all §16.4 scenarios pass; no open critical/high issues; runbooks exist; end-to-end free-tier run works on the user's machine.

---

## 8. Cross-cutting rules (apply in every milestone)

1. **The LLM is never the source of facts** (§1.2). Models cannot create availability, external IDs, ratings, review counts or dates (§14.3).
2. **Unknown is not zero** — missing data lowers confidence, never becomes a neutral score.
3. **Reproducibility** — every run persists config version, profile version, fingerprint versions, prompt/model versions and input hashes.
4. **Idempotency** — every job and mutation is safe to run twice.
5. **Rights gate** — no source used unless enabled in the source register; attribution shown wherever its data is displayed.
6. **Privacy** — no raw private notes, reviews or plot text in logs; export + delete supported; minimal payloads to LLM providers.
7. **Definition of done** (§17.2) checked for every feature: tests, migration with rollback, contract updated, logging/metrics, privacy/rights review, feature flag for model/scoring changes, labels match evidence and freshness.

---

## 9. Free-tier budget notes

| Resource | Limit to respect | Strategy |
|---|---|---|
| Supabase DB | 500 MB | Span-model availability, no full IMDb dump, raw payloads in Storage with retention, size guard job |
| Supabase Storage | 1 GB | gzip, 30-day retention for non-evidence payloads |
| Supabase inactivity pause | ~7 days | Runbook to resume; scheduler catch-up on start |
| TMDB | ~40–50 req/s soft limit | Token bucket well below; details only for new/changed titles |
| Free LLM tiers | Daily request/token caps (vary by provider) | Multi-provider fallback, caching, prioritised queue, analysis spread across days, reserved interactive budget |
| YouTube Data API | 10,000 units/day | Batched `videos.list` (1 unit per 50 IDs), radar candidates only |
| Wikimedia | Polite use, User-Agent with contact | Low concurrency, batch pageviews per article |

---

## 10. Open items to confirm during execution

1. Exact free model names per capability (M5) — confirm with the user after checking each provider's current free list.
2. The 30 audit titles (M2) and 8–12 anchor titles (M5) — supplied by the user.
3. Language preferences and hard exclusions — set by the user in Settings (M4).
4. Major-award list for Wikidata quality family (M7) — propose a default, user confirms.
5. Whether to move to free hosting (Vercel + a free API host + Supabase `pg_cron`) after M10.
