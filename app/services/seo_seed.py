"""Idempotent seed data for the SEO Console playbook.

The seed is keyed by pillar slug: if the pillar already exists (e.g. an admin
has edited it), nothing is overwritten. Deterministic IDs keep the seeded
pillar and its items stable across environments, migrations and tests.
"""

from __future__ import annotations

import uuid
from typing import Any, Dict, List

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.seo_console import SeoPlaybookItem, SeoPlaybookPillar

SEED_SLUG = "content-pruning"
_NAMESPACE = uuid.UUID("6f2c9c1e-4c1d-5b3a-9d6e-2f6a0c8b7d10")


def _seed_id(key: str) -> str:
    return str(uuid.uuid5(_NAMESPACE, key))


CONTENT_PRUNING_SOP = """# Content Pruning SOP

## 4-Bucket Decision Framework
Classify every low-performing URL into exactly one bucket before taking action:

1. **Keep & Ignore** — Legal, contact, advertising, and social pages. Leave them live even if they show no organic traffic.
2. **Update / Refresh** — Pages that are still relevant and show impressions but need updated content, titles, or internal links.
3. **Consolidate & Redirect 301** — Competing or near-duplicate pages. Merge the strongest content into one canonical page and 301-redirect the rest.
4. **Delete 404/410** — Obsolete pages with zero traffic, zero conversions, and no backlinks. Return 404/410.

## Backlink Protection Rule
Never delete a page with external backlinks outright. Either rewrite it to be useful or 301-redirect it to the most closely related page so ranking authority is preserved.

## Internal Link Cleanup Rule
Before and after pruning, search the site for internal links pointing to deleted or redirected URLs. Update or remove those links so users and crawlers hit live destination pages directly.

## Small-Batch Rollout Rule
Prune in small batches of 10-20 URLs at a time. Avoid major cleanups during Google Core Updates. Document every URL, date, and action taken, then monitor Google Search Console for a few weeks (schedule a 3-week check) before starting the next batch.
"""

CONTENT_PRUNING_PILLAR: Dict[str, Any] = {
    "id": _seed_id(f"pillar:{SEED_SLUG}"),
    "slug": SEED_SLUG,
    "title": "Content Pruning",
    "summary": (
        "Trim dead weight—identify low-performing, outdated, or redundant pages and "
        "decide whether to keep, refresh, merge (301), or delete (404/410)."
    ),
    "why_it_matters": (
        "Improves overall site quality signals, preserves Google crawl budget for "
        "revenue-generating pages, and eliminates keyword cannibalization."
    ),
    "sop_markdown": CONTENT_PRUNING_SOP,
    "is_active": True,
    "items": [
        {
            "id": _seed_id(f"item:{SEED_SLUG}:1"),
            "label": "Multi-Source Data Pulled",
            "agent_instruction": (
                "Pull 12-16 months of data from Google Search Console (clicks, "
                "impressions, position), GA4 (all-channel traffic and conversions), and "
                "backlink reports before flagging any URL."
            ),
            "client_recommendation_template": (
                "We reviewed 12-16 months of search, traffic, conversion, and backlink "
                "data before selecting any pages for cleanup so no high-value page is "
                "removed prematurely."
            ),
            "weight": 20,
            "sort_order": 1,
        },
        {
            "id": _seed_id(f"item:{SEED_SLUG}:2"),
            "label": "4-Bucket Triage Completed",
            "agent_instruction": (
                "Classify every low-performing URL into one of four buckets: Keep & "
                "Ignore (legal/contact/ad/social pages), Update / Refresh (relevant "
                "with impressions), Consolidate & Redirect 301 (competing/similar "
                "pages), or Delete 404/410 (obsolete, zero traffic/conversions/backlinks)."
            ),
            "client_recommendation_template": (
                "We categorized underperforming URLs into Keep, Refresh, Consolidate "
                "(301), or Delete (404/410) to focus your site's authority on pages "
                "that drive real business results."
            ),
            "weight": 25,
            "sort_order": 2,
        },
        {
            "id": _seed_id(f"item:{SEED_SLUG}:3"),
            "label": "Backlinks Protected",
            "agent_instruction": (
                "Confirm no page with external backlinks is deleted outright. Either "
                "rewrite it to be useful or 301-redirect it to the most closely related "
                "page to preserve ranking authority."
            ),
            "client_recommendation_template": (
                "Pages with external backlinks are being preserved or 301-redirected "
                "to closely related content so you retain all existing ranking authority."
            ),
            "weight": 20,
            "sort_order": 3,
        },
        {
            "id": _seed_id(f"item:{SEED_SLUG}:4"),
            "label": "Internal Links Updated",
            "agent_instruction": (
                "Search the site and update or remove any internal links pointing to "
                "deleted or redirected URLs so users and crawlers hit live destination "
                "pages directly."
            ),
            "client_recommendation_template": (
                "We cleaned up internal links pointing to removed or merged pages to "
                "prevent broken paths and keep crawl paths clean."
            ),
            "weight": 20,
            "sort_order": 4,
        },
        {
            "id": _seed_id(f"item:{SEED_SLUG}:5"),
            "label": "Batch Logged & Monitored",
            "agent_instruction": (
                "Prune in small batches (10-20 URLs at a time), avoid major cleanups "
                "during Google Core Updates, log all URLs/dates/actions in the notes "
                "field, and schedule a 3-week Search Console monitoring check."
            ),
            "client_recommendation_template": (
                "Changes are being rolled out in a controlled batch with full URL "
                "logging and a scheduled 3-week Search Console review to monitor "
                "performance."
            ),
            "weight": 15,
            "sort_order": 5,
        },
    ],
}


def seed_seo_playbook_sync(bind) -> bool:
    """Seed the Content Pruning pillar using a sync SQLAlchemy connection.

    Used by both ``create_all_tables`` (deploy boot) and the Alembic migration.
    Returns True when rows were inserted, False when the pillar already existed.
    """
    existing = bind.execute(
        text("SELECT id FROM seo_playbook_pillars WHERE slug = :slug"),
        {"slug": SEED_SLUG},
    ).first()
    if existing is not None:
        return False

    pillar = CONTENT_PRUNING_PILLAR
    print(
        f"[seo_seed] inserting pillar {pillar['slug']!r} "
        f"with {len(pillar['items'])} items"
    )
    bind.execute(
        text(
            "INSERT INTO seo_playbook_pillars "
            "(id, slug, title, summary, why_it_matters, sop_markdown, is_active) "
            "VALUES (:id, :slug, :title, :summary, :why_it_matters, :sop_markdown, :is_active)"
        ),
        {
            "id": pillar["id"],
            "slug": pillar["slug"],
            "title": pillar["title"],
            "summary": pillar["summary"],
            "why_it_matters": pillar["why_it_matters"],
            "sop_markdown": pillar["sop_markdown"],
            "is_active": pillar["is_active"],
        },
    )
    for item in pillar["items"]:
        bind.execute(
            text(
                "INSERT INTO seo_playbook_items "
                "(id, pillar_id, label, agent_instruction, "
                "client_recommendation_template, weight, sort_order) "
                "VALUES (:id, :pillar_id, :label, :agent_instruction, "
                ":client_recommendation_template, :weight, :sort_order)"
            ),
            {
                "id": item["id"],
                "pillar_id": pillar["id"],
                "label": item["label"],
                "agent_instruction": item["agent_instruction"],
                "client_recommendation_template": item["client_recommendation_template"],
                "weight": item["weight"],
                "sort_order": item["sort_order"],
            },
        )
    return True


async def seed_seo_playbook(db: AsyncSession) -> bool:
    """Async ORM variant of the idempotent seed helper (used by tests/scripts)."""
    existing = await db.scalar(
        select(SeoPlaybookPillar.id).where(SeoPlaybookPillar.slug == SEED_SLUG)
    )
    if existing is not None:
        return False

    pillar = CONTENT_PRUNING_PILLAR
    db.add(
        SeoPlaybookPillar(
            id=pillar["id"],
            slug=pillar["slug"],
            title=pillar["title"],
            summary=pillar["summary"],
            why_it_matters=pillar["why_it_matters"],
            sop_markdown=pillar["sop_markdown"],
            is_active=pillar["is_active"],
        )
    )
    for item in pillar["items"]:
        db.add(
            SeoPlaybookItem(
                id=item["id"],
                pillar_id=pillar["id"],
                label=item["label"],
                agent_instruction=item["agent_instruction"],
                client_recommendation_template=item["client_recommendation_template"],
                weight=item["weight"],
                sort_order=item["sort_order"],
            )
        )
    await db.flush()
    return True


def seed_pillar_payload() -> Dict[str, Any]:
    """Return a plain dict copy of the seed (useful for tests/audits)."""
    pillar: Dict[str, Any] = dict(CONTENT_PRUNING_PILLAR)
    pillar["items"] = [dict(i) for i in CONTENT_PRUNING_PILLAR["items"]]
    return pillar


__all__: List[str] = [
    "SEED_SLUG",
    "CONTENT_PRUNING_PILLAR",
    "seed_seo_playbook_sync",
    "seed_seo_playbook",
    "seed_pillar_payload",
]
