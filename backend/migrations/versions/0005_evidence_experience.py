"""evidence documents/claims/deletions and experience tables

Revision ID: 0005
Revises: 0004
"""

from alembic import op

from helpers import drop_tables, finalize

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

SCOPES = (
    "('SYNOPSIS_SCOPE','PLOT_SUMMARY_SCOPE','TRAILER_METADATA_SCOPE','USER_REPORTED','LICENSED_VIDEO_SCOPE')"
)


def upgrade() -> None:
    op.execute(f"""
CREATE TABLE evidence.documents (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  source_id UUID NOT NULL REFERENCES evidence.sources(id),
  media_title_id UUID REFERENCES catalog.media_titles(id),
  evidence_class TEXT NOT NULL CHECK (evidence_class IN ('FACTUAL_METADATA','AVAILABILITY',
    'DIRECT_CINEMATIC','EDITORIAL_OPINION','AUDIENCE_OPINION','COMMUNITY_DISCUSSION','USER')),
  scope TEXT CHECK (scope IN {SCOPES}),
  url TEXT, source_revision TEXT, author TEXT,
  published_at TIMESTAMPTZ,
  collected_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  content_hash TEXT NOT NULL,
  content_text TEXT,          -- permitted excerpt only; NULL when rights forbid storing text
  structured_fact JSONB,
  licence TEXT, attribution TEXT,
  expires_at TIMESTAMPTZ,
  title_match_confidence NUMERIC(4,3) CHECK (title_match_confidence BETWEEN 0 AND 1),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (source_id, media_title_id, content_hash)
);
CREATE INDEX ix_docs_title ON evidence.documents (media_title_id, evidence_class);
CREATE TABLE evidence.claims (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  document_id UUID NOT NULL REFERENCES evidence.documents(id) ON DELETE CASCADE,
  claim_type TEXT NOT NULL, text TEXT NOT NULL,
  span_start INTEGER, span_end INTEGER,
  stance TEXT CHECK (stance IN ('OBSERVED','INFERRED','USER_REPORTED')),
  confidence NUMERIC(4,3) CHECK (confidence BETWEEN 0 AND 1),
  model_run_id UUID REFERENCES ops.model_runs(id),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE evidence.document_deletions (  -- tombstones only; no content retained
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  source_id UUID NOT NULL REFERENCES evidence.sources(id),
  document_id UUID NOT NULL, content_hash TEXT,
  reason TEXT NOT NULL,
  requested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  completed_at TIMESTAMPTZ
);

CREATE TABLE experience.ontology_concepts (
  key TEXT NOT NULL, ontology_version TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'CANONICAL' CHECK (status IN ('CANONICAL','PROPOSED','REJECTED')),
  description TEXT, value_type TEXT, allowed_scopes TEXT[] NOT NULL DEFAULT '{{}}',
  PRIMARY KEY (key, ontology_version)
);
CREATE TABLE experience.content_units (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  media_title_id UUID NOT NULL REFERENCES catalog.media_titles(id) ON DELETE CASCADE,
  parent_unit_id UUID REFERENCES experience.content_units(id),
  unit_type TEXT NOT NULL CHECK (unit_type IN ('TITLE','ACT','SEQUENCE','SCENE','MOMENT')),
  ordinal INTEGER NOT NULL,
  start_ms BIGINT, end_ms BIGINT,   -- NULL for text-scope units
  evidence_scope TEXT NOT NULL CHECK (evidence_scope IN {SCOPES}),
  segmentation_method TEXT NOT NULL, segmentation_confidence NUMERIC(4,3),
  narrative_role TEXT[] NOT NULL DEFAULT '{{}}',
  synopsis_evidence_ids UUID[] NOT NULL DEFAULT '{{}}',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CHECK (start_ms IS NULL OR end_ms IS NULL OR end_ms > start_ms)
);
CREATE INDEX ix_units_title ON experience.content_units (media_title_id, unit_type, ordinal);
CREATE TABLE experience.observations (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  media_title_id UUID NOT NULL REFERENCES catalog.media_titles(id) ON DELETE CASCADE,
  content_unit_id UUID NOT NULL REFERENCES experience.content_units(id) ON DELETE CASCADE,
  layer TEXT NOT NULL CHECK (layer IN ('OBSERVED','AFFECTIVE_POTENTIAL','USER_REPORTED')),
  feature_key TEXT NOT NULL,
  value_json JSONB, intensity NUMERIC(4,3) CHECK (intensity BETWEEN 0 AND 1),
  confidence NUMERIC(4,3) NOT NULL CHECK (confidence BETWEEN 0 AND 1),
  evidence_ids UUID[] NOT NULL DEFAULT '{{}}',
  model_run_id UUID REFERENCES ops.model_runs(id),
  ontology_version TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ix_obs_lookup ON experience.observations
  (media_title_id, content_unit_id, ontology_version, feature_key);
CREATE TABLE experience.fingerprints (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  media_title_id UUID NOT NULL REFERENCES catalog.media_titles(id) ON DELETE CASCADE,
  scope TEXT NOT NULL CHECK (scope IN ('TITLE','SEQUENCE','SCENE')),
  fingerprint_version INTEGER NOT NULL,
  coverage_ratio NUMERIC(4,3) NOT NULL CHECK (coverage_ratio BETWEEN 0 AND 1),
  ordered_unit_ids UUID[] NOT NULL DEFAULT '{{}}',
  feature_summary_json JSONB NOT NULL,
  interaction_summary_json JSONB, temporal_motifs_json JSONB,
  evidence_confidence NUMERIC(4,3) NOT NULL CHECK (evidence_confidence BETWEEN 0 AND 1),
  embedding extensions.vector(384),
  model_run_id UUID REFERENCES ops.model_runs(id),
  generated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (media_title_id, scope, fingerprint_version)
);
CREATE INDEX ix_fp_embedding ON experience.fingerprints
  USING hnsw (embedding extensions.vector_cosine_ops) WHERE scope = 'TITLE';
CREATE TABLE experience.fingerprint_evidence_links (
  fingerprint_id UUID NOT NULL REFERENCES experience.fingerprints(id) ON DELETE CASCADE,
  document_id UUID NOT NULL REFERENCES evidence.documents(id) ON DELETE CASCADE,
  PRIMARY KEY (fingerprint_id, document_id)
);
""")
    finalize()


def downgrade() -> None:
    drop_tables(
        "experience.fingerprint_evidence_links",
        "experience.fingerprints",
        "experience.observations",
        "experience.content_units",
        "experience.ontology_concepts",
        "evidence.document_deletions",
        "evidence.claims",
        "evidence.documents",
    )
