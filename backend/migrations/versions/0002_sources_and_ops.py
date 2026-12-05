"""evidence.sources/source_rights and ops.* tables

Revision ID: 0002
Revises: 0001
"""

from alembic import op

from helpers import drop_tables, finalize

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
CREATE TABLE evidence.sources (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  key TEXT NOT NULL UNIQUE,
  provider TEXT NOT NULL,
  dataset_or_api TEXT NOT NULL,
  enabled BOOLEAN NOT NULL DEFAULT false,
  status TEXT NOT NULL DEFAULT 'DISABLED'
    CHECK (status IN ('ACTIVE','DISABLED','DEGRADED','CREDENTIAL_INVALID')),
  config_hash TEXT,
  synced_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE evidence.source_rights (
  source_id UUID PRIMARY KEY REFERENCES evidence.sources(id) ON DELETE CASCADE,
  permitted_purpose TEXT NOT NULL,
  commercial_status TEXT NOT NULL,
  attribution_text TEXT NOT NULL,
  cache_retention_rule TEXT NOT NULL,
  derivative_data_rights TEXT NOT NULL,
  ai_processing_allowed BOOLEAN NOT NULL DEFAULT false,
  ai_processing_rights TEXT NOT NULL,
  deletion_obligations TEXT NOT NULL,
  rate_limits TEXT NOT NULL,
  reviewed_by TEXT,
  reviewed_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE ops.jobs (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  queue TEXT NOT NULL CHECK (queue IN ('catalog','availability','signals','analysis','reco')),
  job_type TEXT NOT NULL,
  idempotency_key TEXT NOT NULL,
  payload JSONB NOT NULL DEFAULT '{}',
  state TEXT NOT NULL DEFAULT 'QUEUED'
    CHECK (state IN ('QUEUED','RUNNING','SUCCEEDED','FAILED','DEAD')),
  priority INTEGER NOT NULL DEFAULT 5,
  attempts INTEGER NOT NULL DEFAULT 0,
  max_attempts INTEGER NOT NULL DEFAULT 5,
  run_after TIMESTAMPTZ NOT NULL DEFAULT now(),
  locked_at TIMESTAMPTZ,
  finished_at TIMESTAMPTZ,
  error_code TEXT,
  output_counts JSONB,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (job_type, idempotency_key)
);
CREATE INDEX ix_jobs_dequeue ON ops.jobs (queue, priority, run_after) WHERE state = 'QUEUED';
CREATE TABLE ops.job_attempts (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  job_id UUID NOT NULL REFERENCES ops.jobs(id) ON DELETE CASCADE,
  attempt INTEGER NOT NULL,
  started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  finished_at TIMESTAMPTZ,
  error_code TEXT,
  error_summary TEXT
);
CREATE TABLE ops.dead_letters (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  job_id UUID NOT NULL REFERENCES ops.jobs(id) ON DELETE CASCADE,
  error_code TEXT NOT NULL,
  attempt_history JSONB NOT NULL DEFAULT '[]',
  payload_ref TEXT,
  replayed_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE ops.model_runs (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  capability TEXT NOT NULL,
  provider TEXT NOT NULL,
  model TEXT NOT NULL,
  prompt_id TEXT, prompt_version TEXT, schema_version TEXT, ontology_version TEXT,
  params JSONB NOT NULL DEFAULT '{}',
  input_hash TEXT NOT NULL,
  output_hash TEXT,
  tokens_in INTEGER, tokens_out INTEGER,
  latency_ms INTEGER,
  retries INTEGER NOT NULL DEFAULT 0,
  validation_status TEXT NOT NULL DEFAULT 'PENDING'
    CHECK (validation_status IN ('PENDING','VALID','REPAIRED','QUARANTINED','FAILED')),
  cost_usd NUMERIC(12,6) NOT NULL DEFAULT 0,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ix_model_runs_cache ON ops.model_runs (capability, input_hash, prompt_version);
CREATE TABLE ops.provider_cursors (
  source_key TEXT NOT NULL,
  cursor_name TEXT NOT NULL,
  cursor_value TEXT,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (source_key, cursor_name)
);
CREATE TABLE ops.api_usage (
  id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  source_key TEXT NOT NULL,
  usage_date DATE NOT NULL DEFAULT current_date,
  requests INTEGER NOT NULL DEFAULT 0,
  errors INTEGER NOT NULL DEFAULT 0,
  rate_limited INTEGER NOT NULL DEFAULT 0,
  units INTEGER NOT NULL DEFAULT 0,
  UNIQUE (source_key, usage_date)
);
CREATE TABLE ops.audit_events (
  id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  actor TEXT NOT NULL,
  action TEXT NOT NULL,
  target TEXT,
  request_id TEXT,
  detail JSONB NOT NULL DEFAULT '{}'
);
CREATE TABLE ops.feature_flags (
  key TEXT PRIMARY KEY,
  enabled BOOLEAN NOT NULL DEFAULT false,
  description TEXT,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE ops.scoring_configs (
  version TEXT PRIMARY KEY,
  config JSONB NOT NULL,
  config_hash TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE ops.idempotency_keys (
  profile_id UUID NOT NULL,
  key TEXT NOT NULL,
  method TEXT NOT NULL,
  path TEXT NOT NULL,
  request_hash TEXT NOT NULL,
  response_status INTEGER,
  response_body JSONB,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (profile_id, key)
);
CREATE TABLE ops.metrics (
  id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  recorded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  name TEXT NOT NULL,
  value DOUBLE PRECISION NOT NULL,
  labels JSONB NOT NULL DEFAULT '{}'
);
CREATE INDEX ix_metrics_name_time ON ops.metrics (name, recorded_at DESC);
""")
    finalize()


def downgrade() -> None:
    drop_tables(
        *(
            f"ops.{t}"
            for t in (
                "metrics",
                "idempotency_keys",
                "scoring_configs",
                "feature_flags",
                "audit_events",
                "api_usage",
                "provider_cursors",
                "model_runs",
                "dead_letters",
                "job_attempts",
                "jobs",
            )
        ),
        "evidence.source_rights",
        "evidence.sources",
    )
