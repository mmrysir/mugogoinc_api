"""Read-only audit of the SEO & AEO Console tables and P0-P3 playbook seed.

Run from the API project root:

    PYTHONPATH=. python scripts/audit_seo_console.py

Prints every seeded pillar with tier/track, its items (weights, avoid_rules,
is_scored) and confirms P0-P2 scored weights each sum to 100. Exits non-zero
if the four pillars are missing or the score math is not seeded correctly.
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

EXPECTED_SLUGS = {
    "foundations-hygiene": "P0",
    "content-pruning": "P1",
    "ai-seo-aeo-authority": "P2",
    "watchlist-governance": "P3",
}


async def main() -> int:
    async with AsyncSessionLocal() as db:
        pillars = (
            await db.execute(select(SeoPlaybookPillar))
        ).scalars().all()
        by_slug = {pillar.slug: pillar for pillar in pillars}
        runs_count = await db.scalar(
            select(func.count()).select_from(BuSeoChecklistRun)
        )
        print("== SEO & AEO Console seed audit ==")
        print(f"pillars={len(pillars)} runs={runs_count}")

        ok = True
        for slug, tier in EXPECTED_SLUGS.items():
            pillar = by_slug.get(slug)
            if pillar is None:
                print(f"ERROR: missing pillar slug={slug!r} (expected {tier})")
                ok = False
                continue
            items = (
                await db.execute(
                    select(SeoPlaybookItem)
                    .where(SeoPlaybookItem.pillar_id == pillar.id)
                    .order_by(SeoPlaybookItem.sort_order.asc())
                )
            ).scalars().all()
            scored_total = sum(
                item.weight for item in items if item.is_scored
            )
            print(
                f"{pillar.priority_tier} slug={pillar.slug} title={pillar.title!r} "
                f"track={pillar.track} active={pillar.is_active} "
                f"items={len(items)} scored_total={scored_total}"
            )
            for item in items:
                rules = item.avoid_rules or []
                print(
                    f"  [{item.sort_order}] {item.label} — "
                    f"weight={item.weight} scored={item.is_scored} "
                    f"avoid_rules={len(rules)}"
                )
            if pillar.priority_tier != tier:
                print(
                    f"ERROR: {slug} tier={pillar.priority_tier}, expected {tier}"
                )
                ok = False
            if tier in {"P0", "P1", "P2"} and scored_total != 100:
                print(f"ERROR: {slug} scored weights sum to {scored_total}, expected 100")
                ok = False
            if tier == "P3" and any(item.is_scored for item in items):
                print("ERROR: P3 watchlist items must not be scored")
                ok = False
        return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
