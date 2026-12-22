"""Tests for the SEO & AEO Console module.

Covers:
  - idempotent P0-P3 seed (priority tiers, tracks, weights 100 on scored pillars)
  - legacy Content Pruning -> P1 in-place upgrade
  - active pillar listing, ordering and new fields (avoid_rules, is_scored)
  - Super Admin pillar upsert / toggle and weight validation
  - default run state, score/status bands, checked-id filtering, cycle isolation
  - P3 gate items saved without affecting score + warnings
  - recommendation grouped by completed, guardrails, next-cycle actions
  - RBAC (Super Admin any BU, assigned Agent, unassigned Agent)
  - zero external API calls
"""

from __future__ import annotations

from typing import Any, Dict
from unittest.mock import patch

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text

from app.core.database import AsyncSessionLocal, Base, engine
from app.core.security import create_access_token
from app.main import app
from app.models.business_unit import BusinessUnit
from app.models.organization import Organization, OrgStatus
from app.models.seo_console import (
    BuSeoChecklistRun,
    SeoPlaybookItem,
    SeoPlaybookPillar,
)
from app.models.user import User, UserRole
from app.services.seo_console import status_for_score
from app.services.seo_seed import (
    LEGACY_CONTENT_PRUNING_ITEM_IDS,
    LEGACY_CONTENT_PRUNING_METADATA,
    LEGACY_CONTENT_PRUNING_PILLAR_ID,
    SEED_SLUG,
    seed_pillar_payload,
    seed_pillars_payload,
    seed_seo_playbook,
    seed_seo_playbook_sync,
)

PILLAR = "/api/v1/seo-console/pillars"
BU = "bu-seo-1"
ORG = "org-seo-1"


@pytest_asyncio.fixture(autouse=True)
async def prepare_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    async with AsyncSessionLocal() as db:
        await seed_seo_playbook(db)
        await db.commit()
    yield
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


@pytest_asyncio.fixture
async def fixtures() -> Dict[str, Any]:
    async with AsyncSessionLocal() as db:
        admin = User(
            id="admin-seo-1",
            email="admin-seo@mugogoinc.com",
            name="Admin",
            hashed_password="x",
            role=UserRole.SUPER_ADMIN,
            is_approved=True,
            is_frozen=False,
        )
        agent = User(
            id="agent-seo-1",
            email="agent-seo@mugogoinc.com",
            name="Assigned Agent",
            hashed_password="x",
            role=UserRole.AGENT,
            is_approved=True,
            is_frozen=False,
        )
        outsider = User(
            id="agent-seo-2",
            email="outsider-seo@mugogoinc.com",
            name="Unassigned Agent",
            hashed_password="x",
            role=UserRole.AGENT,
            is_approved=True,
            is_frozen=False,
        )
        db.add_all([admin, agent, outsider])
        await db.flush()
        org = Organization(
            id=ORG,
            name="SEO Test Org",
            status=OrgStatus.ACTIVE,
            created_by_id=admin.id,
            assigned_agent_id=agent.id,
        )
        db.add(org)
        await db.flush()
        bu = BusinessUnit(
            id=BU,
            organization_id=ORG,
            name="SEO Test BU",
            owner_whatsapp_number="+254700000001",
            owner_email="owner-seo@example.com",
        )
        db.add(bu)
        await db.commit()
    return {
        "admin": _headers("admin-seo-1"),
        "agent": _headers("agent-seo-1"),
        "outsider": _headers("agent-seo-2"),
    }


def _headers(user_id: str) -> Dict[str, str]:
    token = create_access_token({"sub": user_id})
    return {"Authorization": f"Bearer {token}"}


async def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _get_pillars(client: AsyncClient, headers: Dict[str, str]) -> list[dict]:
    res = await client.get(PILLAR, headers=headers)
    assert res.status_code == 200
    return res.json()


async def _pillar_by_tier(
    client: AsyncClient, headers: Dict[str, str], tier: str
) -> dict:
    pillars = await _get_pillars(client, headers)
    return next(p for p in pillars if p["priority_tier"] == tier)


# ── Seed ──────────────────────────────────────────────────────────────────────


def test_seed_p0_p3_pillar_definitions_and_weights():
    payloads = seed_pillars_payload()
    assert len(payloads) == 4
    by_tier = {p["priority_tier"]: p for p in payloads}
    assert set(by_tier) == {"P0", "P1", "P2", "P3"}

    p0 = by_tier["P0"]
    assert p0["slug"] == "foundations-hygiene"
    assert p0["title"] == "Foundations & Hygiene"
    assert p0["track"] == "BOTH"
    assert [i["weight"] for i in p0["items"]] == [25, 20, 30, 25]
    assert sum(i["weight"] for i in p0["items"] if i["is_scored"]) == 100

    p1 = by_tier["P1"]
    assert p1["slug"] == SEED_SLUG
    assert p1["title"] == "Quick Wins & Content Pruning"
    assert p1["track"] == "SEO"
    assert [i["label"] for i in p1["items"]] == [
        "Striking-Distance Query Blocks (Pos. 8–15)",
        "4-Bucket Triage (GSC + GA4 + Backlinks)",
        "Backlink & Internal Link Protection",
        "Small-Batch Rollout & Monitoring",
    ]
    assert [i["weight"] for i in p1["items"]] == [25, 25, 25, 25]
    assert sum(i["weight"] for i in p1["items"] if i["is_scored"]) == 100

    p2 = by_tier["P2"]
    assert p2["slug"] == "ai-seo-aeo-authority"
    assert p2["title"] == "AI SEO & AEO Authority"
    assert p2["track"] == "AEO"
    assert [i["weight"] for i in p2["items"]] == [25, 25, 25, 25]
    assert sum(i["weight"] for i in p2["items"] if i["is_scored"]) == 100

    p3 = by_tier["P3"]
    assert p3["slug"] == "watchlist-governance"
    assert p3["title"] == "Watchlist & Governance"
    assert p3["track"] == "BOTH"
    assert len(p3["items"]) == 3
    assert all(i["is_scored"] is False for i in p3["items"])
    assert all(i["weight"] == 0 for i in p3["items"])

    # Every seeded item carries inline guardrails.
    for pillar in payloads:
        for item in pillar["items"]:
            assert item["avoid_rules"], (pillar["slug"], item["label"])

    extensive = "\n".join(
        [p0["sop_markdown"], p1["sop_markdown"], p2["sop_markdown"], p3["sop_markdown"]]
    )
    for needle in (
        "4-Bucket Decision Framework",
        "Keep & Ignore",
        "Update / Refresh",
        "Consolidate & Redirect 301",
        "Delete 404/410",
        "Backlink Protection Rule",
        "Internal Link Cleanup Rule",
        "Small-Batch Rollout Rule",
        "10-20 URLs",
        "Google Search Console",
        "Striking-Distance Query Blocks",
        "passage",
        "semantic triples",
        "JSON-LD",
        "sameAs",
        "entity stacking",
    ):
        assert needle.lower() in extensive.lower(), needle


@pytest.mark.asyncio
async def test_seed_async_is_idempotent_and_does_not_overwrite_edits():
    async with AsyncSessionLocal() as db:
        assert await seed_seo_playbook(db) is False
        pillar = await db.scalar(
            select(SeoPlaybookPillar).where(SeoPlaybookPillar.slug == SEED_SLUG)
        )
        assert pillar is not None
        assert pillar.title == "Quick Wins & Content Pruning"
        pillar.title = "Edited Content Pruning"
        await db.commit()
        assert await seed_seo_playbook(db) is False
        await db.refresh(pillar)
        assert pillar.title == "Edited Content Pruning"
        assert await db.scalar(
            select(func.count()).select_from(SeoPlaybookPillar)
        ) == 4
        assert await db.scalar(
            select(func.count()).select_from(SeoPlaybookItem)
        ) == 15


@pytest.mark.asyncio
async def test_sync_seed_helper_is_idempotent():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    async with engine.begin() as conn:
        inserted = await conn.run_sync(seed_seo_playbook_sync)
        again = await conn.run_sync(seed_seo_playbook_sync)
    assert inserted is True
    assert again is False
    async with AsyncSessionLocal() as db:
        assert await db.scalar(
            select(func.count()).select_from(SeoPlaybookPillar)
        ) == 4
        assert await db.scalar(
            select(func.count()).select_from(SeoPlaybookItem)
        ) == 15
        tiers = (
            await db.execute(select(SeoPlaybookPillar.priority_tier))
        ).scalars().all()
        assert sorted(tiers) == ["P0", "P1", "P2", "P3"]


@pytest.mark.asyncio
async def test_sync_seed_upgrades_untouched_legacy_content_pruning():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    def _insert_legacy(sync_conn) -> None:
        meta = LEGACY_CONTENT_PRUNING_METADATA
        sync_conn.execute(
            text(
                "INSERT INTO seo_playbook_pillars "
                "(id, slug, title, summary, why_it_matters, sop_markdown, "
                "priority_tier, track, is_active) "
                "VALUES (:id, :slug, :title, :summary, :why_it_matters, "
                ":sop_markdown, 'P1', 'BOTH', true)"
            ),
            {
                "id": LEGACY_CONTENT_PRUNING_PILLAR_ID,
                "slug": SEED_SLUG,
                **meta,
            },
        )
        for index, item_id in enumerate(sorted(LEGACY_CONTENT_PRUNING_ITEM_IDS), 1):
            sync_conn.execute(
                text(
                    "INSERT INTO seo_playbook_items "
                    "(id, pillar_id, label, agent_instruction, "
                    "client_recommendation_template, weight, sort_order, "
                    "avoid_rules, is_scored) "
                    "VALUES (:id, :pid, :label, :instr, :tmpl, 20, :order, '[]', true)"
                ),
                {
                    "id": item_id,
                    "pid": LEGACY_CONTENT_PRUNING_PILLAR_ID,
                    "label": f"Legacy Item {index}",
                    "instr": "Legacy instruction",
                    "tmpl": "Legacy template",
                    "order": index,
                },
            )

    async with engine.begin() as conn:
        await conn.run_sync(_insert_legacy)
        changed = await conn.run_sync(seed_seo_playbook_sync)
        again = await conn.run_sync(seed_seo_playbook_sync)
    assert changed is True
    assert again is False

    async with AsyncSessionLocal() as db:
        pillar = await db.scalar(
            select(SeoPlaybookPillar).where(SeoPlaybookPillar.slug == SEED_SLUG)
        )
        assert pillar is not None
        assert pillar.id == LEGACY_CONTENT_PRUNING_PILLAR_ID
        assert pillar.title == "Quick Wins & Content Pruning"
        assert pillar.priority_tier == "P1"
        assert pillar.track == "SEO"
        items = (
            await db.execute(
                select(SeoPlaybookItem)
                .where(SeoPlaybookItem.pillar_id == pillar.id)
                .order_by(SeoPlaybookItem.sort_order)
            )
        ).scalars().all()
        assert len(items) == 4
        assert [i.weight for i in items] == [25, 25, 25, 25]
        assert all(i.is_scored is True for i in items)
        assert all(i.avoid_rules for i in items)
        assert await db.scalar(
            select(func.count()).select_from(SeoPlaybookPillar)
        ) == 4


# ── Pillars ───────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_list_pillars_returns_ordered_tiers_with_new_fields(fixtures):
    async with await _client() as client:
        pillars = await _get_pillars(client, fixtures["agent"])
        assert len(pillars) == 4
        assert [p["priority_tier"] for p in pillars] == ["P0", "P1", "P2", "P3"]
        assert [p["track"] for p in pillars] == ["BOTH", "SEO", "AEO", "BOTH"]

        p0 = pillars[0]
        assert p0["slug"] == "foundations-hygiene"
        assert p0["is_active"] is True
        assert [i["sort_order"] for i in p0["items"]] == [1, 2, 3, 4]
        assert [i["weight"] for i in p0["items"]] == [25, 20, 30, 25]
        assert all(i["is_scored"] is True for i in p0["items"])
        assert all(isinstance(i["avoid_rules"], list) and i["avoid_rules"] for i in p0["items"])
        assert all(i["pillar_id"] == p0["id"] for i in p0["items"])
        assert all(i["agent_instruction"] and i["client_recommendation_template"] for i in p0["items"])

        p3 = pillars[3]
        assert p3["slug"] == "watchlist-governance"
        assert all(i["is_scored"] is False for i in p3["items"])
        assert all(i["weight"] == 0 for i in p3["items"])


@pytest.mark.asyncio
async def test_upsert_pillar_rbac_validation_and_new_fields(fixtures):
    async with await _client() as client:
        base_items = [
            {
                "label": "Step A",
                "agent_instruction": "Do A",
                "client_recommendation_template": "We did A.",
                "weight": 60,
                "sort_order": 2,
                "avoid_rules": ["Avoid A1"],
                "is_scored": True,
            },
            {
                "label": "Step B",
                "agent_instruction": "Do B",
                "client_recommendation_template": "We did B.",
                "weight": 40,
                "sort_order": 1,
                "avoid_rules": [],
                "is_scored": True,
            },
        ]
        body = {
            "slug": "technical-audit",
            "title": "Technical Audit",
            "summary": "Summary",
            "why_it_matters": "Because",
            "sop_markdown": "# SOP",
            "priority_tier": "P2",
            "track": "AEO",
            "is_active": True,
            "items": base_items,
        }

        # Agent cannot create/edit the master playbook.
        res = await client.post(PILLAR, headers=fixtures["agent"], json=body)
        assert res.status_code == 403

        # Scored weights must sum to 100.
        bad = dict(body, items=[dict(base_items[0], weight=20), dict(base_items[1], weight=20)])
        res = await client.post(PILLAR, headers=fixtures["admin"], json=bad)
        assert res.status_code == 422

        # Scored weights must be positive integers.
        for bad_weight in (0, -5, 12.5):
            bad = dict(
                body,
                items=[
                    dict(base_items[0], weight=bad_weight),
                    dict(base_items[1], weight=100 - bad_weight),
                ],
            )
            res = await client.post(PILLAR, headers=fixtures["admin"], json=bad)
            assert res.status_code == 422, bad_weight

        # Invalid tier/track rejected.
        res = await client.post(
            PILLAR, headers=fixtures["admin"], json=dict(body, priority_tier="P9")
        )
        assert res.status_code == 422
        res = await client.post(
            PILLAR, headers=fixtures["admin"], json=dict(body, track="OTHER")
        )
        assert res.status_code == 422

        # Valid create includes new fields.
        res = await client.post(PILLAR, headers=fixtures["admin"], json=body)
        assert res.status_code == 200
        created = res.json()
        assert created["slug"] == "technical-audit"
        assert created["priority_tier"] == "P2"
        assert created["track"] == "AEO"
        assert [i["label"] for i in created["items"]] == ["Step B", "Step A"]
        assert [i["weight"] for i in created["items"]] == [40, 60]
        assert created["items"][1]["avoid_rules"] == ["Avoid A1"]
        created_id = created["id"]

        # Mixed scored + unscored items: scored weights sum to 100; unscored
        # weight does not block creation.
        mixed = dict(
            body,
            slug="mixed-audit",
            items=[
                dict(base_items[0], weight=60, is_scored=True),
                dict(base_items[1], weight=40, is_scored=True),
                {
                    "label": "Gate",
                    "agent_instruction": "Gate check",
                    "client_recommendation_template": "Gate done.",
                    "weight": 25,
                    "sort_order": 3,
                    "avoid_rules": ["Gate guard"],
                    "is_scored": False,
                },
            ],
        )
        res = await client.post(PILLAR, headers=fixtures["admin"], json=mixed)
        assert res.status_code == 200
        mixed_out = res.json()
        assert [i["is_scored"] for i in mixed_out["items"]] == [True, True, False]

        # Watchlist-only pillar: all unscored allowed without sum 100.
        watchlist = dict(
            body,
            slug="watchlist-test",
            priority_tier="P3",
            track="BOTH",
            items=[
                {
                    "label": "Node Gate",
                    "agent_instruction": "Check gate",
                    "client_recommendation_template": "Gate reviewed.",
                    "weight": 0,
                    "sort_order": 1,
                    "avoid_rules": ["No automation"],
                    "is_scored": False,
                }
            ],
        )
        res = await client.post(PILLAR, headers=fixtures["admin"], json=watchlist)
        assert res.status_code == 200
        assert res.json()["items"][0]["is_scored"] is False

        # Upsert by slug updates the same pillar and replaces items.
        updated_items = [
            dict(base_items[0], id=created["items"][1]["id"], label="Step A v2", weight=70),
            dict(base_items[1], id=created["items"][0]["id"], label="Step B v2", weight=30),
            {
                "label": "Step C",
                "agent_instruction": "Do C",
                "client_recommendation_template": "We did C.",
                "weight": 0,
                "sort_order": 3,
                "avoid_rules": ["Avoid C"],
                "is_scored": False,
            },
        ]
        res = await client.post(
            PILLAR,
            headers=fixtures["admin"],
            json=dict(
                body,
                title="Technical Audit v2",
                priority_tier="P3",
                track="BOTH",
                items=updated_items,
            ),
        )
        assert res.status_code == 200
        updated = res.json()
        assert updated["id"] == created_id
        assert updated["title"] == "Technical Audit v2"
        assert updated["priority_tier"] == "P3"
        assert updated["items"][1]["avoid_rules"] == ["Avoid A1"]
        assert [i["label"] for i in updated["items"]] == ["Step B v2", "Step A v2", "Step C"]
        assert [i["weight"] for i in updated["items"]] == [30, 70, 0]
        assert [i["is_scored"] for i in updated["items"]] == [True, True, False]

        # Toggle is_active via PATCH hides it from GET /pillars.
        res = await client.patch(
            f"{PILLAR}/{created_id}",
            headers=fixtures["agent"],
            json={"is_active": False},
        )
        assert res.status_code == 403
        res = await client.patch(
            f"{PILLAR}/{created_id}",
            headers=fixtures["admin"],
            json={"is_active": False, "priority_tier": "P1", "track": "SEO"},
        )
        assert res.status_code == 200
        assert res.json()["is_active"] is False
        assert res.json()["priority_tier"] == "P1"
        assert res.json()["track"] == "SEO"

        res = await client.get(PILLAR, headers=fixtures["agent"])
        slugs = [p["slug"] for p in res.json()]
        assert "technical-audit" not in slugs
        assert SEED_SLUG in slugs

        # Seeded pillars remain untouched.
        p1 = await _pillar_by_tier(client, fixtures["agent"], "P1")
        assert p1["title"] == "Quick Wins & Content Pruning"


# ── Runs ──────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_default_run_state_when_no_run_exists(fixtures):
    async with await _client() as client:
        p1 = await _pillar_by_tier(client, fixtures["agent"], "P1")
        res = await client.get(
            f"/api/v1/business-units/{BU}/seo-console/runs?cycle=2026-Q4",
            headers=fixtures["agent"],
        )
        assert res.status_code == 200
        data = res.json()
        assert data["cycle"] == "2026-Q4"
        assert len(data["pillars"]) == 4
        assert [p["pillar"]["priority_tier"] for p in data["pillars"]] == [
            "P0",
            "P1",
            "P2",
            "P3",
        ]
        entry = next(p for p in data["pillars"] if p["pillar"]["id"] == p1["id"])
        run = entry["run"]
        assert run["score"] == 0
        assert run["status"] == "Action Required"
        assert run["checked_item_ids"] == []
        assert run["notes"] == {}
        assert run["id"] is None
        assert run["business_unit_id"] == BU
        assert run["pillar_id"] == p1["id"]
        assert run["cycle_label"] == "2026-Q4"
        assert isinstance(run["warnings"], list)
        # avoid_rules warnings are present for the seeded pillar.
        assert any(w["code"] == "avoid_rule" for w in run["warnings"])

        # P3 includes the pillar-level watchlist warning.
        p3_entry = data["pillars"][3]
        assert p3_entry["pillar"]["priority_tier"] == "P3"
        assert any(w["code"] == "p3_watchlist" for w in p3_entry["run"]["warnings"])

        # Default cycle falls back to the current quarter.
        res = await client.get(
            f"/api/v1/business-units/{BU}/seo-console/runs",
            headers=fixtures["agent"],
        )
        assert res.status_code == 200
        assert res.json()["cycle"] in {"2026-Q3", "2026-Q4", "2027-Q1"}


@pytest.mark.asyncio
async def test_put_run_filters_scoring_persists_and_isolates_cycles(fixtures):
    async with await _client() as client:
        p0 = await _pillar_by_tier(client, fixtures["agent"], "P0")
        pid = p0["id"]
        items = p0["items"]
        ids = [i["id"] for i in items]  # weights 25, 20, 30, 25
        url = f"/api/v1/business-units/{BU}/seo-console/pillars/{pid}/runs/2026-Q4"

        # 25 + 20 = 45; bogus + duplicate ids filtered; bogus note key filtered.
        res = await client.put(
            url,
            headers=fixtures["agent"],
            json={
                "checked_item_ids": [ids[0], ids[1], "bogus-item", ids[0]],
                "notes": {ids[0]: "16mo GSC export", "bogus-item": "nope"},
            },
        )
        assert res.status_code == 200
        run = res.json()
        assert run["score"] == 45
        assert run["status"] == "Action Required"
        assert run["checked_item_ids"] == [ids[0], ids[1]]
        assert run["notes"] == {ids[0]: "16mo GSC export"}
        assert run["completed_by"] == "agent-seo-1"
        assert run["id"]
        assert run["created_at"] and run["updated_at"]
        assert any(w["code"] == "avoid_rule" for w in run["warnings"])

        # Reload via GET persists the same state.
        res = await client.get(
            f"/api/v1/business-units/{BU}/seo-console/runs?cycle=2026-Q4",
            headers=fixtures["agent"],
        )
        persisted = next(
            p for p in res.json()["pillars"] if p["pillar"]["id"] == pid
        )["run"]
        assert persisted["score"] == 45
        assert persisted["status"] == "Action Required"
        assert persisted["checked_item_ids"] == [ids[0], ids[1]]
        assert persisted["notes"] == {ids[0]: "16mo GSC export"}

        # 25 + 20 + 30 = 75 -> Needs Review.
        res = await client.put(
            url,
            headers=fixtures["agent"],
            json={"checked_item_ids": ids[:3], "notes": {}},
        )
        assert res.status_code == 200
        assert res.json()["score"] == 75
        assert res.json()["status"] == "Needs Review"

        # 100 -> Healthy.
        res = await client.put(
            url,
            headers=fixtures["agent"],
            json={"checked_item_ids": ids, "notes": {ids[3]: "301 map"}},
        )
        assert res.status_code == 200
        assert res.json()["score"] == 100
        assert res.json()["status"] == "Healthy"

        # P1 (25 * 4): two items = 50 -> Needs Review.
        p1 = await _pillar_by_tier(client, fixtures["agent"], "P1")
        p1_url = f"/api/v1/business-units/{BU}/seo-console/pillars/{p1['id']}/runs/2026-Q4"
        res = await client.put(
            p1_url,
            headers=fixtures["agent"],
            json={
                "checked_item_ids": [p1["items"][0]["id"], p1["items"][1]["id"]],
                "notes": {},
            },
        )
        assert res.status_code == 200
        assert res.json()["score"] == 50
        assert res.json()["status"] == "Needs Review"

        # A different cycle starts empty and does not overwrite 2026-Q4.
        res = await client.put(
            f"/api/v1/business-units/{BU}/seo-console/pillars/{pid}/runs/2026-Q3",
            headers=fixtures["agent"],
            json={"checked_item_ids": [ids[0]], "notes": {ids[0]: "Q3 evidence"}},
        )
        assert res.status_code == 200
        assert res.json()["score"] == 25

        res = await client.get(
            f"/api/v1/business-units/{BU}/seo-console/runs?cycle=2026-Q4",
            headers=fixtures["agent"],
        )
        p0_run = next(
            p for p in res.json()["pillars"] if p["pillar"]["id"] == pid
        )["run"]
        assert p0_run["score"] == 100

        res = await client.get(
            f"/api/v1/business-units/{BU}/seo-console/runs?cycle=2026-Q3",
            headers=fixtures["agent"],
        )
        q3 = next(
            p for p in res.json()["pillars"] if p["pillar"]["id"] == pid
        )["run"]
        assert q3["score"] == 25
        assert q3["notes"] == {ids[0]: "Q3 evidence"}

        # Exactly one row per (bu, pillar, cycle): 3 total.
        async with AsyncSessionLocal() as db:
            count = await db.scalar(
                select(func.count())
                .select_from(BuSeoChecklistRun)
                .where(BuSeoChecklistRun.business_unit_id == BU)
            )
            assert count == 3


@pytest.mark.asyncio
async def test_p3_watchlist_saved_but_not_scored_and_warns(fixtures):
    async with await _client() as client:
        p3 = await _pillar_by_tier(client, fixtures["agent"], "P3")
        pid = p3["id"]
        ids = [i["id"] for i in p3["items"]]
        assert len(ids) == 3
        assert all(i["weight"] == 0 and i["is_scored"] is False for i in p3["items"])

        res = await client.put(
            f"/api/v1/business-units/{BU}/seo-console/pillars/{pid}/runs/2026-Q4",
            headers=fixtures["agent"],
            json={
                "checked_item_ids": ids,
                "notes": {
                    ids[0]: "QA capacity: 4 posts/week confirmed",
                    ids[1]: "No automated entity stacking",
                },
            },
        )
        assert res.status_code == 200
        run = res.json()
        assert run["score"] == 0
        assert run["status"] == "Action Required"
        assert run["checked_item_ids"] == ids
        assert run["notes"][ids[0]].startswith("QA capacity")
        codes = [w["code"] for w in run["warnings"]]
        assert codes.count("p3_gate") == 3
        assert "p3_watchlist" in codes
        assert "avoid_rule" in codes
        assert any("not add points" in w["message"] for w in run["warnings"])

        # Cycle-isolated notes persist for the P3 gate pillar.
        res = await client.get(
            f"/api/v1/business-units/{BU}/seo-console/runs?cycle=2026-Q4",
            headers=fixtures["agent"],
        )
        p3_run = next(
            p for p in res.json()["pillars"] if p["pillar"]["id"] == pid
        )["run"]
        assert p3_run["score"] == 0
        assert p3_run["checked_item_ids"] == ids
        assert p3_run["notes"][ids[0]].startswith("QA capacity")

        # Mixed pillar: only is_scored items add points.
        mixed = {
            "slug": "mixed-scoring-test",
            "title": "Mixed Scoring Test",
            "summary": "S",
            "why_it_matters": "W",
            "sop_markdown": "# SOP",
            "priority_tier": "P1",
            "track": "BOTH",
            "is_active": True,
            "items": [
                {
                    "label": "Scored A",
                    "agent_instruction": "A",
                    "client_recommendation_template": "TA",
                    "weight": 60,
                    "sort_order": 1,
                    "avoid_rules": ["Rule A"],
                    "is_scored": True,
                },
                {
                    "label": "Scored B",
                    "agent_instruction": "B",
                    "client_recommendation_template": "TB",
                    "weight": 40,
                    "sort_order": 2,
                    "avoid_rules": [],
                    "is_scored": True,
                },
                {
                    "label": "Unscored Gate",
                    "agent_instruction": "C",
                    "client_recommendation_template": "TC",
                    "weight": 25,
                    "sort_order": 3,
                    "avoid_rules": ["Rule C"],
                    "is_scored": False,
                },
            ],
        }
        res = await client.post(PILLAR, headers=fixtures["admin"], json=mixed)
        assert res.status_code == 200
        created = res.json()
        res = await client.put(
            f"/api/v1/business-units/{BU}/seo-console/pillars/{created['id']}/runs/2026-Q4",
            headers=fixtures["agent"],
            json={
                "checked_item_ids": [created["items"][0]["id"], created["items"][2]["id"]],
                "notes": {},
            },
        )
        assert res.status_code == 200
        run = res.json()
        assert run["score"] == 60  # 60 + unscored 25 ignored
        assert any(w["code"] == "p3_gate" for w in run["warnings"])


def test_status_bands_boundaries():
    assert status_for_score(0) == "Action Required"
    assert status_for_score(49) == "Action Required"
    assert status_for_score(50) == "Needs Review"
    assert status_for_score(79) == "Needs Review"
    assert status_for_score(80) == "Healthy"
    assert status_for_score(100) == "Healthy"


# ── Recommendation ────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_recommendation_grouped_completed_guardrails_next_cycle(fixtures):
    async with await _client() as client:
        p1 = await _pillar_by_tier(client, fixtures["agent"], "P1")
        pid = p1["id"]
        items = p1["items"]
        ids = [i["id"] for i in items]

        res = await client.put(
            f"/api/v1/business-units/{BU}/seo-console/pillars/{pid}/runs/2026-Q4",
            headers=fixtures["agent"],
            json={
                "checked_item_ids": [ids[0], ids[1]],
                "notes": {ids[0]: "16 months GSC positions 8-15 reviewed"},
            },
        )
        assert res.status_code == 200
        assert res.json()["score"] == 50

        res = await client.get(
            f"/api/v1/business-units/{BU}/seo-console/pillars/{pid}/recommendation?cycle=2026-Q4",
            headers=fixtures["agent"],
        )
        assert res.status_code == 200
        data = res.json()
        assert data["score"] == 50
        assert data["status"] == "Needs Review"
        assert data["cycle_label"] == "2026-Q4"
        text_out = data["recommendation"]
        assert "Quick Wins & Content Pruning — 2026-Q4" in text_out
        assert "50/100" in text_out
        assert "Completed:" in text_out
        assert items[0]["client_recommendation_template"] in text_out
        assert items[1]["client_recommendation_template"] in text_out
        assert "Guardrails (avoid):" in text_out
        assert items[0]["avoid_rules"][0] in text_out
        assert "Next-cycle actions:" in text_out
        for item in items[2:]:
            assert item["label"] in text_out
            assert item["client_recommendation_template"] not in text_out
        assert "16 months GSC positions 8-15 reviewed" in text_out

        # No-run cycle yields 0 score and all items as next-cycle actions.
        res = await client.get(
            f"/api/v1/business-units/{BU}/seo-console/pillars/{pid}/recommendation?cycle=2027-Q1",
            headers=fixtures["agent"],
        )
        assert res.status_code == 200
        data = res.json()
        assert data["score"] == 0
        assert "0/100" in data["recommendation"]
        assert "2027-Q1" in data["recommendation"]
        assert "Completed:" not in data["recommendation"]
        assert "Guardrails (avoid):" in data["recommendation"]
        assert "Next-cycle actions:" in data["recommendation"]
        for item in items:
            assert item["label"] in data["recommendation"]


# ── RBAC ──────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_rbac_assigned_agent_and_super_admin_scope(fixtures):
    async with await _client() as client:
        p1 = await _pillar_by_tier(client, fixtures["admin"], "P1")
        pid = p1["id"]
        ids = [i["id"] for i in p1["items"]]

        # Unassigned agent is blocked on all BU-scoped endpoints.
        res = await client.get(
            f"/api/v1/business-units/{BU}/seo-console/runs?cycle=2026-Q4",
            headers=fixtures["outsider"],
        )
        assert res.status_code == 403
        res = await client.put(
            f"/api/v1/business-units/{BU}/seo-console/pillars/{pid}/runs/2026-Q4",
            headers=fixtures["outsider"],
            json={"checked_item_ids": [ids[0]], "notes": {}},
        )
        assert res.status_code == 403
        res = await client.get(
            f"/api/v1/business-units/{BU}/seo-console/pillars/{pid}/recommendation?cycle=2026-Q4",
            headers=fixtures["outsider"],
        )
        assert res.status_code == 403

        # Unassigned agent can still read the active playbook.
        res = await client.get(PILLAR, headers=fixtures["outsider"])
        assert res.status_code == 200

        # Super Admin can update any BU and is recorded as completed_by.
        res = await client.put(
            f"/api/v1/business-units/{BU}/seo-console/pillars/{pid}/runs/2026-Q4",
            headers=fixtures["admin"],
            json={"checked_item_ids": [ids[0]], "notes": {}},
        )
        assert res.status_code == 200
        assert res.json()["completed_by"] == "admin-seo-1"

        # Missing BU/pillar return 404.
        res = await client.get(
            "/api/v1/business-units/missing-bu/seo-console/runs?cycle=2026-Q4",
            headers=fixtures["admin"],
        )
        assert res.status_code == 404
        res = await client.put(
            f"/api/v1/business-units/{BU}/seo-console/pillars/missing-pillar/runs/2026-Q4",
            headers=fixtures["admin"],
            json={"checked_item_ids": [], "notes": {}},
        )
        assert res.status_code == 404


# ── Decoupling ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_no_external_api_calls(fixtures):
    external_targets = [
        "app.services.places.search_places_near",
        "app.services.places.fetch_google_place_details",
        "app.services.places.fetch_place_details_from_url",
        "app.services.places.resolve_and_persist_business_unit_gbp",
        "app.services.scraper.scrape_client_website",
        "app.services.opencode_client.synthesize_ci_insights",
    ]
    patches = [
        patch(target, side_effect=AssertionError(f"External call attempted: {target}"))
        for target in external_targets
    ]
    for p in patches:
        p.start()
    try:
        async with await _client() as client:
            res = await client.get(PILLAR, headers=fixtures["admin"])
            assert res.status_code == 200
            p0 = await _pillar_by_tier(client, fixtures["admin"], "P0")
            pid = p0["id"]
            ids = [i["id"] for i in p0["items"]]
            res = await client.get(
                f"/api/v1/business-units/{BU}/seo-console/runs?cycle=2026-Q4",
                headers=fixtures["agent"],
            )
            assert res.status_code == 200
            res = await client.put(
                f"/api/v1/business-units/{BU}/seo-console/pillars/{pid}/runs/2026-Q4",
                headers=fixtures["agent"],
                json={"checked_item_ids": [ids[0]], "notes": {ids[0]: "note"}},
            )
            assert res.status_code == 200
            res = await client.get(
                f"/api/v1/business-units/{BU}/seo-console/pillars/{pid}/recommendation?cycle=2026-Q4",
                headers=fixtures["agent"],
            )
            assert res.status_code == 200
    finally:
        for p in patches:
            p.stop()
