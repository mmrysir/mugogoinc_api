"""One Google Business Profile per Business Unit.

A Place ID identifies exactly one business. Before adding the partial unique
index we clear any duplicated bindings: the BU with a trusted coordinate source
(``gbp``/``manual``) and the most reviews keeps the profile; the other BUs have
their Place ID, Maps URL, stored rating/review count and rating-derived cached
blocks cleared. Coordinates inherited from the shared Profile are cleared too
(only when they are ``gbp``-sourced). This is the visiondrill/Waridi cleanup.

Revision ID: 022_gbp_place_id_unique
Revises: 021_ci_run_snapshot
Create Date: 2026-12-09
"""

from __future__ import annotations

import json
from typing import Any, Dict, List

import sqlalchemy as sa
from alembic import op

from app.services.ci_integrity import choose_place_id_keeper, cleared_binding_values

revision = "022_gbp_place_id_unique"
down_revision = "021_ci_run_snapshot"
branch_labels = None
depends_on = None

INDEX_NAME = "uq_business_units_gbp_place_id"


def _as_dict(value: Any) -> dict:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except Exception:
            return {}
    return value if isinstance(value, dict) else {}


def _clear_duplicate_bindings(bind: sa.engine.Connection) -> None:
    rows = bind.execute(
        sa.text(
            "SELECT id, google_business_place_id, google_business_map_url, "
            "google_business_rating, google_business_review_count, latitude, "
            "longitude, metadata, digital_footprint_metrics, created_at "
            "FROM business_units "
            "WHERE google_business_place_id IS NOT NULL "
            "AND google_business_place_id <> ''"
        )
    ).mappings().all()

    groups: Dict[str, List[dict]] = {}
    for row in rows:
        groups.setdefault(row["google_business_place_id"], []).append(dict(row))

    table = sa.table(
        "business_units",
        sa.column("id", sa.String),
        sa.column("google_business_place_id", sa.String),
        sa.column("google_business_map_url", sa.String),
        sa.column("google_business_rating", sa.Float),
        sa.column("google_business_review_count", sa.Integer),
        sa.column("latitude", sa.Float),
        sa.column("longitude", sa.Float),
        sa.column("metadata", sa.JSON),
        sa.column("digital_footprint_metrics", sa.JSON),
    )

    for place_id, group in groups.items():
        if len(group) < 2:
            continue
        keeper = choose_place_id_keeper(group)
        for row in group:
            if row["id"] == keeper["id"]:
                continue
            bind.execute(
                table.update()
                .where(table.c.id == row["id"])
                .values(**cleared_binding_values(row))
            )
            print(
                f"[022] cleared shared Place ID {place_id!r} from BU {row['id']!r} "
                f"(kept on {keeper['id']!r})"
            )


def upgrade() -> None:
    bind = op.get_bind()
    _clear_duplicate_bindings(bind)

    existing = {index["name"] for index in sa.inspect(bind).get_indexes("business_units")}
    if INDEX_NAME not in existing:
        op.create_index(
            INDEX_NAME,
            "business_units",
            ["google_business_place_id"],
            unique=True,
            postgresql_where=sa.text("google_business_place_id IS NOT NULL"),
            sqlite_where=sa.text("google_business_place_id IS NOT NULL"),
        )


def downgrade() -> None:
    op.drop_index(INDEX_NAME, table_name="business_units")
