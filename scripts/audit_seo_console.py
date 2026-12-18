"""Read-only audit of the SEO Console tables and Content Pruning seed.

Run from the API project root:

    PYTHONPATH=. python scripts/audit_seo_console.py

Prints the seeded pillar, its items (with weights and total), and how many
BU checklist runs exist. Exits non-zero if the seed is missing or weights do
not sum to 100.
"""

from __future__ import annotations

import asyncio

from sqlalchemy import func, select

from app.core.database import AsyncSessionLocal
from app.models.seo_console import (
    BuSeoChecklistRun,
    SeoPlaybookItem,
    SeoPlaybookPillar,
)
from app.services.seo_seed import SEED_SLUG


async def main() -> int:
    async with AsyncSessionLocal() as db:
        pillar = await db.scalar(
            select(SeoPlaybookPillar).where(SeoPlaybookPillar.slug == SEED_SLUG)
        )
        if pillar is None:
            print(f"ERROR: pillar {SEED_SLUG!r} not found")
            return 1
        items = (
            await db.execute(
                select(SeoPlaybookItem)
                .where(SeoPlaybookItem.pillar_id == pillar.id)
                .order_by(SeoPlaybookItem.sort_order.asc())
            )
        ).scalars().all()
        total = sum(item.weight for item in items)
        runs_count = await db.scalar(
            select(func.count()).select_from(BuSeoChecklistRun)
        )
        print("== SEO Console seed audit ==")
        print(
            f"pillar id={pillar.id} slug={pillar.slug} title={pillar.title!r} "
            f"is_active={pillar.is_active}"
        )
        print(f"items={len(items)} weight_total={total} runs={runs_count}")
        for item in items:
            print(
                f"  [{item.sort_order}] {item.label} — {item.weight} pts "
                f"(id={item.id})"
            )
        if len(items) != 5 or total != 100:
            print("ERROR: expected 5 items summing to 100")
            return 1
        return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
