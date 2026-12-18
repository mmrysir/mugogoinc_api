"""SEO Console & Playbook tables + idempotent Content Pruning seed.

Tables:
  seo_playbook_pillars  — master pillar definitions
  seo_playbook_items    — weighted checklist items per pillar
  bu_seo_checklist_runs — per Business Unit / pillar / cycle run state

All IDs are VARCHAR(36) (business_units.id is VARCHAR(36), never UUID).
The migration is idempotent because the deploy pipeline runs
``create_all_tables`` before ``alembic upgrade head``.

Revision ID: 023_seo_console
Revises: 022_gbp_place_id_unique
Create Date: 2026-12-18
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from app.core.schema_sync import create_index_if_missing, create_table_if_missing
from app.services.seo_seed import seed_seo_playbook_sync

revision = "023_seo_console"
down_revision = "022_gbp_place_id_unique"
branch_labels = None
depends_on = None


def upgrade() -> None:
    create_table_if_missing(
        "seo_playbook_pillars",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("slug", sa.String(64), nullable=False, unique=True),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("why_it_matters", sa.Text(), nullable=False),
        sa.Column("sop_markdown", sa.Text(), nullable=False),
        sa.Column(
            "is_active",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )

    create_table_if_missing(
        "seo_playbook_items",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "pillar_id",
            sa.String(36),
            sa.ForeignKey("seo_playbook_pillars.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("label", sa.String(160), nullable=False),
        sa.Column("agent_instruction", sa.Text(), nullable=False),
        sa.Column("client_recommendation_template", sa.Text(), nullable=False),
        sa.Column("weight", sa.Integer(), nullable=False),
        sa.Column(
            "sort_order",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )

    create_table_if_missing(
        "bu_seo_checklist_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "business_unit_id",
            sa.String(36),
            sa.ForeignKey("business_units.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "pillar_id",
            sa.String(36),
            sa.ForeignKey("seo_playbook_pillars.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("cycle_label", sa.String(32), nullable=False),
        sa.Column(
            "score",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "checked_item_ids",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
        sa.Column(
            "notes",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        sa.Column("completed_by", sa.String(36), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint(
            "business_unit_id",
            "pillar_id",
            "cycle_label",
            name="uq_bu_seo_checklist_runs_cycle",
        ),
    )

    create_index_if_missing(
        "ix_seo_playbook_items_pillar_id",
        "seo_playbook_items",
        ["pillar_id"],
    )
    create_index_if_missing(
        "ix_bu_seo_checklist_runs_business_unit_id",
        "bu_seo_checklist_runs",
        ["business_unit_id"],
    )
    create_index_if_missing(
        "ix_bu_seo_checklist_runs_pillar_id",
        "bu_seo_checklist_runs",
        ["pillar_id"],
    )

    # Idempotent seed: inserts only when slug "content-pruning" is absent.
    seed_seo_playbook_sync(op.get_bind())


def downgrade() -> None:
    op.drop_table("bu_seo_checklist_runs")
    op.drop_table("seo_playbook_items")
    op.drop_table("seo_playbook_pillars")
