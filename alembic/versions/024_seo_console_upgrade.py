"""SEO & AEO Console upgrade: priority tiers, tracks, avoid rules, scored flag.

Schema delta:
  seo_playbook_pillars.priority_tier VARCHAR(8)  NOT NULL DEFAULT 'P1'
  seo_playbook_pillars.track         VARCHAR(16) NOT NULL DEFAULT 'BOTH'
  seo_playbook_items.avoid_rules     JSON        NOT NULL DEFAULT '[]'
  seo_playbook_items.is_scored       BOOLEAN     NOT NULL DEFAULT true

Then runs the idempotent P0-P3 seed (upgrading the untouched legacy
Content Pruning pillar to the P1 definition in place). The migration is
idempotent because deploy runs create_all_tables before alembic upgrade head.

Revision ID: 024_seo_console_upgrade
Revises: 023_seo_console
Create Date: 2026-12-22
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from app.core.schema_sync import add_column_if_missing
from app.services.seo_seed import seed_seo_playbook_sync

revision = "024_seo_console_upgrade"
down_revision = "023_seo_console"
branch_labels = None
depends_on = None


def upgrade() -> None:
    add_column_if_missing(
        "seo_playbook_pillars",
        sa.Column(
            "priority_tier",
            sa.String(8),
            nullable=False,
            server_default=sa.text("'P1'"),
        ),
    )
    add_column_if_missing(
        "seo_playbook_pillars",
        sa.Column(
            "track",
            sa.String(16),
            nullable=False,
            server_default=sa.text("'BOTH'"),
        ),
    )
    add_column_if_missing(
        "seo_playbook_items",
        sa.Column(
            "avoid_rules",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
    )
    add_column_if_missing(
        "seo_playbook_items",
        sa.Column(
            "is_scored",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
    )

    # Backfill in case create_all_tables' drift repair added nullable columns
    # before this migration ran.
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "UPDATE seo_playbook_pillars SET priority_tier = 'P1' "
            "WHERE priority_tier IS NULL"
        )
    )
    bind.execute(
        sa.text(
            "UPDATE seo_playbook_pillars SET track = 'BOTH' WHERE track IS NULL"
        )
    )
    bind.execute(
        sa.text(
            "UPDATE seo_playbook_items SET avoid_rules = '[]' "
            "WHERE avoid_rules IS NULL"
        )
    )
    bind.execute(
        sa.text(
            "UPDATE seo_playbook_items SET is_scored = true "
            "WHERE is_scored IS NULL"
        )
    )

    # Idempotent seed/upgrade for P0-P3 pillars.
    seed_seo_playbook_sync(bind)


def downgrade() -> None:
    op.drop_column("seo_playbook_items", "is_scored")
    op.drop_column("seo_playbook_items", "avoid_rules")
    op.drop_column("seo_playbook_pillars", "track")
    op.drop_column("seo_playbook_pillars", "priority_tier")
