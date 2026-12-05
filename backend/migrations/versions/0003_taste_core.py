"""taste: profiles, versions, motifs, preferences, interview proposals

Revision ID: 0003
Revises: 0002
"""

from alembic import op

from helpers import drop_tables, finalize

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
CREATE TABLE taste.user_profiles (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  auth_user_id UUID NOT NULL UNIQUE,
  email TEXT NOT NULL,
  region CHAR(2) NOT NULL DEFAULT 'IN',
  current_profile_version INTEGER NOT NULL DEFAULT 0,
  languages TEXT[] NOT NULL DEFAULT '{}',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE taste.profile_versions (
  profile_id UUID NOT NULL REFERENCES taste.user_profiles(id) ON DELETE CASCADE,
  version INTEGER NOT NULL CHECK (version >= 0),
  snapshot JSONB NOT NULL,
  reason TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (profile_id, version)
);
CREATE TABLE taste.taste_motifs (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  motif_key UUID NOT NULL,
  profile_id UUID NOT NULL,
  profile_version INTEGER NOT NULL,
  label TEXT NOT NULL,
  description TEXT,
  importance NUMERIC(4,3) NOT NULL DEFAULT 0.5 CHECK (importance BETWEEN 0 AND 1),
  confidence NUMERIC(4,3) NOT NULL DEFAULT 0.3 CHECK (confidence BETWEEN 0 AND 1),
  state TEXT NOT NULL DEFAULT 'PROPOSED' CHECK (state IN ('PROPOSED','CONFIRMED','REJECTED','RETIRED')),
  created_from_feedback_ids UUID[] NOT NULL DEFAULT '{}',
  last_confirmed_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  FOREIGN KEY (profile_id, profile_version) REFERENCES taste.profile_versions(profile_id, version)
    ON DELETE CASCADE
);
CREATE INDEX ix_motifs_profile ON taste.taste_motifs (profile_id, profile_version);
CREATE TABLE taste.preference_features (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  profile_id UUID NOT NULL, profile_version INTEGER NOT NULL,
  motif_id UUID REFERENCES taste.taste_motifs(id) ON DELETE CASCADE,
  scope TEXT NOT NULL CHECK (scope IN ('GLOBAL','MOTIF')),
  feature_key TEXT NOT NULL,
  direction TEXT NOT NULL CHECK (direction IN ('SEEK','AVOID','CONDITIONAL')),
  strength NUMERIC(4,3) NOT NULL CHECK (strength BETWEEN 0 AND 1),
  confidence NUMERIC(4,3) NOT NULL CHECK (confidence BETWEEN 0 AND 1),
  evidence_feedback_ids UUID[] NOT NULL DEFAULT '{}',
  FOREIGN KEY (profile_id, profile_version) REFERENCES taste.profile_versions(profile_id, version)
    ON DELETE CASCADE
);
CREATE TABLE taste.preference_interactions (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  profile_id UUID NOT NULL, profile_version INTEGER NOT NULL,
  motif_id UUID REFERENCES taste.taste_motifs(id) ON DELETE CASCADE,
  feature_a TEXT NOT NULL, feature_b TEXT NOT NULL,
  interaction_type TEXT NOT NULL CHECK (interaction_type IN ('SYNERGY','ANTAGONISM','CONDITIONAL')),
  strength NUMERIC(4,3) NOT NULL CHECK (strength BETWEEN 0 AND 1),
  condition TEXT,
  evidence_feedback_ids UUID[] NOT NULL DEFAULT '{}',
  FOREIGN KEY (profile_id, profile_version) REFERENCES taste.profile_versions(profile_id, version)
    ON DELETE CASCADE
);
CREATE TABLE taste.temporal_motifs (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  profile_id UUID NOT NULL, profile_version INTEGER NOT NULL,
  motif_id UUID NOT NULL REFERENCES taste.taste_motifs(id) ON DELETE CASCADE,
  states JSONB NOT NULL,
  min_duration_ratio NUMERIC(4,3), max_duration_ratio NUMERIC(4,3),
  allowed_skips INTEGER NOT NULL DEFAULT 0,
  sequence_confidence NUMERIC(4,3) NOT NULL CHECK (sequence_confidence BETWEEN 0 AND 1),
  anchor_content_unit_ids UUID[] NOT NULL DEFAULT '{}',
  FOREIGN KEY (profile_id, profile_version) REFERENCES taste.profile_versions(profile_id, version)
    ON DELETE CASCADE
);
CREATE TABLE taste.preference_constraints (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  profile_id UUID NOT NULL REFERENCES taste.user_profiles(id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK (kind IN ('HARD','SOFT')),
  rule JSONB NOT NULL,
  user_set BOOLEAN NOT NULL DEFAULT true,
  expires_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CHECK (kind <> 'HARD' OR user_set)  -- hard constraints only when explicitly set by the user (8.4)
);
CREATE TABLE taste.interview_proposals (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  profile_id UUID NOT NULL REFERENCES taste.user_profiles(id) ON DELETE CASCADE,
  state TEXT NOT NULL DEFAULT 'PENDING' CHECK (state IN ('PENDING','ACCEPTED','REJECTED','EDITED')),
  base_profile_version INTEGER NOT NULL,
  patch JSONB NOT NULL,
  follow_up_question TEXT,
  model_run_id UUID REFERENCES ops.model_runs(id),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  resolved_at TIMESTAMPTZ
);
""")
    finalize()


def downgrade() -> None:
    drop_tables(
        *(
            f"taste.{t}"
            for t in (
                "interview_proposals",
                "preference_constraints",
                "temporal_motifs",
                "preference_interactions",
                "preference_features",
                "taste_motifs",
                "profile_versions",
                "user_profiles",
            )
        )
    )
