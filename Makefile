.PHONY: bootstrap dlq dev test test-integration lint typecheck migrate backup openapi check-config sync-providers audit-providers list-models
BACKEND = uv run --directory backend
DB_TEST_URL ?= postgresql+asyncpg://postgres:postgres@localhost:54329/vbinge_test

check-config:
	$(BACKEND) python -m vbinge.entrypoints.cli check-config

sync-providers:  ## map TMDB IN providers to the 5 canonical keys (needs TMDB source enabled + DATABASE_URL)
	$(BACKEND) python -m vbinge.entrypoints.cli sync-providers

MAX_PAGES ?= 10
bootstrap:  ## queue the catalogue bootstrap; the worker (make dev) processes it. e.g. make bootstrap MAX_PAGES=5
	$(BACKEND) python -m vbinge.entrypoints.cli bootstrap --max-pages $(MAX_PAGES)

dlq:  ## list dead-lettered jobs; replay one with: make dlq ARGS="--replay JOB_ID"
	$(BACKEND) python -m vbinge.entrypoints.cli dlq $(ARGS)

audit-providers:  ## TMDB availability for the titles in docs/audits/provider-audit-titles.yaml
	$(BACKEND) python -m vbinge.entrypoints.cli audit-providers

list-models:  ## live model ids per LLM provider (needs keys in .env); pick from these for config/models.yaml
	$(BACKEND) python -m vbinge.entrypoints.cli list-models

dev:  ## api + worker + scheduler + web (Ctrl-C stops all)
	@trap 'kill 0' INT TERM EXIT; \
	 ($(BACKEND) python -m vbinge.entrypoints.api) & \
	 ($(BACKEND) python -m vbinge.entrypoints.worker) & \
	 ($(BACKEND) python -m vbinge.entrypoints.scheduler) & \
	 (cd apps/web && npm run dev) & \
	 wait

test:
	$(BACKEND) pytest

test-integration:
	docker compose -f docker-compose.test.yml up -d --wait
	cd backend && DATABASE_URL=$(DB_TEST_URL) uv run pytest -m integration; \
	  rc=$$?; docker compose -f ../docker-compose.test.yml down; exit $$rc

lint:
	$(BACKEND) ruff check . && $(BACKEND) ruff format --check .
	cd apps/web && npm run lint

typecheck:
	$(BACKEND) mypy
	cd apps/web && npx next typegen && npx tsc --noEmit

migrate:  ## needs DATABASE_URL (M1)
	$(BACKEND) alembic upgrade head

backup:   ## pg_dump of the Supabase DB to ./backups (needs DATABASE_URL and pg_dump)
	@test -n "$$DATABASE_URL" || (echo "DATABASE_URL not set" && exit 1)
	@mkdir -p backups
	pg_dump "$$(echo $$DATABASE_URL | sed 's#+asyncpg##')" --no-owner -Fc -f backups/vbinge-$$(date +%Y%m%d-%H%M%S).dump

openapi:  ## export OpenAPI schema and regenerate the TS client
	$(BACKEND) python -c "import json; from vbinge.api.app import create_app; print(json.dumps(create_app().openapi(), indent=2))" > apps/web/openapi.json
	cd apps/web && npx --yes openapi-typescript openapi.json -o src/lib/api-types.ts
