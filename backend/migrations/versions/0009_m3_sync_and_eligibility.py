"""M3: alias kind, title sync state, eligibility view

Revision ID: 0009
Revises: 0008
"""

from alembic import op

from helpers import finalize

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
ALTER TABLE availability.provider_aliases
  ADD COLUMN alias_kind TEXT NOT NULL DEFAULT 'PRIMARY' CHECK (alias_kind IN ('PRIMARY','VARIANT'));
ALTER TABLE availability.user_subscriptions
  ALTER COLUMN access_types SET DEFAULT '{SUBSCRIPTION,FREE_WITH_ADS,FREE}';

CREATE TABLE catalog.title_sync (
  media_title_id UUID PRIMARY KEY REFERENCES catalog.media_titles(id) ON DELETE CASCADE,
  tier TEXT NOT NULL DEFAULT 'warm' CHECK (tier IN ('hot','warm')),
  last_fetched_at TIMESTAMPTZ,          -- last attempt
  last_ok_at TIMESTAMPTZ,               -- last successful complete snapshot
  fail_count INTEGER NOT NULL DEFAULT 0,
  payload_hash TEXT,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ix_title_sync_due ON catalog.title_sync (tier, last_ok_at);

-- Titles a profile can watch now: verified identity, open span, confirmed < 24h ago on a subscribed provider
-- with an included access type, and not completed/abandoned/disliked/hidden (spec 8, plan M3.7).
CREATE VIEW reco.eligible_titles_v WITH (security_invoker = true) AS
SELECT s.profile_id, o.media_title_id, o.provider_id, o.access_type, o.last_confirmed_at, o.arrival_known,
       o.first_observed_at
FROM availability.user_subscriptions s
JOIN availability.observations o
  ON o.provider_id = s.provider_id AND o.access_type = ANY (s.access_types)
 AND o.ended_at IS NULL AND o.state = 'OBSERVED_AVAILABLE' AND o.country_code = 'IN'
JOIN catalog.media_titles t ON t.id = o.media_title_id AND t.identity_status = 'VERIFIED'
WHERE o.last_confirmed_at > now() - interval '24 hours'
  AND NOT EXISTS (
    SELECT 1 FROM taste.user_watch_states w
    WHERE w.profile_id = s.profile_id AND w.media_title_id = o.media_title_id
      AND w.state IN ('COMPLETED','ABANDONED','DISLIKED','HIDDEN'));
""")
    finalize()


def downgrade() -> None:
    op.execute("""
DROP VIEW IF EXISTS reco.eligible_titles_v;
DROP TABLE IF EXISTS catalog.title_sync CASCADE;
ALTER TABLE availability.user_subscriptions ALTER COLUMN access_types SET DEFAULT '{SUBSCRIPTION}';
ALTER TABLE availability.provider_aliases DROP COLUMN IF EXISTS alias_kind;
""")
