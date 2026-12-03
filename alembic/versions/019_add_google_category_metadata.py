"""Add google_category and metadata columns to business_units

Revision ID: 019_add_google_category_metadata
Revises: 018_digital_presence_pipeline
Create Date: 2026-12-03
"""

from alembic import op
from app.core.schema_sync import add_column_if_missing
import sqlalchemy as sa

revision = "019_add_google_category_metadata"
down_revision = "018_digital_presence_pipeline"
branch_labels = None
depends_on = None


def upgrade() -> None:
    add_column_if_missing(
        "business_units",
        sa.Column("google_category", sa.String(255), nullable=True),
    )
    add_column_if_missing(
        "business_units",
        sa.Column("metadata", sa.JSON(), nullable=True, server_default="{}"),
    )


def downgrade() -> None:
    op.drop_column("business_units", "metadata")
    op.drop_column("business_units", "google_category")