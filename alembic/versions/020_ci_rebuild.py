"""CI rebuild: primary_type/ci_keyword/country_code + ci_runs/ci_competitors tables

Revision ID: 020_ci_rebuild
Revises: 019_add_google_category_metadata
Create Date: 2026-12-04
"""

from alembic import op
from app.core.schema_sync import add_column_if_missing
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID as PG_UUID, JSONB

revision = "020_ci_rebuild"
down_revision = "019_add_google_category_metadata"
branch_labels = None
depends_on = None


def upgrade() -> None:
    add_column_if_missing("business_units", sa.Column("primary_type", sa.String(64), nullable=True))
    add_column_if_missing("business_units", sa.Column("ci_keyword", sa.String(255), nullable=True))
    add_column_if_missing("business_units", sa.Column("country_code", sa.String(2), nullable=True))

    op.create_table(
        "ci_runs",
        sa.Column("id", PG_UUID(as_uuid=True), primary_key=True),
        sa.Column("business_unit_id", PG_UUID(as_uuid=True), sa.ForeignKey("business_units.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("params", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("status", sa.String(16), nullable=False, server_default="running"),
        sa.Column("stages", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("error_code", sa.String(32), nullable=True),
        sa.Column("places_calls", sa.Integer(), server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_table(
        "ci_competitors",
        sa.Column("run_id", PG_UUID(as_uuid=True), sa.ForeignKey("ci_runs.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("place_id", sa.String(255), nullable=True),
        sa.Column("name", sa.String(255), nullable=True),
        sa.Column("address", sa.String(512), nullable=True),
        sa.Column("lat", sa.Float(), nullable=True),
        sa.Column("lng", sa.Float(), nullable=True),
        sa.Column("distance_m", sa.Integer(), nullable=True),
        sa.Column("rating", sa.Numeric(3, 2), nullable=True),
        sa.Column("reviews_count", sa.Integer(), nullable=True),
        sa.Column("website", sa.String(512), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("ci_competitors")
    op.drop_table("ci_runs")
    op.drop_column("business_units", "country_code")
    op.drop_column("business_units", "ci_keyword")
    op.drop_column("business_units", "primary_type")