"""Add digital_presence_pipeline JSONB column to business_units

Revision ID: 018_digital_presence_pipeline
Revises: 017_add_competitor_scope_params
Create Date: 2026-12-01
"""

from alembic import op
from app.core.schema_sync import add_column_if_missing
import sqlalchemy as sa

revision = "018_digital_presence_pipeline"
down_revision = "017_add_competitor_scope_params"
branch_labels = None
depends_on = None

DEFAULT_PIPELINE = '{"version":"1.0","alerts_config":{"whatsapp_enabled":true,"email_enabled":true,"cadence":"weekly_monday_0800","last_dispatched_at":null},"milestones":{"domain_procurement":{"status":"missing","detail":"Awaiting domain registration","updated_at":null},"dns_propagation":{"status":"missing","detail":"Awaiting DNS verification","updated_at":null},"business_email_auth":{"status":"missing","detail":"SPF / DKIM / DMARC unverified","updated_at":null},"gsc_oauth":{"status":"missing","detail":"Google Search Console not connected","updated_at":null},"meta_capi_token":{"status":"missing","detail":"Server-side CAPI token pending","updated_at":null},"content_reels_cadence":{"status":"needs_review","detail":"Baseline posting schedule pending","updated_at":null}}}'

def upgrade() -> None:
    add_column_if_missing(
        "business_units",
        sa.Column("digital_presence_pipeline", sa.JSON(), nullable=True, server_default=DEFAULT_PIPELINE),
    )


def downgrade() -> None:
    op.drop_column("business_units", "digital_presence_pipeline")