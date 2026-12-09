from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.routers.auth import get_current_user
from app.models.audit import AuditLead
from app.models.business_unit import BusinessUnit
from app.models.organization import Organization
from pydantic import BaseModel, Field
from app.models.tenant_channels import AgentOrgAssignment
from app.models.user import User, UserRole
from app.services.ci_errors import CIError, CIErrorCode
from app.services.ci_readiness import check_readiness
from app.schemas.business_unit import (
    BusinessUnitCreate,
    BusinessUnitListResponse,
    BusinessUnitResponse,
    BusinessUnitUpdate,
)

router = APIRouter(
    prefix="/business-units",
    tags=["Business Units"],
    dependencies=[Depends(get_current_user)],
)

logger = logging.getLogger("mugogo.business_units")


def _ci_error_to_http(e: CIError) -> HTTPException:
    """Map a typed CI error to an HTTP exception with a structured body."""
    status_map = {
        CIErrorCode.NOT_READY: 422,
        CIErrorCode.QUOTA_EXCEEDED: 429,
        CIErrorCode.ZERO_RESULTS: 200,
        CIErrorCode.API_ERROR: 502,
        CIErrorCode.LLM_UNAVAILABLE: 503,
    }
    http_status = status_map.get(e.code, 500)
    detail = {"error_code": e.code.value, "detail": e.detail}
    return HTTPException(status_code=http_status, detail=detail)


def _require_ci_ready(bu: BusinessUnit) -> None:
    """Raise a 422 not_ready response if the BU is missing hard CI anchors."""
    blockers, _warnings = check_readiness(bu)
    if blockers:
        raise HTTPException(
            status_code=422,
            detail={"error_code": CIErrorCode.NOT_READY.value, "detail": "Missing anchors: " + ", ".join(blockers), "missing": blockers},
        )


@router.get("", response_model=BusinessUnitListResponse)
async def list_business_units(
    organization_id: Optional[str] = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BusinessUnitListResponse:
    q = select(BusinessUnit)

    if current_user.role == UserRole.SUPER_ADMIN:
        # Super admins see all business units
        if organization_id:
            q = q.where(BusinessUnit.organization_id == organization_id)
    elif current_user.role == UserRole.MANAGER:
        # Managers see BUs from orgs they created or are assigned to
        manager_org_ids = select(Organization.id).where(
            (Organization.created_by_id == current_user.id)
            | (Organization.assigned_agent_id == current_user.id)
        )
        q = q.where(BusinessUnit.organization_id.in_(manager_org_ids))
        if organization_id:
            q = q.where(BusinessUnit.organization_id == organization_id)
    else:
        # Agents only see BUs from their assigned organizations
        agent_org_ids = select(Organization.id).where(
            (Organization.assigned_agent_id == current_user.id)
            | (Organization.id.in_(
                select(AgentOrgAssignment.org_id).where(AgentOrgAssignment.agent_id == current_user.id)
            ))
        )
        q = q.where(BusinessUnit.organization_id.in_(agent_org_ids))
        if organization_id:
            q = q.where(BusinessUnit.organization_id == organization_id)

    count_result = await db.execute(select(func.count()).select_from(q.subquery()))
    total = count_result.scalar_one()

    result = await db.execute(
        q.order_by(BusinessUnit.created_at.desc()).offset(skip).limit(limit)
    )
    items = result.scalars().all()
    return BusinessUnitListResponse(total=total, items=list(items))


@router.post("", response_model=BusinessUnitResponse, status_code=status.HTTP_201_CREATED)
async def create_business_unit(
    body: BusinessUnitCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BusinessUnit:
    if current_user.role not in (UserRole.SUPER_ADMIN, UserRole.MANAGER):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient privileges to create business units",
        )
    # Validate parent org exists
    org_result = await db.execute(
        select(Organization).where(Organization.id == body.organization_id)
    )
    if not org_result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Organization not found")

    bu = BusinessUnit(
        id=str(uuid.uuid4()),
        organization_id=body.organization_id,
        name=body.name,
        route_type=body.route_type,
        webhook_url=body.webhook_url,
        owner_whatsapp_number=body.owner_whatsapp_number,
        owner_email=body.owner_email,
        created_at=datetime.now(timezone.utc),
    )
    db.add(bu)
    await db.flush()
    # Creation rarely has coordinates, but run the conservative binder if it
    # does. It is a no-op for an untrusted/missing anchor.
    try:
        from app.services.ci_autobind import autobind_place_id

        await autobind_place_id(db, bu)
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("Place ID auto-bind failed on create for %s: %s", bu.id, exc)
    return bu


@router.get("/{bu_id}", response_model=BusinessUnitResponse)
async def get_business_unit(
    bu_id: str,
    db: AsyncSession = Depends(get_db),
) -> BusinessUnit:
    result = await db.execute(select(BusinessUnit).where(BusinessUnit.id == bu_id))
    bu = result.scalar_one_or_none()
    if not bu:
        raise HTTPException(status_code=404, detail="Business Unit not found")
    return bu


@router.patch("/{bu_id}", response_model=BusinessUnitResponse)
async def update_business_unit(
    bu_id: str,
    body: BusinessUnitUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BusinessUnit:
    if current_user.role not in (UserRole.SUPER_ADMIN, UserRole.MANAGER):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient privileges to edit business units",
        )
    result = await db.execute(select(BusinessUnit).where(BusinessUnit.id == bu_id))
    bu = result.scalar_one_or_none()
    if not bu:
        raise HTTPException(status_code=404, detail="Business Unit not found")

    import json as _json

    updates = body.model_dump(exclude_unset=True)
    confirm_coordinates = bool(updates.pop("confirm_coordinates", False))
    from app.services.ci_integrity import conflict_detail, find_gbp_conflict

    if updates.get("google_business_place_id"):
        other = await find_gbp_conflict(
            db, updates["google_business_place_id"], exclude_bu_id=bu.id
        )
        if other is not None:
            raise HTTPException(status_code=409, detail=conflict_detail(other))

    gbp_changed = (
        "google_business_place_id" in updates and updates["google_business_place_id"] != bu.google_business_place_id
    ) or (
        "google_business_map_url" in updates and updates["google_business_map_url"] != bu.google_business_map_url
    )

    # Provenance is promoted only when the coordinates change or the user
    # explicitly confirms them (checkbox). Re-saving pre-filled provisional
    # values must not turn a city geocode into a trusted anchor.
    from app.services.ci_coordinates import (
        apply_coordinate_provenance,
        coordinates_trusted,
    )

    provenance_changed = apply_coordinate_provenance(
        bu, updates, confirm_coordinates
    )

    metadata_update = updates.pop("metadata", None)
    for field, value in updates.items():
        setattr(bu, field, value)

    if isinstance(metadata_update, dict):
        meta = dict(bu.extra_metadata or {})
        meta.update(metadata_update)
        bu.extra_metadata = meta

    if (
        provenance_changed
        and not (bu.google_business_place_id or "").strip()
        and coordinates_trusted(bu)
    ):
        try:
            from app.services.ci_autobind import autobind_place_id

            await autobind_place_id(db, bu)
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("Place ID auto-bind failed for %s: %s", bu.id, exc)

    if gbp_changed:
        bu.google_business_rating = None
        bu.google_business_review_count = None
        if bu.digital_footprint_metrics:
            try:
                footprint = (
                    _json.loads(bu.digital_footprint_metrics)
                    if isinstance(bu.digital_footprint_metrics, str)
                    else dict(bu.digital_footprint_metrics)
                )
                footprint.pop("google_business", None)
                bu.digital_footprint_metrics = _json.dumps(footprint) if footprint else None
            except Exception:
                bu.digital_footprint_metrics = None

    await db.commit()
    await db.refresh(bu)
    return bu


@router.put("/{bu_id}/profile", response_model=BusinessUnitResponse)
async def update_business_unit_profile(
    bu_id: str,
    body: BusinessUnitUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BusinessUnit:
    """Update onboarding profile metadata (primary_url, social_media_links, google_ads_customer_id, target_country, target_language)."""
    if current_user.role not in (UserRole.SUPER_ADMIN, UserRole.MANAGER):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient privileges to edit business unit profiles",
        )
    result = await db.execute(select(BusinessUnit).where(BusinessUnit.id == bu_id))
    bu = result.scalar_one_or_none()
    if not bu:
        raise HTTPException(status_code=404, detail="Business Unit not found")

    import json as _json

    updates = body.model_dump(exclude_unset=True)
    confirm_coordinates = bool(updates.pop("confirm_coordinates", False))
    from app.services.ci_integrity import conflict_detail, find_gbp_conflict

    if updates.get("google_business_place_id"):
        other = await find_gbp_conflict(
            db, updates["google_business_place_id"], exclude_bu_id=bu.id
        )
        if other is not None:
            raise HTTPException(status_code=409, detail=conflict_detail(other))

    gbp_changed = (
        "google_business_place_id" in updates and updates["google_business_place_id"] != bu.google_business_place_id
    ) or (
        "google_business_map_url" in updates and updates["google_business_map_url"] != bu.google_business_map_url
    )

    # Provenance is promoted only when the coordinates change or the user
    # explicitly confirms them (checkbox). Re-saving pre-filled provisional
    # values must not turn a city geocode into a trusted anchor.
    from app.services.ci_coordinates import (
        apply_coordinate_provenance,
        coordinates_trusted,
    )

    provenance_changed = apply_coordinate_provenance(
        bu, updates, confirm_coordinates
    )

    metadata_update = updates.pop("metadata", None)
    for field, value in updates.items():
        setattr(bu, field, value)

    if isinstance(metadata_update, dict):
        meta = dict(bu.extra_metadata or {})
        meta.update(metadata_update)
        bu.extra_metadata = meta

    if (
        provenance_changed
        and not (bu.google_business_place_id or "").strip()
        and coordinates_trusted(bu)
    ):
        try:
            from app.services.ci_autobind import autobind_place_id

            await autobind_place_id(db, bu)
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("Place ID auto-bind failed for %s: %s", bu.id, exc)

    if gbp_changed:
        bu.google_business_rating = None
        bu.google_business_review_count = None
        if bu.digital_footprint_metrics:
            try:
                footprint = (
                    _json.loads(bu.digital_footprint_metrics)
                    if isinstance(bu.digital_footprint_metrics, str)
                    else dict(bu.digital_footprint_metrics)
                )
                footprint.pop("google_business", None)
                bu.digital_footprint_metrics = _json.dumps(footprint) if footprint else None
            except Exception:
                bu.digital_footprint_metrics = None

    await db.commit()
    await db.refresh(bu)
    return bu


# ── GBP Verification Flow ────────────────────────────────────────────────────


class GBPPreviewRequest(BaseModel):
    place_id: Optional[str] = None
    maps_url: Optional[str] = None


class GBPConfirmRequest(BaseModel):
    place_id: str
    maps_url: Optional[str] = None
    name: Optional[str] = None
    rating: Optional[float] = None
    review_count: Optional[int] = None


@router.post("/{bu_id}/gbp/preview")
async def preview_google_business_profile(
    bu_id: str,
    payload: GBPPreviewRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Dry-run lookup for agent/admin verification. Fetches GBP details
    from a Place ID or Maps URL WITHOUT mutating the database.
    """
    from app.services.places import fetch_google_place_details

    clean_place_id = (payload.place_id or "").strip() or None
    clean_maps_url = (payload.maps_url or "").strip() or None

    if not clean_place_id and not clean_maps_url:
        raise HTTPException(
            status_code=400,
            detail="Provide either a Google Place ID or a Google Maps URL.",
        )

    place_data = await fetch_google_place_details(
        place_id=clean_place_id,
        maps_url=clean_maps_url,
    )
    if not place_data:
        raise HTTPException(
            status_code=404,
            detail="No Google Business Profile found for that Place ID or Maps URL.",
        )

    return {
        "place_id": place_data.get("place_id") or clean_place_id,
        "name": place_data.get("name"),
        "rating": place_data.get("rating"),
        "review_count": place_data.get("review_count"),
        "business_status": place_data.get("business_status"),
        "map_url": place_data.get("map_url") or clean_maps_url,
    }


@router.post("/{bu_id}/gbp/confirm")
async def confirm_google_business_profile(
    bu_id: str,
    payload: GBPConfirmRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Commits the agent/admin-verified GBP to the database and locks it so
    automated name-based discovery does not overwrite it on future audits.
    """
    import json as _json

    result = await db.execute(select(BusinessUnit).where(BusinessUnit.id == bu_id))
    bu = result.scalar_one_or_none()
    if not bu:
        raise HTTPException(status_code=404, detail="Business Unit not found.")

    clean_place_id = payload.place_id.strip()
    if not clean_place_id:
        raise HTTPException(status_code=400, detail="A valid Place ID is required to confirm.")

    # A GBP identifies exactly one business. Refuse to bind a profile that is
    # already attached to another BU (prevents shared coordinates/reviews).
    from app.services.ci_integrity import conflict_detail, find_gbp_conflict

    other = await find_gbp_conflict(db, clean_place_id, exclude_bu_id=bu.id)
    if other is not None:
        raise HTTPException(status_code=409, detail=conflict_detail(other))

    # Update core business unit fields
    bu.google_business_place_id = clean_place_id
    if payload.maps_url:
        bu.google_business_map_url = payload.maps_url.strip()
    if payload.rating is not None:
        bu.google_business_rating = payload.rating
    if payload.review_count is not None:
        bu.google_business_review_count = payload.review_count

    # Store verification lock in digital_footprint_metrics["gbp"]
    metrics = {}
    if bu.digital_footprint_metrics:
        try:
            metrics = (
                _json.loads(bu.digital_footprint_metrics)
                if isinstance(bu.digital_footprint_metrics, str)
                else dict(bu.digital_footprint_metrics)
            )
        except Exception:
            metrics = {}
    metrics["gbp"] = {
        "place_id": clean_place_id,
        "name": payload.name,
        "rating": payload.rating,
        "review_count": payload.review_count,
        "map_url": bu.google_business_map_url,
        "verified": True,
        "verified_by": str(current_user.id),
        "verified_at": datetime.now(timezone.utc).isoformat(),
    }
    bu.digital_footprint_metrics = metrics

    await db.commit()
    await db.refresh(bu)

    return {
        "status": "verified",
        "place_id": bu.google_business_place_id,
        "name": payload.name,
        "rating": bu.google_business_rating,
        "review_count": bu.google_business_review_count,
        "map_url": bu.google_business_map_url,
        "verified": True,
    }


# ── Social Media Verification Flow ───────────────────────────────────────────


class SocialPreviewRequest(BaseModel):
    platform: str
    url: str


class SocialConfirmRequest(BaseModel):
    platform: str
    url: str
    handle: Optional[str] = None
    followers: Optional[int] = None
    posts_count: Optional[int] = None


@router.post("/{bu_id}/social/preview")
async def preview_social_profile(
    bu_id: str,
    payload: SocialPreviewRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Dry-run lookup for a social profile. Fetches public metadata
    (name, bio, follower count) WITHOUT mutating the database.
    """
    from app.services.social_scraper import audit_social_profile

    platform = payload.platform.strip().lower()
    url = payload.url.strip()

    if not platform or not url:
        raise HTTPException(status_code=400, detail="Platform and URL are required.")

    result = await audit_social_profile(platform, url)
    return {
        "platform": platform,
        "url": url,
        "active": result.get("active", False),
        "followers": result.get("followers"),
        "description_snippet": result.get("description_snippet"),
        "source": result.get("source"),
        "status_code": result.get("status_code"),
        "error": result.get("error"),
    }


@router.post("/{bu_id}/social/confirm")
async def confirm_social_profile(
    bu_id: str,
    payload: SocialConfirmRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Commits the verified social profile to the database and locks it."""
    import json as _json
    from datetime import datetime, timezone

    result = await db.execute(select(BusinessUnit).where(BusinessUnit.id == bu_id))
    bu = result.scalar_one_or_none()
    if not bu:
        raise HTTPException(status_code=404, detail="Business Unit not found.")

    platform = payload.platform.strip().lower()
    url = payload.url.strip()

    if not platform or not url:
        raise HTTPException(status_code=400, detail="Platform and URL are required.")

    # Parse existing social_profiles
    profiles = {}
    if bu.social_profiles:
        try:
            profiles = (
                _json.loads(bu.social_profiles)
                if isinstance(bu.social_profiles, str)
                else dict(bu.social_profiles)
            )
        except Exception:
            profiles = {}

    profiles[platform] = {
        "url": url,
        "handle": payload.handle,
        "verified": True,
        "followers": payload.followers,
        "posts_count": payload.posts_count,
        "last_audited": datetime.now(timezone.utc).isoformat(),
        "verified_by": str(current_user.id),
    }
    bu.social_profiles = profiles

    # Also update social_media_links for backward compat
    social_links = {}
    if bu.social_media_links:
        try:
            social_links = (
                _json.loads(bu.social_media_links)
                if isinstance(bu.social_media_links, str) and bu.social_media_links.strip().startswith("{")
                else {}
            )
        except Exception:
            social_links = {}
    social_links[platform] = url
    bu.social_media_links = _json.dumps(social_links)

    await db.commit()
    await db.refresh(bu)

    return {
        "status": "verified",
        "platform": platform,
        "url": url,
        "verified": True,
    }


@router.post("/{bu_id}/discover-socials")
async def trigger_gsc_social_discovery(
    bu_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """
    Discovers social media profiles for a Business Unit by analyzing the verified
    domain/property links, saving them directly to the BU profile.
    """
    from app.services.gsc_social import discover_business_socials_from_gsc

    try:
        socials = await discover_business_socials_from_gsc(bu_id, db)
        # Fetch updated BU
        result = await db.execute(select(BusinessUnit).where(BusinessUnit.id == bu_id))
        bu = result.scalar_one_or_none()
        return {
            "status": "success",
            "business_unit_id": bu_id,
            "social_media_links": socials,
            "google_business_rating": bu.google_business_rating if bu else None,
            "google_business_review_count": bu.google_business_review_count if bu else None,
            "google_business_map_url": bu.google_business_map_url if bu else None,
            "digital_footprint_metrics": bu.digital_footprint_metrics if bu else None,
            "raw_social_links_str": bu.social_media_links if bu else None,
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"Social profile discovery failed: {str(e)}"
        )


@router.post("/{bu_id}/sync-gbp")
async def sync_google_business_profile(
    bu_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """
    Synchronizes live Google Business Profile reviews, ratings, and map metadata
    using Google Places API with the stored google_business_place_id.
    """
    import json
    from app.services.places import fetch_google_place_details

    result = await db.execute(select(BusinessUnit).where(BusinessUnit.id == bu_id))
    bu = result.scalar_one_or_none()
    if not bu:
        raise HTTPException(status_code=404, detail="Business Unit not found.")
    import re as _re

    place_id = bu.google_business_place_id
    if not place_id and bu.google_business_map_url:
        m = _re.search(r"(ChIJ[A-Za-z0-9_-]+)", bu.google_business_map_url)
        if m:
            place_id = m.group(1)

    if not place_id and not bu.google_business_map_url:
        raise HTTPException(
            status_code=400,
            detail="Business Unit does not have a Google Business Place ID or Maps URL configured. Please add one in profile settings.",
        )

    place_data = await fetch_google_place_details(place_id=place_id, maps_url=bu.google_business_map_url)
    if not place_data:
        raise HTTPException(
            status_code=502,
            detail="Failed to retrieve data from Google Places API. Verify Place ID and GOOGLE_PLACES_API_KEY in environment.",
        )

    # Always update place_id from resolved data (no non-destructive guard)
    if place_data.get("place_id"):
        bu.google_business_place_id = place_data["place_id"]

    if place_data.get("rating") is not None:
        bu.google_business_rating = place_data["rating"]
    if place_data.get("review_count") is not None:
        bu.google_business_review_count = place_data["review_count"]
    if place_data.get("map_url"):
        bu.google_business_map_url = place_data["map_url"]

    # Update digital footprint
    footprint = {}
    if bu.digital_footprint_metrics:
        try:
            footprint = (
                json.loads(bu.digital_footprint_metrics)
                if isinstance(bu.digital_footprint_metrics, str)
                else dict(bu.digital_footprint_metrics)
            )
        except Exception:
            footprint = {}
    footprint["google_business"] = {
        "status": "verified",
        "place_id": bu.google_business_place_id,
        "rating": bu.google_business_rating,
        "reviews": bu.google_business_review_count,
        "business_status": place_data.get("business_status"),
        "map_url": bu.google_business_map_url,
    }
    bu.digital_footprint_metrics = json.dumps(footprint)

    # Update the latest audit's report_data so the audit report reflects synced GBP data
    try:
        from sqlalchemy import select as _select

        audit_result = await db.execute(
            _select(AuditLead)
            .where(AuditLead.business_unit_id == bu_id)
            .order_by(AuditLead.created_at.desc())
            .limit(1)
        )
        latest_audit = audit_result.scalar_one_or_none()
        if latest_audit and isinstance(latest_audit.report_data, dict):
            report = dict(latest_audit.report_data)
            if "metrics" in report and isinstance(report["metrics"], dict):
                report["metrics"]["google_rating"] = bu.google_business_rating
                report["metrics"]["google_reviews"] = bu.google_business_review_count
            if "gbp_profile" in report and isinstance(report["gbp_profile"], dict):
                report["gbp_profile"]["rating"] = bu.google_business_rating
                report["gbp_profile"]["review_count"] = bu.google_business_review_count
                report["gbp_profile"]["place_id"] = bu.google_business_place_id
            latest_audit.report_data = report
    except Exception:
        pass

    await db.commit()
    await db.refresh(bu)

    return {
        "status": "success",
        "data": place_data,
        "business_unit": {
            "id": bu.id,
            "google_business_place_id": bu.google_business_place_id,
            "google_business_rating": bu.google_business_rating,
            "google_business_review_count": bu.google_business_review_count,
            "google_business_map_url": bu.google_business_map_url,
            "digital_footprint_metrics": footprint,
        },
    }


# ── Competitive Scope Refresh ─────────────────────────────────────────────────


class CompetitorRefreshRequest(BaseModel):
    # New contract (meters / count) per fix plan
    radius: Optional[int] = Field(default=None, description="Radius in meters")
    top_n: Optional[int] = Field(default=None, description="Number of top competitors")
    # Extended / legacy fields
    radius_km: Optional[float] = Field(default=None, ge=1.0, le=100.0)
    rivals_count: Optional[int] = Field(default=None, ge=1, le=100)
    lat: Optional[float] = None
    lng: Optional[float] = None
    search_query: Optional[str] = None
    force_refresh: bool = False


@router.post("/{bu_id}/competitors/refresh")
async def refresh_competitive_intelligence(
    bu_id: str,
    payload: CompetitorRefreshRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """DEPRECATED — use ``POST /{bu_id}/ci/runs``.

    Thin wrapper over the new pipeline, kept for existing callers only.
    """
    deprecation_headers = {
        "Deprecation": "true",
        "Link": f'</business-units/{bu_id}/ci/runs>; rel="successor-version"',
    }
    response.headers.update(deprecation_headers)

    def _raise(exc: HTTPException) -> None:
        # FastAPI rebuilds the response for HTTPException, so headers set on
        # ``response`` are lost on the error path. Re-attach them.
        exc.headers = {**(exc.headers or {}), **deprecation_headers}
        raise exc

    try:
        result = await db.execute(select(BusinessUnit).where(BusinessUnit.id == bu_id))
        bu = result.scalar_one_or_none()
        if not bu:
            raise HTTPException(status_code=404, detail="Business Unit not found.")

        # Enforce readiness gate (coordinates + category)
        _require_ci_ready(bu)

        from app.services.competitors import run_clean_ci_pipeline

        # Effective scope — Google Places (New) hard-caps radius at 50km
        if payload.radius is not None:
            effective_radius_meters = min(int(payload.radius), 50000)
        elif payload.radius_km is not None:
            effective_radius_meters = int(round(min(float(payload.radius_km), 50.0) * 1000.0))
        else:
            effective_radius_meters = 10000

        if payload.top_n is not None:
            effective_rivals = min(max(int(payload.top_n), 1), 20)
        elif payload.rivals_count is not None:
            effective_rivals = min(max(int(payload.rivals_count), 1), 20)
        else:
            effective_rivals = 5

        logger = __import__("logging").getLogger("mugogo.competitors")
        logger.info("[CI Refresh] Unit: %s | Radius: %sm | Top N: %s", bu_id, effective_radius_meters, effective_rivals)

        try:
            snapshot = await run_clean_ci_pipeline(
                db=db,
                bu=bu,
                radius_meters=effective_radius_meters,
                top_n=effective_rivals,
                force_refresh=payload.force_refresh,
                search_query=payload.search_query,
            )
        except CIError as e:
            raise _ci_error_to_http(e)
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"CI pipeline failed: {type(e).__name__}: {str(e)[:500]}")
    except HTTPException as exc:
        _raise(exc)

    return {
        "status": "success",
        "data": snapshot,
    }


# ── Async CI runs ─────────────────────────────────────────────────────────────


class CIRunRequest(BaseModel):
    radius_m: int = Field(default=10000, ge=1000, le=50000)
    top_n: int = Field(default=5)
    search_query: Optional[str] = None


@router.post("/{bu_id}/ci/runs", status_code=status.HTTP_202_ACCEPTED)
async def create_ci_run(
    bu_id: str,
    payload: CIRunRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Queue a CI run. Returns 202 + run_id; poll ``GET /ci/runs/{run_id}``."""
    if payload.top_n not in (3, 5, 10, 15, 20):
        raise HTTPException(status_code=422, detail="top_n must be one of 3, 5, 10, 15, 20")

    result = await db.execute(select(BusinessUnit).where(BusinessUnit.id == bu_id))
    bu = result.scalar_one_or_none()
    if not bu:
        raise HTTPException(status_code=404, detail="Business Unit not found.")

    _require_ci_ready(bu)

    from app.services.ci_store import (
        build_run_params,
        create_run,
        execute_ci_run_job,
        reap_stuck_runs,
    )

    await reap_stuck_runs(db, bu.id)
    params = build_run_params(bu, payload.radius_m, payload.top_n, source="google")
    run = await create_run(db, bu, params)
    await db.commit()

    background_tasks.add_task(
        execute_ci_run_job,
        run.id,
        bu.id,
        payload.radius_m,
        payload.top_n,
        payload.search_query,
    )
    return {"run_id": run.id, "status": "running", "params": params}


@router.get("/{bu_id}/ci/runs/{run_id}")
async def get_ci_run(
    bu_id: str,
    run_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Poll a CI run. Succeeded runs return the full ``/ci/latest`` payload."""
    from app.models.ci import CIRun
    from app.services.ci_store import reap_stuck_runs, run_to_payload

    result = await db.execute(select(BusinessUnit).where(BusinessUnit.id == bu_id))
    bu = result.scalar_one_or_none()
    if not bu:
        raise HTTPException(status_code=404, detail="Business Unit not found.")

    await reap_stuck_runs(db, bu.id)
    run = await db.get(CIRun, run_id)
    if not run or run.business_unit_id != bu.id:
        raise HTTPException(status_code=404, detail="CI run not found.")

    if run.status == "succeeded":
        params = run.params or {}
        payload = run_to_payload(
            run,
            int(params.get("radius_m") or 10000),
            int(params.get("top_n") or 5),
            bu=bu,
        )
        payload["status"] = "succeeded"
        return payload

    return {
        "run_id": run.id,
        "status": run.status,
        "stages": run.stages or {},
        "error_code": run.error_code,
        "places_calls": run.places_calls,
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "params": run.params or {},
    }


@router.get("/{bu_id}/ci/readiness")
async def ci_readiness(
    bu_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    result = await db.execute(select(BusinessUnit).where(BusinessUnit.id == bu_id))
    bu = result.scalar_one_or_none()
    if not bu:
        raise HTTPException(status_code=404, detail="Business Unit not found.")
    blockers, warnings = check_readiness(bu)
    return {"ready": len(blockers) == 0, "missing": blockers, "warnings": warnings}


@router.get("/{bu_id}/ci/latest")
async def ci_latest(
    bu_id: str,
    radius_m: int = 10000,
    top_n: int = 5,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    # Validate
    if radius_m < 1000 or radius_m > 50000:
        raise HTTPException(status_code=422, detail="radius_m must be between 1000 and 50000")
    if top_n not in (3, 5, 10, 15, 20):
        raise HTTPException(status_code=422, detail="top_n must be one of 3, 5, 10, 15, 20")

    result = await db.execute(select(BusinessUnit).where(BusinessUnit.id == bu_id))
    bu = result.scalar_one_or_none()
    if not bu:
        raise HTTPException(status_code=404, detail="Business Unit not found.")

    # Enforce readiness gate (coordinates + category)
    _require_ci_ready(bu)

    from app.services.ci_store import (
        build_run_params,
        find_cached_run,
        reap_stuck_runs,
        run_to_payload,
    )

    await reap_stuck_runs(db, bu.id)
    params = build_run_params(bu, radius_m, top_n, source="cached")
    run = await find_cached_run(db, bu, params)
    if run is None:
        # No matching cached run. This is a typed, non-error state: the
        # frontend shows "no data yet" and offers "Refresh from Google".
        return {
            "status": "no_data",
            "error_code": CIErrorCode.ZERO_RESULTS.value,
            "params": {"radius_m": radius_m, "top_n": top_n},
            "fetched_radius_m": None,
            "fetched_top_n": None,
            "fetched_at": None,
            "source": None,
            "stale": False,
            "stale_reason": None,
            "needs_refresh": True,
            "stages": {},
            "analysis_source": None,
            "data": [],
            "full": {},
            "message": "No cached CI run matches this scope. Refresh from Google to create one.",
        }

    return run_to_payload(run, radius_m, top_n, bu=bu)


@router.post("/{bu_id}/competitors/rescope-market")
async def rescope_and_analyze_market(
    bu_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Re-run OpenRouter AI synthesis over the cached negative review pool."""
    result = await db.execute(select(BusinessUnit).where(BusinessUnit.id == bu_id))
    bu = result.scalar_one_or_none()
    if not bu:
        raise HTTPException(status_code=404, detail="Business Unit not found.")

    existing_footprint = bu.digital_footprint_metrics
    if isinstance(existing_footprint, str):
        try:
            existing_footprint = __import__("json").loads(existing_footprint)
        except Exception:
            existing_footprint = None
    if not isinstance(existing_footprint, dict):
        existing_footprint = {}
    ci_payload = existing_footprint.get("competitive_intelligence")
    if not isinstance(ci_payload, dict):
        ci_payload = {}

    negative_reviews = ci_payload.get("negative_reviews_pool", []) or []

    from app.services.opencode_client import synthesize_ci_insights

    ci_payload = ci_payload if isinstance(ci_payload, dict) else {}
    ai_insights = await synthesize_ci_insights(
        business_context={"name": getattr(bu, "name", None), "industry": getattr(bu, "industry", None), "city": getattr(bu, "city", None), "google_category": getattr(bu, "google_category", None)},
        competitors=ci_payload.get("competitors", []),
        negative_reviews=negative_reviews,
    )

    if ai_insights:
        if ai_insights.get("market_vulnerabilities"):
            ci_payload["market_vulnerabilities"] = ai_insights["market_vulnerabilities"]
        if ai_insights.get("competitor_advantages"):
            ci_payload["competitor_advantages"] = ai_insights["competitor_advantages"]
        if ai_insights.get("suggested_blog_topics"):
            ci_payload["suggested_blog_topics"] = ai_insights["suggested_blog_topics"]

    existing_footprint["competitive_intelligence"] = ci_payload
    bu.digital_footprint_metrics = existing_footprint

    await db.commit()
    await db.refresh(bu)

    return {
        "status": "success",
        "message": "Market re-scoped successfully using OpenRouter AI synthesis.",
        "data": ci_payload,
    }


@router.delete("/{bu_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_business_unit(
    bu_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Response:
    if current_user.role != UserRole.SUPER_ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Super Admins can delete business units",
        )
    result = await db.execute(select(BusinessUnit).where(BusinessUnit.id == bu_id))
    bu = result.scalar_one_or_none()
    if not bu:
        raise HTTPException(status_code=404, detail="Business Unit not found")
    await db.delete(bu)
    return Response(status_code=204)
