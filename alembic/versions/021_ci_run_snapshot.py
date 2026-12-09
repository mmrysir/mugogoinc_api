"""CI runs: persist the derived snapshot for /ci/latest

Revision ID: 021_ci_run_snapshot
Revises: 020_ci_rebuild
Create Date: 2026-12-09
"""

from alembic import op
from app.core.schema_sync import add_column_if_missing
import sqlalchemy as sa

revision = "021_ci_run_snapshot"
down_revision = "020_ci_rebuild"
branch_labels = None
depends_on = None


def upgrade() -> None:
    add_column_if_missing("ci_runs", sa.Column("snapshot", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("ci_runs", "snapshot")
