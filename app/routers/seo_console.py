"""SEO Console & Playbook endpoints.

Human-in-the-loop agency execution console. Every endpoint here is pure
database read/write — no Google Places, PageSpeed, OpenRouter or other external
API calls are made.

Endpoints (under /api/v1):
  GET    /seo-console/pillars
  POST   /seo-console/pillars                       (Super Admin)
  PATCH  /seo-console/pillars/{pillar_id}           (Super Admin)
  GET    /business-units/{bu_id}/seo-console/runs?cycle=2026-Q4
  PUT    /business-units/{bu_id}/seo-console/pillars/{pillar_id}/runs/{cycle}
  GET    /business-units/{bu_id}/seo-console/pillars/{pillar_id}/recommendation?cycle=2026-Q4
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import get_db
from app.models.business_unit import BusinessUnit
from app.models.organization import Organization
from app.models.seo_console import (
    BuSeoChecklistRun,
    SeoPlaybookItem,
    SeoPlaybookPillar,
)
from app.models.user import User, UserRole
from app.routers.auth import get_current_user, require_role
from app.routers.organizations import _can_access
from app.schemas.seo_console import (
    SeoPillarRunOut,
    SeoPlaybookPillarIn,
    SeoPlaybookPillarOut,
    SeoPlaybookPillarPatchIn,
    SeoRecommendationOut,
    SeoRunOut,
    SeoRunUpdateIn,
    SeoRunsResponse,
)
from app.services.seo_console import (
    build_recommendation,
    build_run_warnings,
    current_cycle_label,
    filter_checked_ids,
    filter_notes,
    score_for_items,
    status_for_score,
)

router = APIRouter(tags=["SEO Console"])

_TIER_ORDER = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}


# ── Helpers ───────────────────────────────────────────────────────────────────


async def _load_bu(db: AsyncSession, bu_id: str) -> BusinessUnit:
    bu = await db.scalar(select(BusinessUnit).where(BusinessUnit.id == bu_id))
    if bu is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Business Unit not found",
        )
    return bu


async def _require_bu_access(
    db: AsyncSession, bu: BusinessUnit, user: User
) -> None:
    org = await db.scalar(
        select(Organization).where(Organization.id == bu.organization_id)
    )
    if org is None or not await _can_access(user, org, db):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to this Business Unit",
        )


def _normalize_cycle(cycle: Optional[str]) -> str:
    label = (cycle or current_cycle_label()).strip()
    if not label:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="cycle must be a non-empty label such as 2026-Q4",
        )
    if len(label) > 32:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="cycle label must be 32 characters or fewer",
        )
    return label


async def _load_pillar(
    db: AsyncSession, pillar_id: str
) -> SeoPlaybookPillar:
    pillar = await db.scalar(
        select(SeoPlaybookPillar)
        .options(selectinload(SeoPlaybookPillar.items))
        .where(SeoPlaybookPillar.id == pillar_id)
    )
    if pillar is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Playbook pillar not found",
        )
    pillar.items.sort(key=lambda item: (item.sort_order, item.label))
    return pillar


async def _load_active_pillars(db: AsyncSession) -> List[SeoPlaybookPillar]:
    result = await db.execute(
        select(SeoPlaybookPillar)
        .options(selectinload(SeoPlaybookPillar.items))
        .where(SeoPlaybookPillar.is_active.is_(True))
    )
    pillars = list(result.scalars().all())
    pillars.sort(
        key=lambda pillar: (
            _TIER_ORDER.get(pillar.priority_tier or "P1", 9),
            pillar.title,
        )
    )
    for pillar in pillars:
        pillar.items.sort(key=lambda item: (item.sort_order, item.label))
    return pillars


async def _load_run(
    db: AsyncSession, bu_id: str, pillar_id: str, cycle_label: str
) -> Optional[BuSeoChecklistRun]:
    return await db.scalar(
        select(BuSeoChecklistRun).where(
            BuSeoChecklistRun.business_unit_id == bu_id,
            BuSeoChecklistRun.pillar_id == pillar_id,
            BuSeoChecklistRun.cycle_label == cycle_label,
        )
    )


def _build_run_out(
    *,
    bu_id: str,
    pillar: SeoPlaybookPillar,
    cycle_label: str,
    run: Optional[BuSeoChecklistRun],
) -> SeoRunOut:
    items = list(pillar.items)
    if run is None:
        return SeoRunOut(
            id=None,
            business_unit_id=bu_id,
            pillar_id=pillar.id,
            cycle_label=cycle_label,
            score=0,
            status=status_for_score(0),
            checked_item_ids=[],
            notes={},
            warnings=build_run_warnings(pillar, items, []),
            completed_by=None,
            created_at=None,
            updated_at=None,
        )

    checked = filter_checked_ids(items, run.checked_item_ids or [])
    notes = filter_notes(items, run.notes or {})
    score = score_for_items(items, checked)
    return SeoRunOut(
        id=run.id,
        business_unit_id=bu_id,
        pillar_id=pillar.id,
        cycle_label=run.cycle_label,
        score=score,
        status=status_for_score(score),
        checked_item_ids=checked,
        notes=notes,
        warnings=build_run_warnings(pillar, items, checked),
        completed_by=run.completed_by,
        created_at=run.created_at,
        updated_at=run.updated_at,
    )


# ── Master playbook ───────────────────────────────────────────────────────────


@router.get("/seo-console/pillars", response_model=List[SeoPlaybookPillarOut])
async def list_pillars(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> List[SeoPlaybookPillar]:
    """All active playbook pillars with nested items sorted by sort_order."""
    return await _load_active_pillars(db)


@router.post("/seo-console/pillars", response_model=SeoPlaybookPillarOut)
async def upsert_pillar(
    body: SeoPlaybookPillarIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.SUPER_ADMIN)),
) -> SeoPlaybookPillar:
    """Create or update a master playbook pillar and its items (Super Admin)."""
    now = datetime.now(timezone.utc)

    pillar: Optional[SeoPlaybookPillar] = None
    if body.id:
        pillar = await db.scalar(
            select(SeoPlaybookPillar).where(SeoPlaybookPillar.id == body.id)
        )
        if pillar is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Playbook pillar not found",
            )
    else:
        pillar = await db.scalar(
            select(SeoPlaybookPillar).where(SeoPlaybookPillar.slug == body.slug)
        )

    # Slug must remain unique across pillars.
    slug_conflict = await db.scalar(
        select(SeoPlaybookPillar).where(
            SeoPlaybookPillar.slug == body.slug,
            SeoPlaybookPillar.id != (pillar.id if pillar is not None else ""),
        )
    )
    if slug_conflict is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"A pillar with slug '{body.slug}' already exists",
        )

    if pillar is None:
        pillar = SeoPlaybookPillar(
            id=str(uuid.uuid4()),
            slug=body.slug,
            title=body.title,
            summary=body.summary,
            why_it_matters=body.why_it_matters,
            sop_markdown=body.sop_markdown,
            priority_tier=body.priority_tier,
            track=body.track,
            is_active=body.is_active,
            created_at=now,
            updated_at=now,
        )
        db.add(pillar)
        await db.flush()
    else:
        pillar.slug = body.slug
        pillar.title = body.title
        pillar.summary = body.summary
        pillar.why_it_matters = body.why_it_matters
        pillar.sop_markdown = body.sop_markdown
        pillar.priority_tier = body.priority_tier
        pillar.track = body.track
        pillar.is_active = body.is_active
        pillar.updated_at = now

    existing_result = await db.execute(
        select(SeoPlaybookItem).where(SeoPlaybookItem.pillar_id == pillar.id)
    )
    existing_items = {
        item.id: item for item in existing_result.scalars().all()
    }

    kept_ids: set[str] = set()
    for item_in in body.items:
        if item_in.id:
            if item_in.id in kept_ids:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Duplicate item id '{item_in.id}' in payload",
                )
            item = existing_items.get(item_in.id)
            if item is None:
                other = await db.get(SeoPlaybookItem, item_in.id)
                if other is not None and other.pillar_id != pillar.id:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Item id '{item_in.id}' belongs to another pillar",
                    )
                item = SeoPlaybookItem(
                    id=item_in.id,
                    pillar_id=pillar.id,
                    label=item_in.label,
                    agent_instruction=item_in.agent_instruction,
                    client_recommendation_template=item_in.client_recommendation_template,
                    weight=item_in.weight,
                    sort_order=item_in.sort_order,
                    avoid_rules=list(item_in.avoid_rules),
                    is_scored=item_in.is_scored,
                )
                db.add(item)
            else:
                item.label = item_in.label
                item.agent_instruction = item_in.agent_instruction
                item.client_recommendation_template = item_in.client_recommendation_template
                item.weight = item_in.weight
                item.sort_order = item_in.sort_order
                item.avoid_rules = list(item_in.avoid_rules)
                item.is_scored = item_in.is_scored
            kept_ids.add(item.id)
        else:
            item = SeoPlaybookItem(
                id=str(uuid.uuid4()),
                pillar_id=pillar.id,
                label=item_in.label,
                agent_instruction=item_in.agent_instruction,
                client_recommendation_template=item_in.client_recommendation_template,
                weight=item_in.weight,
                sort_order=item_in.sort_order,
                avoid_rules=list(item_in.avoid_rules),
                is_scored=item_in.is_scored,
            )
            db.add(item)
            kept_ids.add(item.id)

    for item_id, item in existing_items.items():
        if item_id not in kept_ids:
            await db.delete(item)

    await db.commit()
    return await _load_pillar(db, pillar.id)


@router.patch(
    "/seo-console/pillars/{pillar_id}", response_model=SeoPlaybookPillarOut
)
async def patch_pillar(
    pillar_id: str,
    body: SeoPlaybookPillarPatchIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.SUPER_ADMIN)),
) -> SeoPlaybookPillar:
    """Edit pillar metadata or toggle is_active (Super Admin)."""
    pillar = await db.scalar(
        select(SeoPlaybookPillar).where(SeoPlaybookPillar.id == pillar_id)
    )
    if pillar is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Playbook pillar not found",
        )

    updates = body.model_dump(exclude_unset=True)
    if "slug" in updates and updates["slug"] != pillar.slug:
        conflict = await db.scalar(
            select(SeoPlaybookPillar).where(
                SeoPlaybookPillar.slug == updates["slug"],
                SeoPlaybookPillar.id != pillar.id,
            )
        )
        if conflict is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"A pillar with slug '{updates['slug']}' already exists",
            )

    for field, value in updates.items():
        if value is not None:
            setattr(pillar, field, value)
    pillar.updated_at = datetime.now(timezone.utc)
    await db.commit()
    return await _load_pillar(db, pillar.id)


# ── Business Unit runs ────────────────────────────────────────────────────────


@router.get(
    "/business-units/{bu_id}/seo-console/runs",
    response_model=SeoRunsResponse,
)
async def get_bu_runs(
    bu_id: str,
    cycle: Optional[str] = Query(None, max_length=32),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SeoRunsResponse:
    """Active pillars paired with this BU's run state for the requested cycle."""
    bu = await _load_bu(db, bu_id)
    await _require_bu_access(db, bu, current_user)
    cycle_label = _normalize_cycle(cycle)

    pillars = await _load_active_pillars(db)
    runs_result = await db.execute(
        select(BuSeoChecklistRun).where(
            BuSeoChecklistRun.business_unit_id == bu_id,
            BuSeoChecklistRun.cycle_label == cycle_label,
        )
    )
    runs_by_pillar = {
        run.pillar_id: run for run in runs_result.scalars().all()
    }

    return SeoRunsResponse(
        cycle=cycle_label,
        pillars=[
            SeoPillarRunOut(
                pillar=SeoPlaybookPillarOut.model_validate(pillar),
                run=_build_run_out(
                    bu_id=bu_id,
                    pillar=pillar,
                    cycle_label=cycle_label,
                    run=runs_by_pillar.get(pillar.id),
                ),
            )
            for pillar in pillars
        ],
    )


@router.put(
    "/business-units/{bu_id}/seo-console/pillars/{pillar_id}/runs/{cycle}",
    response_model=SeoRunOut,
)
async def save_bu_run(
    bu_id: str,
    pillar_id: str,
    cycle: str,
    body: SeoRunUpdateIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SeoRunOut:
    """Save a checklist run for a BU/pillar/cycle (upsert)."""
    bu = await _load_bu(db, bu_id)
    await _require_bu_access(db, bu, current_user)
    cycle_label = _normalize_cycle(cycle)
    pillar = await _load_pillar(db, pillar_id)
    items = list(pillar.items)

    checked = filter_checked_ids(items, body.checked_item_ids)
    notes = filter_notes(items, body.notes)
    score = score_for_items(items, checked)
    now = datetime.now(timezone.utc)

    run = await _load_run(db, bu_id, pillar_id, cycle_label)
    if run is None:
        run = BuSeoChecklistRun(
            id=str(uuid.uuid4()),
            business_unit_id=bu_id,
            pillar_id=pillar_id,
            cycle_label=cycle_label,
            score=score,
            checked_item_ids=checked,
            notes=notes,
            completed_by=current_user.id,
            created_at=now,
            updated_at=now,
        )
        db.add(run)
    else:
        run.score = score
        run.checked_item_ids = checked
        run.notes = notes
        run.completed_by = current_user.id
        run.updated_at = now

    await db.commit()
    return _build_run_out(
        bu_id=bu_id, pillar=pillar, cycle_label=cycle_label, run=run
    )


@router.get(
    "/business-units/{bu_id}/seo-console/pillars/{pillar_id}/recommendation",
    response_model=SeoRecommendationOut,
)
async def get_bu_recommendation(
    bu_id: str,
    pillar_id: str,
    cycle: Optional[str] = Query(None, max_length=32),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SeoRecommendationOut:
    """Plain-text client summary for a BU/pillar/cycle."""
    bu = await _load_bu(db, bu_id)
    await _require_bu_access(db, bu, current_user)
    cycle_label = _normalize_cycle(cycle)
    pillar = await _load_pillar(db, pillar_id)
    run = await _load_run(db, bu_id, pillar_id, cycle_label)
    run_out = _build_run_out(
        bu_id=bu_id, pillar=pillar, cycle_label=cycle_label, run=run
    )

    text = build_recommendation(
        pillar=pillar,
        items=list(pillar.items),
        checked_item_ids=run_out.checked_item_ids,
        notes=run_out.notes,
        cycle_label=cycle_label,
    )
    return SeoRecommendationOut(
        business_unit_id=bu_id,
        pillar_id=pillar_id,
        cycle_label=cycle_label,
        score=run_out.score,
        status=run_out.status,
        recommendation=text,
    )
