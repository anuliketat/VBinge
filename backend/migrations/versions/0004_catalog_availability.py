"""catalog, availability, and taste watch state/feedback

Revision ID: 0004
Revises: 0003
"""

from alembic import op

from helpers import drop_tables, finalize

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
CREATE TABLE catalog.media_titles (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  media_type TEXT NOT NULL CHECK (media_type IN ('MOVIE','SERIES','DOCUMENTARY','SPECIAL','OTHER')),
  canonical_title TEXT NOT NULL,
  original_title TEXT,
  release_date DATE,
  original_language TEXT,
  origin_countries TEXT[] NOT NULL DEFAULT '{}',
  runtime_minutes INTEGER CHECK (runtime_minutes IS NULL OR runtime_minutes > 0),
  overview TEXT,
  poster_path TEXT,
  status TEXT,
  identity_status TEXT NOT NULL DEFAULT 'VERIFIED'
    CHECK (identity_status IN ('VERIFIED','NEEDS_REVIEW','QUARANTINED')),
  metadata_confidence NUMERIC(4,3) CHECK (metadata_confidence BETWEEN 0 AND 1),
  franchise_key TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ix_titles_type_date ON catalog.media_titles (media_type, release_date DESC);
CREATE INDEX ix_titles_identity ON catalog.media_titles (identity_status) WHERE identity_status <> 'VERIFIED';
CREATE TABLE catalog.media_external_ids (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  media_title_id UUID NOT NULL REFERENCES catalog.media_titles(id),
  namespace TEXT NOT NULL,
  external_id TEXT NOT NULL,
  source_id UUID NOT NULL REFERENCES evidence.sources(id),
  match_method TEXT NOT NULL,
  match_confidence NUMERIC(4,3) NOT NULL CHECK (match_confidence BETWEEN 0 AND 1),
  verified_at TIMESTAMPTZ,
  UNIQUE (namespace, external_id)
);
CREATE INDEX ix_ext_ids_title ON catalog.media_external_ids (media_title_id);
CREATE TABLE catalog.external_id_aliases (  -- collisions are preserved here, never silently dropped
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  media_title_id UUID NOT NULL REFERENCES catalog.media_titles(id),
  namespace TEXT NOT NULL, external_id TEXT NOT NULL,
  source_id UUID NOT NULL REFERENCES evidence.sources(id),
  note TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE catalog.merge_decisions (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  kept_title_id UUID NOT NULL REFERENCES catalog.media_titles(id),
  merged_title_id UUID NOT NULL REFERENCES catalog.media_titles(id),
  decided_by TEXT NOT NULL, reason TEXT,
  reverted_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE catalog.seasons (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  series_title_id UUID NOT NULL REFERENCES catalog.media_titles(id) ON DELETE CASCADE,
  season_number INTEGER NOT NULL, title TEXT, release_date DATE, episode_count INTEGER,
  external_ids JSONB NOT NULL DEFAULT '{}',
  UNIQUE (series_title_id, season_number)
);
CREATE TABLE catalog.episodes (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  season_id UUID NOT NULL REFERENCES catalog.seasons(id) ON DELETE CASCADE,
  episode_number INTEGER NOT NULL, title TEXT, release_date DATE, runtime_minutes INTEGER,
  external_ids JSONB NOT NULL DEFAULT '{}',
  UNIQUE (season_id, episode_number)
);
CREATE TABLE catalog.people (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  name TEXT NOT NULL, external_ids JSONB NOT NULL DEFAULT '{}'
);
CREATE TABLE catalog.title_credits (
  media_title_id UUID NOT NULL REFERENCES catalog.media_titles(id) ON DELETE CASCADE,
  person_id UUID NOT NULL REFERENCES catalog.people(id),
  role TEXT NOT NULL, character_name TEXT, billing_order INTEGER,
  PRIMARY KEY (media_title_id, person_id, role)
);
CREATE TABLE catalog.title_genres (
  media_title_id UUID NOT NULL REFERENCES catalog.media_titles(id) ON DELETE CASCADE,
  genre TEXT NOT NULL, PRIMARY KEY (media_title_id, genre)
);
CREATE TABLE catalog.title_languages (
  media_title_id UUID NOT NULL REFERENCES catalog.media_titles(id) ON DELETE CASCADE,
  language TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('ORIGINAL','AUDIO','SUBTITLE','SPOKEN')),
  PRIMARY KEY (media_title_id, language, kind)
);

CREATE TABLE availability.providers (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  provider_key TEXT NOT NULL UNIQUE
    CHECK (provider_key IN ('NETFLIX','PRIME_VIDEO','ZEE5','APPLE_TV_PLUS','JIOHOTSTAR')),
  display_name TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','DEGRADED','DISABLED')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE availability.provider_aliases (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  provider_id UUID NOT NULL REFERENCES availability.providers(id),
  vendor TEXT NOT NULL, vendor_provider_id TEXT NOT NULL, vendor_display_name TEXT,
  region CHAR(2) NOT NULL DEFAULT 'IN',
  effective_from TIMESTAMPTZ NOT NULL DEFAULT now(), effective_to TIMESTAMPTZ,
  verified_at TIMESTAMPTZ, mapping_version INTEGER NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX ux_provider_alias_active
  ON availability.provider_aliases (vendor, vendor_provider_id, region) WHERE effective_to IS NULL;
CREATE TABLE availability.observations (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  media_title_id UUID NOT NULL REFERENCES catalog.media_titles(id),
  provider_id UUID NOT NULL REFERENCES availability.providers(id),
  country_code CHAR(2) NOT NULL,
  access_type TEXT NOT NULL CHECK (access_type IN
    ('SUBSCRIPTION','FREE_WITH_ADS','FREE','RENT','BUY','TV_EVERYWHERE','UNKNOWN')),
  state TEXT NOT NULL CHECK (state IN ('OBSERVED_AVAILABLE','NOT_AVAILABLE','REMOVED')),
  source_id UUID NOT NULL REFERENCES evidence.sources(id),
  source_url TEXT,
  first_observed_at TIMESTAMPTZ NOT NULL,
  last_confirmed_at TIMESTAMPTZ NOT NULL,
  ended_at TIMESTAMPTZ,
  source_updated_at TIMESTAMPTZ,
  valid_from TIMESTAMPTZ, valid_to TIMESTAMPTZ,
  payload_hash TEXT NOT NULL,
  raw_payload_ref TEXT,
  confidence NUMERIC(4,3) CHECK (confidence BETWEEN 0 AND 1),
  arrival_known BOOLEAN NOT NULL DEFAULT false,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ix_availability_lookup ON availability.observations
  (country_code, provider_id, access_type, last_confirmed_at DESC, media_title_id);
CREATE UNIQUE INDEX ux_availability_open_span ON availability.observations
  (media_title_id, provider_id, country_code, access_type) WHERE ended_at IS NULL;
CREATE TABLE availability.fetch_log (  -- compact per-fetch log, 30-day retention (plan 1.1)
  id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  media_title_id UUID NOT NULL, source_id UUID NOT NULL,
  ok BOOLEAN NOT NULL, error_code TEXT, payload_hash TEXT
);
CREATE INDEX ix_fetch_log_time ON availability.fetch_log (fetched_at);
CREATE TABLE availability.user_subscriptions (
  profile_id UUID NOT NULL REFERENCES taste.user_profiles(id) ON DELETE CASCADE,
  provider_id UUID NOT NULL REFERENCES availability.providers(id),
  access_types TEXT[] NOT NULL DEFAULT '{SUBSCRIPTION}',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (profile_id, provider_id)
);

CREATE TABLE taste.user_watch_states (
  profile_id UUID NOT NULL REFERENCES taste.user_profiles(id) ON DELETE CASCADE,
  media_title_id UUID NOT NULL REFERENCES catalog.media_titles(id),
  state TEXT NOT NULL CHECK (state IN ('UNSEEN','WATCHING','COMPLETED','ABANDONED','LIKED',
    'DISLIKED','WATCH_LATER','HIDDEN')),
  engaged BOOLEAN NOT NULL DEFAULT false,   -- completion/start is engagement, not preference (FR-004)
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (profile_id, media_title_id)
);
CREATE TABLE taste.user_feedback (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  profile_id UUID NOT NULL REFERENCES taste.user_profiles(id) ON DELETE CASCADE,
  media_title_id UUID NOT NULL REFERENCES catalog.media_titles(id),
  event_type TEXT NOT NULL CHECK (event_type IN ('SAVED','SKIPPED','ALREADY_WATCHED','STARTED',
    'COMPLETED','LIKED','LOVED','DISLIKED','NOT_FOR_ME','HIDDEN')),
  rating SMALLINT CHECK (rating BETWEEN 1 AND 10),
  reason TEXT,
  content_unit_id UUID,
  note TEXT,
  source_channel TEXT NOT NULL DEFAULT 'WEB',
  idempotency_key TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (profile_id, idempotency_key)
);
CREATE INDEX ix_feedback_profile_title ON taste.user_feedback (profile_id, media_title_id, created_at DESC);
""")
    finalize()


def downgrade() -> None:
    drop_tables(
        "taste.user_feedback",
        "taste.user_watch_states",
        "availability.user_subscriptions",
        "availability.fetch_log",
        "availability.observations",
        "availability.provider_aliases",
        "availability.providers",
        "catalog.title_languages",
        "catalog.title_genres",
        "catalog.title_credits",
        "catalog.people",
        "catalog.episodes",
        "catalog.seasons",
        "catalog.merge_decisions",
        "catalog.external_id_aliases",
        "catalog.media_external_ids",
        "catalog.media_titles",
    )
