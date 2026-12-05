"""reco: runs, candidates, engine rankings, feed items, explanation claims

Revision ID: 0007
Revises: 0006
"""

from alembic import op

from helpers import drop_tables, finalize

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
CREATE TABLE reco.runs (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  profile_id UUID NOT NULL REFERENCES taste.user_profiles(id) ON DELETE CASCADE,
  profile_version INTEGER NOT NULL,
  scoring_config_version TEXT NOT NULL,
  input_snapshot JSONB NOT NULL DEFAULT '{}',
  algorithm_version TEXT NOT NULL,
  model_versions JSONB NOT NULL DEFAULT '{}',
  generated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ix_runs_profile ON reco.runs (profile_id, generated_at DESC);
CREATE TABLE reco.candidates (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  run_id UUID NOT NULL REFERENCES reco.runs(id) ON DELETE CASCADE,
  media_title_id UUID NOT NULL REFERENCES catalog.media_titles(id),
  engine_name TEXT NOT NULL CHECK (engine_name IN ('ALL_TIME','CURRENT')),
  engine_rank INTEGER,
  personal_fit NUMERIC(5,4), quality_score NUMERIC(5,4), buzz_score NUMERIC(5,4),
  recency_score NUMERIC(5,4), evidence_confidence NUMERIC(5,4),
  eligibility_json JSONB NOT NULL, score_breakdown JSONB NOT NULL,
  evidence_ids UUID[] NOT NULL DEFAULT '{}',
  UNIQUE (run_id, media_title_id, engine_name)
);
CREATE TABLE reco.engine_rankings (
  run_id UUID NOT NULL REFERENCES reco.runs(id) ON DELETE CASCADE,
  engine_name TEXT NOT NULL CHECK (engine_name IN ('ALL_TIME','CURRENT')),
  media_title_id UUID NOT NULL REFERENCES catalog.media_titles(id),
  rank INTEGER NOT NULL, score NUMERIC(8,6) NOT NULL,
  PRIMARY KEY (run_id, engine_name, media_title_id)
);
CREATE TABLE reco.feed_items (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  run_id UUID NOT NULL REFERENCES reco.runs(id) ON DELETE CASCADE,
  media_title_id UUID NOT NULL REFERENCES catalog.media_titles(id),
  position INTEGER NOT NULL,
  rrf_score NUMERIC(10,8) NOT NULL,
  all_time_rank INTEGER, current_rank INTEGER,
  labels TEXT[] NOT NULL DEFAULT '{}',
  matched_motif_id UUID,
  explanation JSONB,
  UNIQUE (run_id, media_title_id), UNIQUE (run_id, position)
);
CREATE TABLE reco.explanation_claims (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  feed_item_id UUID NOT NULL REFERENCES reco.feed_items(id) ON DELETE CASCADE,
  claim_id TEXT NOT NULL, claim_type TEXT NOT NULL, text TEXT NOT NULL,
  evidence_ids UUID[] NOT NULL DEFAULT '{}',
  must_be_fresh BOOLEAN NOT NULL DEFAULT false,
  must_be_user_confirmed BOOLEAN NOT NULL DEFAULT false,
  supported BOOLEAN,
  model_run_id UUID REFERENCES ops.model_runs(id)
);
""")
    finalize()


def downgrade() -> None:
    drop_tables(
        "reco.explanation_claims",
        "reco.feed_items",
        "reco.engine_rankings",
        "reco.candidates",
        "reco.runs",
    )
