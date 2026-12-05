"""signals: quality, buzz, popularity snapshots

Revision ID: 0006
Revises: 0005
"""

from alembic import op

from helpers import drop_tables, finalize

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
CREATE TABLE signals.quality_observations (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  media_title_id UUID NOT NULL REFERENCES catalog.media_titles(id) ON DELETE CASCADE,
  source_id UUID NOT NULL REFERENCES evidence.sources(id),
  source_family TEXT NOT NULL,
  raw_score NUMERIC, scale_max NUMERIC, sample_size INTEGER,
  observed_at TIMESTAMPTZ NOT NULL, published_at TIMESTAMPTZ,
  permitted_use BOOLEAN NOT NULL DEFAULT true,
  document_id UUID REFERENCES evidence.documents(id) ON DELETE SET NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ix_quality_obs ON signals.quality_observations (media_title_id, source_family, observed_at DESC);
CREATE TABLE signals.quality_aggregates (
  media_title_id UUID NOT NULL REFERENCES catalog.media_titles(id) ON DELETE CASCADE,
  computed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  config_version TEXT NOT NULL,
  quality_score NUMERIC(5,4) CHECK (quality_score BETWEEN 0 AND 1),
  quality_confidence NUMERIC(5,4) CHECK (quality_confidence BETWEEN 0 AND 1),
  source_family_count INTEGER NOT NULL DEFAULT 0,
  consensus_label TEXT CHECK (consensus_label IN ('STRONG','EARLY_SIGNAL','MIXED','NEGATIVE','UNKNOWN')),
  breakdown JSONB NOT NULL DEFAULT '{}',
  PRIMARY KEY (media_title_id, computed_at)
);
CREATE TABLE signals.buzz_observations (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  media_title_id UUID NOT NULL REFERENCES catalog.media_titles(id) ON DELETE CASCADE,
  source_id UUID NOT NULL REFERENCES evidence.sources(id),
  source_family TEXT NOT NULL,
  metric TEXT NOT NULL, value DOUBLE PRECISION NOT NULL,
  window_start TIMESTAMPTZ, window_end TIMESTAMPTZ,
  event_time TIMESTAMPTZ NOT NULL, collected_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  dedup_key TEXT, confidence NUMERIC(4,3),
  UNIQUE (media_title_id, source_family, metric, event_time)
);
CREATE TABLE signals.buzz_aggregates (
  media_title_id UUID NOT NULL REFERENCES catalog.media_titles(id) ON DELETE CASCADE,
  computed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  config_version TEXT NOT NULL,
  buzz_score NUMERIC(5,4) CHECK (buzz_score BETWEEN 0 AND 1),
  momentum_7d NUMERIC, momentum_30d NUMERIC,
  source_diversity NUMERIC(5,4), persistence_windows INTEGER,
  early_signal BOOLEAN NOT NULL DEFAULT false,
  breakdown JSONB NOT NULL DEFAULT '{}',
  PRIMARY KEY (media_title_id, computed_at)
);
CREATE TABLE signals.popularity_snapshots (  -- own time series of TMDB popularity/trending
  media_title_id UUID NOT NULL REFERENCES catalog.media_titles(id) ON DELETE CASCADE,
  captured_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  source_family TEXT NOT NULL, metric TEXT NOT NULL, value DOUBLE PRECISION NOT NULL,
  PRIMARY KEY (media_title_id, source_family, metric, captured_at)
);
""")
    finalize()


def downgrade() -> None:
    drop_tables(
        "signals.popularity_snapshots",
        "signals.buzz_aggregates",
        "signals.buzz_observations",
        "signals.quality_aggregates",
        "signals.quality_observations",
    )
