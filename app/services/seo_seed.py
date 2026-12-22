"""Idempotent seed data for the SEO & AEO Console playbook.

Seeds four priority-tiered pillars (P0-P3):
  P0 foundations-hygiene       (BOTH, scored)
  P1 content-pruning           (SEO, scored) — upgrades the legacy Content Pruning seed in place
  P2 ai-seo-aeo-authority      (AEO, scored)
  P3 watchlist-governance      (BOTH, unscored gate checks)

The seed is keyed by pillar slug: pillars that already exist (e.g. an admin
has edited them) are not overwritten. The one exception is the untouched
legacy Content Pruning pillar from migration 023, which is upgraded in place
to the P1 definition when its deterministic IDs and metadata still match the
legacy seed. Deterministic IDs keep seeded rows stable across environments,
migrations and tests.
"""

from __future__ import annotations

import json
import uuid
from typing import Any, Dict, List

from sqlalchemy import inspect, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.seo_console import SeoPlaybookItem, SeoPlaybookPillar

SEED_SLUG = "content-pruning"
_NAMESPACE = uuid.UUID("6f2c9c1e-4c1d-5b3a-9d6e-2f6a0c8b7d10")


def _seed_id(key: str) -> str:
    return str(uuid.uuid5(_NAMESPACE, key))


# ── Legacy 023 seed (used only to recognise and upgrade untouched rows) ───────

LEGACY_CONTENT_PRUNING_PILLAR_ID = _seed_id("pillar:content-pruning")
LEGACY_CONTENT_PRUNING_ITEM_IDS = {
    _seed_id(f"item:content-pruning:{i}") for i in range(1, 6)
}

LEGACY_CONTENT_PRUNING_SOP = """# Content Pruning SOP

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

LEGACY_CONTENT_PRUNING_METADATA = {
    "title": "Content Pruning",
    "summary": (
        "Trim dead weight—identify low-performing, outdated, or redundant pages and "
        "decide whether to keep, refresh, merge (301), or delete (404/410)."
    ),
    "why_it_matters": (
        "Improves overall site quality signals, preserves Google crawl budget for "
        "revenue-generating pages, and eliminates keyword cannibalization."
    ),
    "sop_markdown": LEGACY_CONTENT_PRUNING_SOP,
}


# ── New SEO & AEO playbook pillars ────────────────────────────────────────────

FOUNDATIONS_SOP = """# Foundations & Hygiene SOP

## Fact-Check AI Drafts
Verify every statistic, date, price, credential, and claim against primary sources before publishing. Remove unverified claims and hype; accuracy is the foundation of both search and AI citations.

## Genuine Freshness & Archive Labels
Update the modified date only after genuinely refreshing facts, screenshots, pricing, and examples. Historical pages that still serve a purpose should be archived with a clear label rather than deleted or superficially re-dated.

## NAP, GBP Embed & LocalBusiness JSON-LD
Keep the exact Name, Address, and Phone identical across Google Business Profile, the website, and major directories. Validate the lazy-loaded GBP map embed and LocalBusiness JSON-LD (name, address, phone, URL, geo, sameAs) before marking the item complete.

## Clean 301s & Internal Links
Redirect old URLs only to closely relevant live destinations — never to an unrelated homepage. Update navigation and internal links so crawlers and visitors land directly on final live URLs.

## Guardrails
- Never fake a date swap.
- Never 301 unrelated pages to the homepage.
- Never guess NAP values or ship invalid JSON-LD.
"""

FOUNDATIONS_PILLAR: Dict[str, Any] = {
    "id": _seed_id("pillar:foundations-hygiene"),
    "slug": "foundations-hygiene",
    "title": "Foundations & Hygiene",
    "priority_tier": "P0",
    "track": "BOTH",
    "summary": (
        "Fix trust and technical basics first: verify claims, refresh content honestly, "
        "lock in consistent local business data, and keep redirects and internal links clean."
    ),
    "why_it_matters": (
        "Search engines and AI answer engines reward accurate, trustworthy, well-structured "
        "business information. Clean foundations prevent quality and entity confusion, preserve "
        "crawl equity, and make every later SEO/AEO win more durable."
    ),
    "sop_markdown": FOUNDATIONS_SOP,
    "is_active": True,
    "items": [
        {
            "id": _seed_id("item:foundations-hygiene:1"),
            "label": "Fact-Check AI Drafts & Remove Hype",
            "agent_instruction": (
                "Verify every statistic, date, price, credential, and claim in AI-assisted "
                "drafts against primary sources (official sites, GBP, invoices, or client "
                "confirmation). Remove unverified claims and overpromising language before publishing."
            ),
            "client_recommendation_template": (
                "We fact-checked every claim, date, and statistic in the AI-assisted content "
                "against primary sources and removed unverified or exaggerated statements before publishing."
            ),
            "weight": 25,
            "sort_order": 1,
            "avoid_rules": [
                "Do not publish unverified stats, dates, or claims generated by AI.",
                "Do not keep hype or superlatives without primary-source proof.",
            ],
            "is_scored": True,
        },
        {
            "id": _seed_id("item:foundations-hygiene:2"),
            "label": "Genuine Freshness & Archive Labels",
            "agent_instruction": (
                "Only update the modified date after genuinely refreshing facts, screenshots, "
                "pricing, and examples. For historical or seasonal content that is still useful, "
                "keep it live with a clear archive/updated label instead of deleting it or faking a date swap."
            ),
            "client_recommendation_template": (
                "We refreshed the facts, pricing, and screenshots before updating any dates, "
                "and historical pages are clearly labeled so visitors can trust the content's currency."
            ),
            "weight": 20,
            "sort_order": 2,
            "avoid_rules": [
                "No fake date swaps — never change a date without substantive freshness work.",
                "Do not delete useful historical pages; label them instead.",
            ],
            "is_scored": True,
        },
        {
            "id": _seed_id("item:foundations-hygiene:3"),
            "label": "NAP, GBP Embed & LocalBusiness JSON-LD",
            "agent_instruction": (
                "Confirm the exact Name, Address, and Phone (NAP) match across Google Business "
                "Profile, the website footer/contact page, and major directories. Validate the "
                "lazy-loaded GBP map embed and LocalBusiness JSON-LD (address, geo, phone, URL, sameAs) before marking done."
            ),
            "client_recommendation_template": (
                "Your business name, address, and phone are now consistent across Google Business "
                "Profile, your website, directories, and validated LocalBusiness JSON-LD, with a lazy-loaded map embed."
            ),
            "weight": 30,
            "sort_order": 3,
            "avoid_rules": [
                "Do not guess or auto-generate NAP details that differ from GBP.",
                "Do not ship a broken or non-lazy map embed or invalid JSON-LD.",
            ],
            "is_scored": True,
        },
        {
            "id": _seed_id("item:foundations-hygiene:4"),
            "label": "Clean 301s & Internal Links",
            "agent_instruction": (
                "Point each 301 redirect only to a closely related live destination (never an "
                "unrelated homepage). Update internal links and navigation to point directly to "
                "final live URLs so crawlers and users avoid redirect hops and broken paths."
            ),
            "client_recommendation_template": (
                "We mapped every redirect to a closely related live page and updated internal "
                "links so visitors and crawlers reach the right destination without redirect chains or broken paths."
            ),
            "weight": 25,
            "sort_order": 4,
            "avoid_rules": [
                "Never 301 unrelated pages to the homepage.",
                "Do not leave internal links pointing at redirected or 404 URLs.",
            ],
            "is_scored": True,
        },
    ],
}

CONTENT_PRUNING_SOP = """# Quick Wins & Content Pruning SOP

## Striking-Distance Query Blocks (Positions 8-15)
Review 16 months of Google Search Console queries and questions with average positions 8-15. Add concise, self-contained answer blocks under the matching headings and point internal links at the most relevant page.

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

## Guardrails
- No blind zero-click deletions — check backlinks, conversions, and strategic value first.
- No unrelated homepage 301s.
- Do not prune during a Google Core Update.
"""

CONTENT_PRUNING_PILLAR: Dict[str, Any] = {
    "id": _seed_id(f"pillar:{SEED_SLUG}"),
    "slug": SEED_SLUG,
    "title": "Quick Wins & Content Pruning",
    "priority_tier": "P1",
    "track": "SEO",
    "summary": (
        "Capture near-page-one demand and trim dead weight: strengthen positions 8–15 with "
        "concise answer blocks, triage low performers with GSC, GA4, and backlink data, and "
        "roll out pruning in controlled batches."
    ),
    "why_it_matters": (
        "Striking-distance pages are the fastest path to more qualified organic traffic, while "
        "disciplined pruning preserves crawl budget and keeps authority concentrated on "
        "revenue-generating pages."
    ),
    "sop_markdown": CONTENT_PRUNING_SOP,
    "is_active": True,
    "items": [
        {
            "id": _seed_id("item:content-pruning:v2:1"),
            "label": "Striking-Distance Query Blocks (Pos. 8–15)",
            "agent_instruction": (
                "Review 16 months of Google Search Console queries and questions with average "
                "positions 8–15. Add concise, self-contained answer blocks under the matching "
                "headings and link to the most relevant page instead of creating duplicate pages."
            ),
            "client_recommendation_template": (
                "We reviewed 16 months of Search Console queries ranking in positions 8–15 and "
                "added concise answer blocks under matching headings to capture near-page-one demand."
            ),
            "weight": 25,
            "sort_order": 1,
            "avoid_rules": [
                "Do not rewrite pages that already rank well without query evidence.",
                "Do not stuff striking-distance queries into unrelated pages.",
            ],
            "is_scored": True,
        },
        {
            "id": _seed_id("item:content-pruning:v2:2"),
            "label": "4-Bucket Triage (GSC + GA4 + Backlinks)",
            "agent_instruction": (
                "Classify every low-performing URL into Keep & Ignore (legal/contact/ad/social), "
                "Update / Refresh (relevant with impressions), Consolidate & Redirect 301 "
                "(competing/similar), or Delete 404/410 (obsolete with zero traffic, conversions, "
                "and backlinks). Log the evidence in notes."
            ),
            "client_recommendation_template": (
                "We categorized underperforming URLs into Keep, Refresh, Consolidate (301), or "
                "Delete (404/410) using search, traffic, conversion, and backlink evidence so "
                "authority stays focused on pages that drive business results."
            ),
            "weight": 25,
            "sort_order": 2,
            "avoid_rules": [
                "No blind zero-click deletions — always check backlinks, conversions, and strategic value first.",
                "Do not prune pages during a Google Core Update.",
            ],
            "is_scored": True,
        },
        {
            "id": _seed_id("item:content-pruning:v2:3"),
            "label": "Backlink & Internal Link Protection",
            "agent_instruction": (
                "Confirm no page with external backlinks is deleted outright—rewrite it to be "
                "useful or 301-redirect it to the closest related page. Search the site and update "
                "or remove internal links pointing to deleted or redirected URLs."
            ),
            "client_recommendation_template": (
                "Pages with external backlinks are preserved or 301-redirected to closely related "
                "content, and internal links now point to live destination pages so ranking "
                "authority and crawl paths stay intact."
            ),
            "weight": 25,
            "sort_order": 3,
            "avoid_rules": [
                "Do not delete a page with external backlinks outright — rewrite or 301 it.",
                "Do not leave broken internal paths after pruning.",
            ],
            "is_scored": True,
        },
        {
            "id": _seed_id("item:content-pruning:v2:4"),
            "label": "Small-Batch Rollout & Monitoring",
            "agent_instruction": (
                "Prune in batches of 10–20 URLs, avoid major cleanups during Google Core "
                "Updates, log all URLs, dates, and actions in the notes field, and schedule a "
                "3-week Search Console follow-up for the cycle."
            ),
            "client_recommendation_template": (
                "Changes are rolled out in controlled 10–20 URL batches with full URL/date "
                "logging and a scheduled 3-week Search Console review to monitor performance."
            ),
            "weight": 25,
            "sort_order": 4,
            "avoid_rules": [
                "Do not ship large cleanups all at once; cap batches at 10–20 URLs.",
                "Do not skip documenting URLs, dates, and actions in notes.",
            ],
            "is_scored": True,
        },
    ],
}

AEO_AUTHORITY_SOP = """# AI SEO & AEO Authority SOP

## Passage Optimization & Semantic Triples
Write self-contained answer passages that still make sense when quoted out of context. Add explicit semantic triples — (entity, relation, value) — such as service → price range → amount or location → service area → regions, verified against source data.

## Entity-Linked Schema & sameAs
Validate Organization, Person, Product/Service, and LocalBusiness JSON-LD. Connect entities with verified sameAs profiles and consistent internal @id references. Re-test with a schema validator before publishing.

## Multi-Part Query Fan-Out Coverage
Map the pricing, timeline, location, eligibility, and caveat questions around a topic. Answer them concisely on the most relevant page or dedicated section without bloating single-intent pages.

## Non-Branded Mentions & Listicles
Track earned and disclosed roundups, listicles, and directory mentions where the brand co-occurs with category terms without the brand name. Record URLs and status in notes and pursue only credible placements.

## Guardrails
- No automated entity stacking or fake sameAs references.
- No unverified profile syndication.
- No bought or fake mentions.
"""

AEO_AUTHORITY_PILLAR: Dict[str, Any] = {
    "id": _seed_id("pillar:ai-seo-aeo-authority"),
    "slug": "ai-seo-aeo-authority",
    "title": "AI SEO & AEO Authority",
    "priority_tier": "P2",
    "track": "AEO",
    "summary": (
        "Make the brand easy for answer engines to quote: structure clear passages and "
        "semantic triples, validate entity-linked schema, cover multi-part questions, and "
        "earn credible non-branded mentions."
    ),
    "why_it_matters": (
        "AI answer engines cite self-contained, verifiable passages and well-connected entities. "
        "Strong AEO authority increases the odds of being quoted, recommended, and chosen in "
        "AI-generated answers."
    ),
    "sop_markdown": AEO_AUTHORITY_SOP,
    "is_active": True,
    "items": [
        {
            "id": _seed_id("item:ai-seo-aeo-authority:1"),
            "label": "Passage Optimization & Semantic Triples",
            "agent_instruction": (
                "Rewrite key sections into self-contained answer blocks that make sense without "
                "the surrounding article. Add explicit semantic triples (entity, relation, value) "
                "such as service → price range → amount and location → service area → regions, "
                "each verified against source data."
            ),
            "client_recommendation_template": (
                "We restructured key sections into self-contained answer passages with explicit, "
                "verified entity-relation-value facts so AI answer engines can quote them accurately."
            ),
            "weight": 25,
            "sort_order": 1,
            "avoid_rules": [
                "Do not bury answers in long intros; keep passages self-contained.",
                "Do not state entities or relations without an explicit value or source.",
            ],
            "is_scored": True,
        },
        {
            "id": _seed_id("item:ai-seo-aeo-authority:2"),
            "label": "Entity-Linked Schema & sameAs",
            "agent_instruction": (
                "Validate Organization, Person, Product/Service, and LocalBusiness JSON-LD. "
                "Connect entities with verified sameAs references and internal @id links, and "
                "re-test with a schema validator before publishing."
            ),
            "client_recommendation_template": (
                "We validated Organization, Person, Product/Service, and LocalBusiness JSON-LD "
                "and linked each entity with verified sameAs references for clearer machine understanding."
            ),
            "weight": 25,
            "sort_order": 2,
            "avoid_rules": [
                "Do not stack automated entity markup or fake sameAs profiles.",
                "Only reference verified Organization, Person, Product/Service, or LocalBusiness profiles.",
            ],
            "is_scored": True,
        },
        {
            "id": _seed_id("item:ai-seo-aeo-authority:3"),
            "label": "Multi-Part Query Fan-Out Coverage",
            "agent_instruction": (
                "Map the sub-questions answer engines and users ask around a topic—pricing, "
                "timelines, locations, eligibility, and caveats. Cover them concisely on the most "
                "relevant page or dedicated section without bloating single-intent pages."
            ),
            "client_recommendation_template": (
                "We covered the full fan-out of pricing, timeline, location, and caveat questions "
                "on the most relevant pages without bloating single-intent content."
            ),
            "weight": 25,
            "sort_order": 3,
            "avoid_rules": [
                "Do not bloat single-intent pages to chase every fan-out query.",
                "Answer each sub-question on the most relevant page or section.",
            ],
            "is_scored": True,
        },
        {
            "id": _seed_id("item:ai-seo-aeo-authority:4"),
            "label": "Non-Branded Mentions & Listicles",
            "agent_instruction": (
                "Track earned and disclosed roundups, listicles, and directory mentions where the "
                "brand appears alongside category terms without the brand name. Log URLs and status "
                "in notes and pursue only credible placements."
            ),
            "client_recommendation_template": (
                "We track earned and disclosed non-branded mentions and listicles where your brand "
                "appears alongside category terms, strengthening category co-occurrence for AI and search visibility."
            ),
            "weight": 25,
            "sort_order": 4,
            "avoid_rules": [
                "Do not buy or fake non-branded mentions.",
                "Disclose earned roundups and track brand co-occurrence honestly.",
            ],
            "is_scored": True,
        },
    ],
}

WATCHLIST_SOP = """# Watchlist & Governance SOP

This pillar is an unscored gate. Completing gate checks does not add to the 0-100 pillar score; it documents that risks were reviewed before scaling.

## Publishing Velocity vs. QA Capacity
Confirm editorial QA, originality checks, and indexing capacity before increasing publishing output. Gate any velocity increase on a documented capacity review.

## Entity & Citation Verification
Verify every entity, profile, and citation before syndication. Block automated entity stacking and unverified profile creation; record what was checked and approved in notes.

## Operator Definition Gate
Confirm exact definitions, risks, and evidence before adopting niche tactics (for example "OBOs", seed lists, or new directories). Document the decision and owner in notes.

## Guardrails
- No publishing beyond QA capacity.
- No automated entity stacking or unverified profile syndication.
- No niche tactic adoption without confirmed definitions and risk.
"""

WATCHLIST_PILLAR: Dict[str, Any] = {
    "id": _seed_id("pillar:watchlist-governance"),
    "slug": "watchlist-governance",
    "title": "Watchlist & Governance",
    "priority_tier": "P3",
    "track": "BOTH",
    "summary": (
        "Guardrails for scaling safely: balance publishing velocity with QA capacity, verify "
        "entities and citations, and confirm definitions and risk before adopting niche tactics."
    ),
    "why_it_matters": (
        "Unchecked scaling creates quality debt, entity spam, and brand risk that can undo SEO "
        "and AEO gains. Watchlist gates keep execution disciplined without inflating completion scores."
    ),
    "sop_markdown": WATCHLIST_SOP,
    "is_active": True,
    "items": [
        {
            "id": _seed_id("item:watchlist-governance:1"),
            "label": "Publishing Velocity vs. QA Capacity",
            "agent_instruction": (
                "Confirm editorial QA, originality checks, and indexing capacity before increasing "
                "publishing output. Gate any velocity increase on a documented review of capacity "
                "and backlog, and record the decision in notes."
            ),
            "client_recommendation_template": (
                "We reviewed editorial QA, originality, and indexing capacity before scaling publishing velocity."
            ),
            "weight": 0,
            "sort_order": 1,
            "avoid_rules": [
                "Do not scale publishing output beyond editorial QA, originality, and indexing capacity."
            ],
            "is_scored": False,
        },
        {
            "id": _seed_id("item:watchlist-governance:2"),
            "label": "Entity & Citation Verification",
            "agent_instruction": (
                "Verify every entity, profile, and citation before syndication. Block automated "
                "entity stacking and unverified profile creation; record what was checked and "
                "approved in notes."
            ),
            "client_recommendation_template": (
                "We verified entities and citations before syndication and blocked automated entity "
                "stacking or unverified profiles."
            ),
            "weight": 0,
            "sort_order": 2,
            "avoid_rules": [
                "Block automated entity stacking and unverified profile syndication."
            ],
            "is_scored": False,
        },
        {
            "id": _seed_id("item:watchlist-governance:3"),
            "label": "Operator Definition Gate",
            "agent_instruction": (
                "Confirm exact definitions, risks, and evidence before adopting niche tactics "
                "(for example \u201cOBOs\u201d, seed lists, or new directories). Document the "
                "decision and owner in notes."
            ),
            "client_recommendation_template": (
                "We confirmed definitions, risk, and evidence before adopting any niche tactic."
            ),
            "weight": 0,
            "sort_order": 3,
            "avoid_rules": [
                "Do not adopt niche tactics such as \u201cOBOs\u201d or seed lists until definitions, risk, and evidence are confirmed."
            ],
            "is_scored": False,
        },
    ],
}

SEED_PILLARS: List[Dict[str, Any]] = [
    FOUNDATIONS_PILLAR,
    CONTENT_PRUNING_PILLAR,
    AEO_AUTHORITY_PILLAR,
    WATCHLIST_PILLAR,
]


# ── Legacy detection helpers ──────────────────────────────────────────────────


def _metadata_matches_legacy(row: Any) -> bool:
    def _get(key: str) -> str:
        if isinstance(row, dict):
            return row.get(key) or ""
        return getattr(row, key, None) or ""

    return (
        _get("title") == LEGACY_CONTENT_PRUNING_METADATA["title"]
        and _get("summary") == LEGACY_CONTENT_PRUNING_METADATA["summary"]
        and _get("why_it_matters") == LEGACY_CONTENT_PRUNING_METADATA["why_it_matters"]
        and _get("sop_markdown") == LEGACY_CONTENT_PRUNING_METADATA["sop_markdown"]
    )


# ── Sync seed helpers (migration + create_all_tables) ─────────────────────────


def _insert_pillar_sync(bind, pillar: Dict[str, Any]) -> None:
    print(
        f"[seo_seed] inserting pillar {pillar['slug']!r} "
        f"({pillar['priority_tier']}/{pillar['track']}) with {len(pillar['items'])} items"
    )
    bind.execute(
        text(
            "INSERT INTO seo_playbook_pillars "
            "(id, slug, title, summary, why_it_matters, sop_markdown, priority_tier, track, is_active) "
            "VALUES (:id, :slug, :title, :summary, :why_it_matters, :sop_markdown, "
            ":priority_tier, :track, :is_active)"
        ),
        {
            "id": pillar["id"],
            "slug": pillar["slug"],
            "title": pillar["title"],
            "summary": pillar["summary"],
            "why_it_matters": pillar["why_it_matters"],
            "sop_markdown": pillar["sop_markdown"],
            "priority_tier": pillar["priority_tier"],
            "track": pillar["track"],
            "is_active": pillar["is_active"],
        },
    )
    _insert_items_sync(bind, pillar["id"], pillar["items"])


def _insert_items_sync(bind, pillar_id: str, items: List[Dict[str, Any]]) -> None:
    for item in items:
        bind.execute(
            text(
                "INSERT INTO seo_playbook_items "
                "(id, pillar_id, label, agent_instruction, client_recommendation_template, "
                "weight, sort_order, avoid_rules, is_scored) "
                "VALUES (:id, :pillar_id, :label, :agent_instruction, "
                ":client_recommendation_template, :weight, :sort_order, :avoid_rules, :is_scored)"
            ),
            {
                "id": item["id"],
                "pillar_id": pillar_id,
                "label": item["label"],
                "agent_instruction": item["agent_instruction"],
                "client_recommendation_template": item["client_recommendation_template"],
                "weight": item["weight"],
                "sort_order": item["sort_order"],
                "avoid_rules": json.dumps(item.get("avoid_rules", [])),
                "is_scored": item.get("is_scored", True),
            },
        )


def _upgrade_legacy_pillar_sync(bind, pillar_id: str, pillar: Dict[str, Any]) -> None:
    print(
        "[seo_seed] upgrading legacy Content Pruning pillar to P1 "
        "Quick Wins & Content Pruning"
    )
    bind.execute(
        text(
            "UPDATE seo_playbook_pillars SET slug = :slug, title = :title, "
            "summary = :summary, why_it_matters = :why_it_matters, "
            "sop_markdown = :sop_markdown, priority_tier = :priority_tier, "
            "track = :track, is_active = :is_active, updated_at = CURRENT_TIMESTAMP "
            "WHERE id = :id"
        ),
        {
            "id": pillar_id,
            "slug": pillar["slug"],
            "title": pillar["title"],
            "summary": pillar["summary"],
            "why_it_matters": pillar["why_it_matters"],
            "sop_markdown": pillar["sop_markdown"],
            "priority_tier": pillar["priority_tier"],
            "track": pillar["track"],
            "is_active": pillar["is_active"],
        },
    )
    bind.execute(
        text("DELETE FROM seo_playbook_items WHERE pillar_id = :pid"),
        {"pid": pillar_id},
    )
    _insert_items_sync(bind, pillar_id, pillar["items"])


def _has_upgrade_columns_sync(bind) -> bool:
    """Whether the 024 priority-tier columns exist yet.

    Migration 023 imports this helper and runs before 024 adds the new
    columns on a fresh database, so it must no-op there and let 024 seed
    the full P0-P3 playbook once the columns are in place.
    """
    inspector = inspect(bind)
    if not inspector.has_table("seo_playbook_pillars"):
        return False
    if not inspector.has_table("seo_playbook_items"):
        return False
    pillar_cols = {col["name"] for col in inspector.get_columns("seo_playbook_pillars")}
    item_cols = {col["name"] for col in inspector.get_columns("seo_playbook_items")}
    return (
        "priority_tier" in pillar_cols
        and "track" in pillar_cols
        and "avoid_rules" in item_cols
        and "is_scored" in item_cols
    )


def seed_seo_playbook_sync(bind) -> bool:
    """Seed / upgrade all P0-P3 pillars using a sync SQLAlchemy connection.

    Returns True when any rows were inserted or the legacy P1 pillar was
    upgraded, False when everything already existed (idempotent).
    """
    if not _has_upgrade_columns_sync(bind):
        print(
            "[seo_seed] priority-tier columns not present yet; "
            "deferring P0-P3 seed to migration 024"
        )
        return False
    changed = False
    for pillar in SEED_PILLARS:
        existing = bind.execute(
            text(
                "SELECT id, title, summary, why_it_matters, sop_markdown "
                "FROM seo_playbook_pillars WHERE slug = :slug"
            ),
            {"slug": pillar["slug"]},
        ).mappings().first()
        if existing is not None:
            if (
                pillar["slug"] == SEED_SLUG
                and existing["id"] == LEGACY_CONTENT_PRUNING_PILLAR_ID
                and _metadata_matches_legacy(existing)
            ):
                item_ids = {
                    row[0]
                    for row in bind.execute(
                        text(
                            "SELECT id FROM seo_playbook_items WHERE pillar_id = :pid"
                        ),
                        {"pid": existing["id"]},
                    ).all()
                }
                if item_ids == LEGACY_CONTENT_PRUNING_ITEM_IDS:
                    _upgrade_legacy_pillar_sync(bind, existing["id"], pillar)
                    changed = True
            continue
        _insert_pillar_sync(bind, pillar)
        changed = True
    return changed


# ── Async ORM seed helpers (tests / scripts) ──────────────────────────────────


async def _insert_pillar_async(db: AsyncSession, pillar: Dict[str, Any]) -> None:
    db.add(
        SeoPlaybookPillar(
            id=pillar["id"],
            slug=pillar["slug"],
            title=pillar["title"],
            summary=pillar["summary"],
            why_it_matters=pillar["why_it_matters"],
            sop_markdown=pillar["sop_markdown"],
            priority_tier=pillar["priority_tier"],
            track=pillar["track"],
            is_active=pillar["is_active"],
        )
    )
    await db.flush()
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
                avoid_rules=list(item.get("avoid_rules", [])),
                is_scored=item.get("is_scored", True),
            )
        )
    await db.flush()


async def _upgrade_legacy_pillar_async(
    db: AsyncSession, pillar_row: SeoPlaybookPillar, pillar: Dict[str, Any]
) -> None:
    existing_items = (
        await db.execute(
            select(SeoPlaybookItem).where(
                SeoPlaybookItem.pillar_id == pillar_row.id
            )
        )
    ).scalars().all()
    for item in existing_items:
        await db.delete(item)
    await db.flush()

    pillar_row.slug = pillar["slug"]
    pillar_row.title = pillar["title"]
    pillar_row.summary = pillar["summary"]
    pillar_row.why_it_matters = pillar["why_it_matters"]
    pillar_row.sop_markdown = pillar["sop_markdown"]
    pillar_row.priority_tier = pillar["priority_tier"]
    pillar_row.track = pillar["track"]
    pillar_row.is_active = pillar["is_active"]
    await db.flush()
    for item in pillar["items"]:
        db.add(
            SeoPlaybookItem(
                id=item["id"],
                pillar_id=pillar_row.id,
                label=item["label"],
                agent_instruction=item["agent_instruction"],
                client_recommendation_template=item["client_recommendation_template"],
                weight=item["weight"],
                sort_order=item["sort_order"],
                avoid_rules=list(item.get("avoid_rules", [])),
                is_scored=item.get("is_scored", True),
            )
        )
    await db.flush()


async def seed_seo_playbook(db: AsyncSession) -> bool:
    """Async ORM variant of the idempotent seed/upgrade helper."""
    changed = False
    for pillar in SEED_PILLARS:
        existing = await db.scalar(
            select(SeoPlaybookPillar).where(
                SeoPlaybookPillar.slug == pillar["slug"]
            )
        )
        if existing is not None:
            if (
                pillar["slug"] == SEED_SLUG
                and existing.id == LEGACY_CONTENT_PRUNING_PILLAR_ID
                and _metadata_matches_legacy(existing)
            ):
                item_rows = (
                    await db.execute(
                        select(SeoPlaybookItem.id).where(
                            SeoPlaybookItem.pillar_id == existing.id
                        )
                    )
                ).scalars().all()
                if set(item_rows) == LEGACY_CONTENT_PRUNING_ITEM_IDS:
                    await _upgrade_legacy_pillar_async(db, existing, pillar)
                    changed = True
            continue
        await _insert_pillar_async(db, pillar)
        changed = True
    return changed


def _copy_pillar(pillar: Dict[str, Any]) -> Dict[str, Any]:
    copied: Dict[str, Any] = dict(pillar)
    copied["items"] = [dict(item) for item in pillar["items"]]
    for item in copied["items"]:
        item["avoid_rules"] = list(item.get("avoid_rules", []))
    return copied


def seed_pillar_payload() -> Dict[str, Any]:
    """Return a plain dict copy of the P1 Content Pruning seed (back-compat)."""
    return _copy_pillar(CONTENT_PRUNING_PILLAR)


def seed_pillars_payload() -> List[Dict[str, Any]]:
    """Return plain dict copies of all P0-P3 seed pillars."""
    return [_copy_pillar(pillar) for pillar in SEED_PILLARS]


__all__: List[str] = [
    "SEED_SLUG",
    "LEGACY_CONTENT_PRUNING_PILLAR_ID",
    "LEGACY_CONTENT_PRUNING_ITEM_IDS",
    "FOUNDATIONS_PILLAR",
    "CONTENT_PRUNING_PILLAR",
    "AEO_AUTHORITY_PILLAR",
    "WATCHLIST_PILLAR",
    "SEED_PILLARS",
    "seed_seo_playbook_sync",
    "seed_seo_playbook",
    "seed_pillar_payload",
    "seed_pillars_payload",
]
