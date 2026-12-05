"""pin search_path on ops.touch_updated_at (Supabase security advisor)

Revision ID: 0008
Revises: 0007
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER FUNCTION ops.touch_updated_at() SET search_path = ''")


def downgrade() -> None:
    op.execute("ALTER FUNCTION ops.touch_updated_at() RESET search_path")
