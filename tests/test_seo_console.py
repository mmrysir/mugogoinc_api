"""Tests for the SEO Console & Playbook module.

Covers:
  - idempotent Content Pruning seed (exact weights, SOP rules, 5 items)
  - active pillar listing + item ordering
  - Super Admin pillar upsert / toggle and weight validation
  - default run state, score/status bands, checked-id filtering, cycle isolation
  - recommendation plain-text summary
  - RBAC (Super Admin any BU, assigned Agent, unassigned Agent)
  - zero external API calls
"""

from __future__ import annotations

from typing import Any, Dict
from unittest.mock import patch

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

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
    SEED_SLUG,
    seed_pillar_payload,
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


async def _get_seeded_pillar(client: AsyncClient, headers: Dict[str, str]) -> dict:
    res = await client.get(PILLAR, headers=headers)
    assert res.status_code == 200
    pillars = res.json()
    return next(p for p in pillars if p["slug"] == SEED_SLUG)


# ── Seed ──────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_seed_content_pruning_exact_data_and_idempotency():
    payload = seed_pillar_payload()
    assert payload["slug"] == "content-pruning"
    assert payload["title"] == "Content Pruning"
    assert [i["weight"] for i in payload["items"]] == [20, 25, 20, 20, 15]
    assert sum(i["weight"] for i in payload["items"]) == 100
    assert [i["label"] for i in payload["items"]] == [
        "Multi-Source Data Pulled",
        "4-Bucket Triage Completed",
        "Backlinks Protected",
        "Internal Links Updated",
        "Batch Logged & Monitored",
    ]

    sop = payload["sop_markdown"]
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
    ):
        assert needle in sop

    # Async seed is idempotent and does not overwrite admin edits.
    async with AsyncSessionLocal() as db:
        assert await seed_seo_playbook(db) is False
        pillar = await db.scalar(
            select(SeoPlaybookPillar).where(SeoPlaybookPillar.slug == SEED_SLUG)
        )
        assert pillar is not None
        assert pillar.title == "Content Pruning"
        pillar.title = "Edited Content Pruning"
        await db.commit()
        assert await seed_seo_playbook(db) is False
        await db.refresh(pillar)
        assert pillar.title == "Edited Content Pruning"
        pillar_count = await db.scalar(
            select(func.count()).select_from(SeoPlaybookPillar)
        )
        item_count = await db.scalar(
            select(func.count()).select_from(SeoPlaybookItem)
        )
        assert pillar_count == 1
        assert item_count == 5


@pytest.mark.asyncio
async def test_sync_seed_helper_is_idempotent():
    # Reset so the sync helper inserts fresh rows (the migration path).
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    async with engine.begin() as conn:
        inserted = await conn.run_sync(seed_seo_playbook_sync)
        again = await conn.run_sync(seed_seo_playbook_sync)
    assert inserted is True
    assert again is False
    async with AsyncSessionLocal() as db:
        assert await db.scalar(select(func.count()).select_from(SeoPlaybookPillar)) == 1
        assert await db.scalar(select(func.count()).select_from(SeoPlaybookItem)) == 5


# ── Pillars ───────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_list_pillars_returns_active_with_sorted_items(fixtures):
    async with await _client() as client:
        res = await client.get(PILLAR, headers=fixtures["agent"])
        assert res.status_code == 200
        pillars = res.json()
        assert len(pillars) == 1
        pillar = pillars[0]
        assert pillar["slug"] == "content-pruning"
        assert pillar["is_active"] is True
        assert pillar["summary"].startswith("Trim dead weight")
        assert "crawl budget" in pillar["why_it_matters"]
        items = pillar["items"]
        assert [i["sort_order"] for i in items] == [1, 2, 3, 4, 5]
        assert [i["weight"] for i in items] == [20, 25, 20, 20, 15]
        assert all(i["pillar_id"] == pillar["id"] for i in items)
        assert all(i["agent_instruction"] and i["client_recommendation_template"] for i in items)


@pytest.mark.asyncio
async def test_upsert_pillar_rbac_and_weight_validation(fixtures):
    async with await _client() as client:
        seeded = await _get_seeded_pillar(client, fixtures["admin"])
        base_items = [
            {
                "label": "Step A",
                "agent_instruction": "Do A",
                "client_recommendation_template": "We did A.",
                "weight": 60,
                "sort_order": 2,
            },
            {
                "label": "Step B",
                "agent_instruction": "Do B",
                "client_recommendation_template": "We did B.",
                "weight": 40,
                "sort_order": 1,
            },
        ]
        body = {
            "slug": "technical-audit",
            "title": "Technical Audit",
            "summary": "Summary",
            "why_it_matters": "Because",
            "sop_markdown": "# SOP",
            "is_active": True,
            "items": base_items,
        }

        # Agent cannot create/edit the master playbook.
        res = await client.post(PILLAR, headers=fixtures["agent"], json=body)
        assert res.status_code == 403

        # Weights must sum to 100.
        bad = dict(body, items=[dict(base_items[0], weight=20), dict(base_items[1], weight=20)])
        res = await client.post(PILLAR, headers=fixtures["admin"], json=bad)
        assert res.status_code == 422

        # Weights must be positive integers.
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

        # Valid create.
        res = await client.post(PILLAR, headers=fixtures["admin"], json=body)
        assert res.status_code == 200
        created = res.json()
        assert created["slug"] == "technical-audit"
        assert [i["label"] for i in created["items"]] == ["Step B", "Step A"]
        assert [i["weight"] for i in created["items"]] == [40, 60]
        created_id = created["id"]

        # Upsert by slug updates the same pillar and replaces items.
        updated_items = [
            dict(base_items[0], id=created["items"][1]["id"], label="Step A v2", weight=70),
            dict(base_items[1], id=created["items"][0]["id"], label="Step B v2", weight=30),
        ]
        res = await client.post(
            PILLAR,
            headers=fixtures["admin"],
            json=dict(body, title="Technical Audit v2", items=updated_items),
        )
        assert res.status_code == 200
        updated = res.json()
        assert updated["id"] == created_id
        assert updated["title"] == "Technical Audit v2"
        assert [i["label"] for i in updated["items"]] == ["Step B v2", "Step A v2"]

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
            json={"is_active": False},
        )
        assert res.status_code == 200
        assert res.json()["is_active"] is False

        res = await client.get(PILLAR, headers=fixtures["agent"])
        slugs = [p["slug"] for p in res.json()]
        assert "technical-audit" not in slugs
        assert SEED_SLUG in slugs

        # Seeded pillar remains untouched.
        assert seeded["title"] == "Content Pruning"


# ── Runs ──────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_default_run_state_when_no_run_exists(fixtures):
    async with await _client() as client:
        pillar = await _get_seeded_pillar(client, fixtures["agent"])
        res = await client.get(
            f"/api/v1/business-units/{BU}/seo-console/runs?cycle=2026-Q4",
            headers=fixtures["agent"],
        )
        assert res.status_code == 200
        data = res.json()
        assert data["cycle"] == "2026-Q4"
        assert len(data["pillars"]) == 1
        entry = data["pillars"][0]
        assert entry["pillar"]["id"] == pillar["id"]
        run = entry["run"]
        assert run["score"] == 0
        assert run["status"] == "Action Required"
        assert run["checked_item_ids"] == []
        assert run["notes"] == {}
        assert run["id"] is None
        assert run["business_unit_id"] == BU
        assert run["pillar_id"] == pillar["id"]
        assert run["cycle_label"] == "2026-Q4"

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
        pillar = await _get_seeded_pillar(client, fixtures["agent"])
        pid = pillar["id"]
        items = pillar["items"]
        ids = [i["id"] for i in items]
        url = f"/api/v1/business-units/{BU}/seo-console/pillars/{pid}/runs/2026-Q4"

        # 20 + 25 = 45; bogus + duplicate ids filtered; bogus note key filtered.
        res = await client.put(
            url,
            headers=fixtures["agent"],
            json={
                "checked_item_ids": [ids[0], ids[1], "bogus-item", ids[0]],
                "notes": {ids[0]: "GSC 16mo export", "bogus-item": "nope"},
            },
        )
        assert res.status_code == 200
        run = res.json()
        assert run["score"] == 45
        assert run["status"] == "Action Required"
        assert run["checked_item_ids"] == [ids[0], ids[1]]
        assert run["notes"] == {ids[0]: "GSC 16mo export"}
        assert run["completed_by"] == "agent-seo-1"
        assert run["id"]
        assert run["created_at"] and run["updated_at"]

        # Reload via GET persists the same state.
        res = await client.get(
            f"/api/v1/business-units/{BU}/seo-console/runs?cycle=2026-Q4",
            headers=fixtures["agent"],
        )
        persisted = res.json()["pillars"][0]["run"]
        assert persisted["score"] == 45
        assert persisted["status"] == "Action Required"
        assert persisted["checked_item_ids"] == [ids[0], ids[1]]
        assert persisted["notes"] == {ids[0]: "GSC 16mo export"}

        # 65 -> Needs Review.
        res = await client.put(
            url,
            headers=fixtures["agent"],
            json={"checked_item_ids": ids[:3], "notes": {}},
        )
        assert res.status_code == 200
        assert res.json()["score"] == 65
        assert res.json()["status"] == "Needs Review"

        # 85 -> Healthy.
        res = await client.put(
            url,
            headers=fixtures["agent"],
            json={"checked_item_ids": ids[:4], "notes": {ids[3]: "301 map"}},
        )
        assert res.status_code == 200
        assert res.json()["score"] == 85
        assert res.json()["status"] == "Healthy"

        # 100 -> Healthy.
        res = await client.put(
            url,
            headers=fixtures["agent"],
            json={"checked_item_ids": ids, "notes": {}},
        )
        assert res.status_code == 200
        assert res.json()["score"] == 100
        assert res.json()["status"] == "Healthy"

        # A different cycle starts empty and does not overwrite 2026-Q4.
        res = await client.put(
            f"/api/v1/business-units/{BU}/seo-console/pillars/{pid}/runs/2026-Q3",
            headers=fixtures["agent"],
            json={"checked_item_ids": [ids[0]], "notes": {ids[0]: "Q3 evidence"}},
        )
        assert res.status_code == 200
        assert res.json()["score"] == 20

        res = await client.get(
            f"/api/v1/business-units/{BU}/seo-console/runs?cycle=2026-Q4",
            headers=fixtures["agent"],
        )
        assert res.json()["pillars"][0]["run"]["score"] == 100

        res = await client.get(
            f"/api/v1/business-units/{BU}/seo-console/runs?cycle=2026-Q3",
            headers=fixtures["agent"],
        )
        q3 = res.json()["pillars"][0]["run"]
        assert q3["score"] == 20
        assert q3["notes"] == {ids[0]: "Q3 evidence"}

        # Exactly one row per (bu, pillar, cycle).
        async with AsyncSessionLocal() as db:
            count = await db.scalar(
                select(func.count())
                .select_from(BuSeoChecklistRun)
                .where(BuSeoChecklistRun.business_unit_id == BU)
            )
            assert count == 2


def test_status_bands_boundaries():
    assert status_for_score(0) == "Action Required"
    assert status_for_score(49) == "Action Required"
    assert status_for_score(50) == "Needs Review"
    assert status_for_score(79) == "Needs Review"
    assert status_for_score(80) == "Healthy"
    assert status_for_score(100) == "Healthy"


# ── Recommendation ────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_recommendation_combines_templates_next_steps_score_cycle(fixtures):
    async with await _client() as client:
        pillar = await _get_seeded_pillar(client, fixtures["agent"])
        pid = pillar["id"]
        items = pillar["items"]
        ids = [i["id"] for i in items]

        res = await client.put(
            f"/api/v1/business-units/{BU}/seo-console/pillars/{pid}/runs/2026-Q4",
            headers=fixtures["agent"],
            json={
                "checked_item_ids": [ids[0], ids[1]],
                "notes": {ids[0]: "16 months GSC/GA4/backlinks reviewed"},
            },
        )
        assert res.status_code == 200

        res = await client.get(
            f"/api/v1/business-units/{BU}/seo-console/pillars/{pid}/recommendation?cycle=2026-Q4",
            headers=fixtures["agent"],
        )
        assert res.status_code == 200
        data = res.json()
        assert data["score"] == 45
        assert data["status"] == "Action Required"
        assert data["cycle_label"] == "2026-Q4"
        text = data["recommendation"]
        assert "Content Pruning — 2026-Q4" in text
        assert "45/100" in text
        assert "Action Required" in text
        # Completed templates included.
        assert items[0]["client_recommendation_template"] in text
        assert items[1]["client_recommendation_template"] in text
        # Remaining next-step items listed, but their templates are not.
        for item in items[2:]:
            assert item["label"] in text
            assert item["client_recommendation_template"] not in text
        assert "16 months GSC/GA4/backlinks reviewed" in text

        # No-run cycle yields 0 score and all items as next steps.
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
        for item in items:
            assert item["label"] in data["recommendation"]


# ── RBAC ──────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_rbac_assigned_agent_and_super_admin_scope(fixtures):
    async with await _client() as client:
        pillar = await _get_seeded_pillar(client, fixtures["admin"])
        pid = pillar["id"]
        ids = [i["id"] for i in pillar["items"]]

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
            pillar = await _get_seeded_pillar(client, fixtures["admin"])
            pid = pillar["id"]
            ids = [i["id"] for i in pillar["items"]]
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
