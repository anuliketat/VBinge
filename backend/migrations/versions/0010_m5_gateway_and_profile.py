"""M5: model output cache columns; profile versions become immutable."""

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
ALTER TABLE ops.model_runs ADD COLUMN IF NOT EXISTS output JSONB;
ALTER TABLE ops.model_runs ADD COLUMN IF NOT EXISTS error_code TEXT;
ALTER TABLE ops.model_runs ADD COLUMN IF NOT EXISTS quarantined_text TEXT;
ALTER TABLE ops.model_runs ADD COLUMN IF NOT EXISTS interactive BOOLEAN NOT NULL DEFAULT false;
CREATE OR REPLACE FUNCTION taste.profile_versions_immutable() RETURNS trigger LANGUAGE plpgsql SET search_path = '' AS $$
BEGIN
  RAISE EXCEPTION 'taste.profile_versions rows are immutable';
END $$;
CREATE TRIGGER profile_versions_no_update BEFORE UPDATE ON taste.profile_versions
  FOR EACH ROW EXECUTE FUNCTION taste.profile_versions_immutable();
""")


def downgrade() -> None:
    op.execute("""
DROP TRIGGER IF EXISTS profile_versions_no_update ON taste.profile_versions;
DROP FUNCTION IF EXISTS taste.profile_versions_immutable();
ALTER TABLE ops.model_runs DROP COLUMN IF EXISTS interactive, DROP COLUMN IF EXISTS quarantined_text,
  DROP COLUMN IF EXISTS error_code, DROP COLUMN IF EXISTS output;
""")
