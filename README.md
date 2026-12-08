# VBinge

Private, evidence-grounded Must-Watch list for Indian streaming services (spec: *OTT Experience
Intelligence Engine v1.0.0*). Build plan: [`docs/IMPLEMENTATION_PLAN.md`](docs/IMPLEMENTATION_PLAN.md).
Status: **M0-M2 complete (M2 audit spot-check pending); M3 (jobs, scheduler, ingestion, availability) built and tested**; everything runs free on your own machine.

## Layout
`backend/` FastAPI + workers (Python 3.12+, uv) · `apps/web/` Next.js PWA · `config/` scoring, ontology,
source register, model routing · `docs/` plan, ADRs, runbooks.

## Quick start
```bash
cp .env.example .env          # fill values as milestones require them
cd backend && uv sync && cd ..
(cd apps/web && npm ci)
make check-config lint typecheck test
make dev                      # api :8000, worker, scheduler, web :3000
make bootstrap                # queue the first catalogue load (worker processes it)
```
`make test-integration` needs Docker (local pgvector Postgres); never run tests against Supabase.
