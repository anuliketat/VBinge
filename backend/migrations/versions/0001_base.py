"""base: schemas, pgvector, updated_at trigger function

Revision ID: 0001
Revises:
"""

from alembic import op

from helpers import APP_SCHEMAS

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS extensions")
    op.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA extensions")
    for s in APP_SCHEMAS:
        op.execute(f"CREATE SCHEMA IF NOT EXISTS {s}")
    op.execute("""
CREATE OR REPLACE FUNCTION ops.touch_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN NEW.updated_at = now(); RETURN NEW; END $$;
""")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS ops.touch_updated_at() CASCADE")
    for s in reversed(APP_SCHEMAS):
        if s != "ops":  # ops holds alembic_version, which alembic still needs to update
            op.execute(f"DROP SCHEMA IF EXISTS {s} CASCADE")
    # the vector extension is intentionally left installed (shared, harmless)
