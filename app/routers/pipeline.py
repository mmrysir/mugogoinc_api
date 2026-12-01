"""Digital Presence Pipeline — lifecycle tracker for Business Units."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.audit import AuditLead
from app.models.business_unit import BusinessUnit
from app.routers.auth import get_current_user
from app.routers.business_unit_audits import _load_org_and_bu
from app.routers.organizations import _can_access
from app.models.organization import Organization
from app.models.user import User, UserRole
from app.services.whatsapp import send_whatsapp_message
from app.services.email import send_lead_notification_email

router = APIRouter(
    prefix="/organizations/{org_id}/business-units/{unit_id}",
    tags=["Digital Pipeline"],
    dependencies=[Depends(get_current_user)],
)

DEFAULT_MILESTONES = {
    "domain_procurement": {"status": "missing", "detail": "Awaiting domain registration", "updated_at": None},
    "dns_propagation": {"status": "missing", "detail": "Awaiting DNS verification", "updated_at": None},
    "business_email_auth": {"status": "missing", "detail": "SPF / DKIM / DMARC unverified", "updated_at": None},
    "gsc_oauth": {"status": "missing", "detail": "Google Search Console not connected", "updated_at": None},
    "meta_capi_token": {"status": "missing", "detail": "Server-side CAPI token pending", "updated_at": None},
    "content_reels_cadence": {"status": "needs_review", "detail": "Baseline posting schedule pending", "updated_at": None},
}

DEFAULT_ALERTS = {
    "whatsapp_enabled": True,
    "email_enabled": True,
    "cadence": "weekly_monday_0800",
    "last_dispatched_at": None,
}

# Map audit check titles to pipeline checkpoint IDs
CHECK_MAP = {
    "ssl_https": "HTTPS Encryption",
    "hosting_ttfb": "Server Response Speed",
    "sitemap_robots": "Robots.txt & XML Sitemap",
    "json_ld_schema": "JSON-LD Schema & Core Entity",
    "header_hierarchy": "Semantic Heading Hierarchy",
    "meta_opengraph": "OpenGraph & Twitter Card Metadata",
    "ga4_gtm": "Website Analytics (GA4 / GTM)",
    "meta_pixel": "Warm Audience Retargeting (Meta / Google Ads)",
    "tiktok_linkedin_pixels": "Multi-Channel Social Ad Readiness",
    "review_velocity": "Recent Review Velocity (90 Days)",
    "map_pack_watchdog": "Google Maps Category Visibility",
}


def _status_from_check(status: str) -> str:
    if status == "strong":
        return "verified"
    if status == "needs_work":
        return "needs_review"
    return "missing"


def _extract_domain(bu: BusinessUnit) -> Optional[str]:
    """Extract a clean domain from the BU's website URL."""
    url = bu.website_url or bu.primary_url
    if not url:
        return None
    # Strip protocol and path
    domain = url.strip()
    if "://" in domain:
        domain = domain.split("://", 1)[1]
    domain = domain.split("/", 1)[0]
    if domain.startswith("www."):
        domain = domain[4:]
    return domain or None


def _live_dns_check(domain: str) -> dict:
    """Perform a live DNS resolution check with 2s timeout."""
    import socket

    result = {"status": "missing", "detail": "DNS resolution failed"}
    try:
        socket.setdefaulttimeout(2.0)
        ip = socket.gethostbyname(domain)
        result = {"status": "verified", "detail": f"Resolved live IP: {ip}"}
    except Exception as e:
        result = {"status": "missing", "detail": f"DNS resolution failed: {str(e)[:80]}"}
    finally:
        socket.setdefaulttimeout(None)
    return result


def _live_email_auth_check(domain: str) -> dict:
    """Check MX and TXT records for SPF and DMARC."""
    try:
        import dns.resolver

        resolver = dns.resolver.Resolver()
        resolver.timeout = 2.0
        resolver.lifetime = 2.0

        has_spf = False
        has_dmarc = False

        # Check TXT records on domain for SPF
        try:
            answers = resolver.resolve(domain, "TXT")
            for rdata in answers:
                txt = rdata.to_text().strip('"')
                if "v=spf1" in txt.lower():
                    has_spf = True
        except Exception:
            pass

        # Check TXT records on _dmarc.domain for DMARC
        try:
            answers = resolver.resolve(f"_dmarc.{domain}", "TXT")
            for rdata in answers:
                txt = rdata.to_text().strip('"')
                if "v=dmarc1" in txt.lower():
                    has_dmarc = True
        except Exception:
            pass

        if has_spf and has_dmarc:
            return {"status": "verified", "detail": "SPF & DMARC records verified live"}
        elif has_spf:
            return {"status": "needs_review", "detail": "SPF active • DMARC record missing"}
        else:
            return {"status": "missing", "detail": "No SPF or DMARC records found"}
    except Exception as e:
        return {"status": "missing", "detail": f"Email auth check failed: {str(e)[:80]}"}


def _auto_verify_milestones(bu: BusinessUnit, pipeline: dict) -> dict:
    """Auto-verify dns_propagation and business_email_auth using live checks."""
    domain = _extract_domain(bu)
    if not domain:
        return pipeline

    milestones = pipeline.get("milestones", {})

    # DNS propagation
    if "dns_propagation" in milestones:
        dns_result = _live_dns_check(domain)
        milestones["dns_propagation"] = {
            "status": dns_result["status"],
            "detail": dns_result["detail"],
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "source": "Auto-DNS",
        }

    # Email auth
    if "business_email_auth" in milestones:
        email_result = _live_email_auth_check(domain)
        milestones["business_email_auth"] = {
            "status": email_result["status"],
            "detail": email_result["detail"],
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "source": "Auto-DNS",
        }

    pipeline["milestones"] = milestones
    return pipeline


def _load_pipeline(bu: BusinessUnit) -> dict:
    raw = bu.digital_presence_pipeline
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            raw = None
    if not isinstance(raw, dict):
        raw = {}
    if "version" not in raw:
        raw = {"version": "1.0", "alerts_config": dict(DEFAULT_ALERTS), "milestones": dict(DEFAULT_MILESTONES)}
    if "alerts_config" not in raw:
        raw["alerts_config"] = dict(DEFAULT_ALERTS)
    if "milestones" not in raw:
        raw["milestones"] = dict(DEFAULT_MILESTONES)
    return raw


def _build_pipeline(bu: BusinessUnit, audit: Optional[AuditLead]) -> dict:
    pipeline = _load_pipeline(bu)
    milestones = pipeline["milestones"]

    # Social handles checkpoint
    social_profiles = bu.social_profiles
    if isinstance(social_profiles, str):
        try:
            social_profiles = json.loads(social_profiles)
        except Exception:
            social_profiles = {}
    if not isinstance(social_profiles, dict):
        social_profiles = {}
    verified_count = sum(1 for v in social_profiles.values() if isinstance(v, dict) and v.get("verified"))
    total_social = max(len(social_profiles), 5)  # default 5 platforms
    if verified_count >= total_social and total_social > 0:
        social_status = "verified"
    elif verified_count > 0:
        social_status = "needs_review"
    else:
        social_status = "missing"

    # Check if website exists
    has_website = bool(bu.website_url or bu.primary_url)

    # Build checkpoint status from audit
    audit_checks = {}
    audit_synced_at = None
    if audit and isinstance(audit.report_data, dict):
        report = audit.report_data
        audit_synced_at = audit.created_at.isoformat() if audit.created_at else None
        pillars = report.get("pillars") or (report.get("agent_diagnostic") or {}).get("pillars") or []
        for pillar in pillars:
            for check in (pillar.get("checks") or []):
                title = check.get("title", "")
                audit_checks[title] = check.get("status", "needs_work")

    def _check_status(checkpoint_id: str) -> str:
        title = CHECK_MAP.get(checkpoint_id)
        if title and title in audit_checks:
            return _status_from_check(audit_checks[title])
        # No audit data — infer from BU state
        if checkpoint_id == "ssl_https":
            return "verified" if has_website else "missing"
        if checkpoint_id == "hosting_ttfb":
            return "needs_review" if has_website else "missing"
        return "missing"

    # Stage 1: Infrastructure
    stage1_items = [
        {"id": "ssl_https", "title": "Domain & SSL Verification", "status": _check_status("ssl_https"), "source": "Crawler Sync", "detail": "HTTPS enforced" if _check_status("ssl_https") == "verified" else "Awaiting SSL verification", "technical_data": "Site loads securely over HTTPS"},
        {"id": "hosting_ttfb", "title": "Hosting & TTFB Performance", "status": _check_status("hosting_ttfb"), "source": "Crawler Sync", "detail": "Server response speed evaluated", "technical_data": "Server response time measured"},
        {"id": "domain_procurement", "title": "Domain Procurement", "status": milestones.get("domain_procurement", {}).get("status", "missing"), "source": "Manual", "detail": milestones.get("domain_procurement", {}).get("detail", "Awaiting domain registration"), "technical_data": "Domain registration and DNS setup"},
        {"id": "dns_propagation", "title": "DNS Propagation", "status": milestones.get("dns_propagation", {}).get("status", "missing"), "source": "Manual", "detail": milestones.get("dns_propagation", {}).get("detail", "Awaiting DNS verification"), "technical_data": "DNS records verified"},
    ]

    # Stage 2: SEO & AEO
    stage2_items = [
        {"id": "sitemap_robots", "title": "Sitemap & Robots.txt", "status": _check_status("sitemap_robots"), "source": "Crawler Sync", "detail": "Robots.txt and XML sitemap evaluated", "technical_data": "Search engine crawl directives"},
        {"id": "json_ld_schema", "title": "JSON-LD Schema", "status": _check_status("json_ld_schema"), "source": "Crawler Sync", "detail": "Structured data validated", "technical_data": "Schema.org markup for AEO"},
        {"id": "header_hierarchy", "title": "Header Hierarchy", "status": _check_status("header_hierarchy"), "source": "Crawler Sync", "detail": "Semantic heading structure evaluated", "technical_data": "H1-H6 heading outline"},
        {"id": "meta_opengraph", "title": "Meta & OpenGraph Tags", "status": _check_status("meta_opengraph"), "source": "Crawler Sync", "detail": "Meta description and OG tags evaluated", "technical_data": "Social sharing metadata"},
        {"id": "business_email_auth", "title": "Business Email Auth (SPF/DKIM/DMARC)", "status": milestones.get("business_email_auth", {}).get("status", "missing"), "source": "Manual", "detail": milestones.get("business_email_auth", {}).get("detail", "SPF / DKIM / DMARC unverified"), "technical_data": "Email authentication records"},
        {"id": "gsc_oauth", "title": "Google Search Console", "status": "connected" if bool(getattr(bu, "gsc_refresh_token", None)) else milestones.get("gsc_oauth", {}).get("status", "missing"), "source": "API", "detail": "GSC connected" if bool(getattr(bu, "gsc_refresh_token", None)) else milestones.get("gsc_oauth", {}).get("detail", "Google Search Console not connected"), "technical_data": "Search Console OAuth integration"},
    ]

    # Stage 3: Socials & Pixels
    stage3_items = [
        {"id": "social_handles", "title": "Social Media Handles", "status": social_status, "source": "Crawler Sync" if social_profiles else "Manual", "detail": f"{verified_count}/{total_social} verified", "technical_data": "Social profile verification status"},
        {"id": "ga4_gtm", "title": "GA4 / Google Tag Manager", "status": _check_status("ga4_gtm"), "source": "Crawler Sync", "detail": "Analytics tags evaluated", "technical_data": "Website analytics tracking"},
        {"id": "meta_pixel", "title": "Meta Pixel", "status": _check_status("meta_pixel"), "source": "Crawler Sync", "detail": "Meta Pixel evaluated", "technical_data": "Meta/Facebook tracking pixel"},
        {"id": "tiktok_linkedin_pixels", "title": "TikTok / LinkedIn Pixels", "status": _check_status("tiktok_linkedin_pixels"), "source": "Crawler Sync", "detail": "Multi-channel ad pixels evaluated", "technical_data": "TikTok and LinkedIn tracking pixels"},
        {"id": "meta_capi_token", "title": "Meta CAPI Token", "status": milestones.get("meta_capi_token", {}).get("status", "missing"), "source": "Manual", "detail": milestones.get("meta_capi_token", {}).get("detail", "Server-side CAPI token pending"), "technical_data": "Conversions API server-side token"},
    ]

    # Stage 4: Growth & Alerts
    stage4_items = [
        {"id": "review_velocity", "title": "Review Velocity (90 Days)", "status": _check_status("review_velocity"), "source": "Crawler Sync", "detail": "Recent review velocity evaluated", "technical_data": "90-day review acquisition rate"},
        {"id": "map_pack_watchdog", "title": "Map Pack Watchdog", "status": _check_status("map_pack_watchdog"), "source": "Crawler Sync", "detail": "Google Maps category visibility evaluated", "technical_data": "Local Map Pack ranking"},
        {"id": "content_reels_cadence", "title": "Content & Reels Cadence", "status": milestones.get("content_reels_cadence", {}).get("status", "needs_review"), "source": "Manual", "detail": milestones.get("content_reels_cadence", {}).get("detail", "Baseline posting schedule pending"), "technical_data": "Social content posting schedule"},
    ]

    all_items = stage1_items + stage2_items + stage3_items + stage4_items
    passed = sum(1 for i in all_items if i["status"] in ("verified", "connected"))
    total = len(all_items)
    action_required = sum(1 for i in all_items if i["status"] in ("missing", "needs_review"))

    stages = [
        {"id": "stage-1", "number": 1, "title": "Infrastructure & Domain Setup", "items": stage1_items},
        {"id": "stage-2", "number": 2, "title": "Technical SEO & AEO Plumbing", "items": stage2_items},
        {"id": "stage-3", "number": 3, "title": "Socials & Paid Media Pixels", "items": stage3_items},
        {"id": "stage-4", "number": 4, "title": "Growth, Velocity & Alerts", "items": stage4_items},
    ]

    readiness_score = int((passed / total) * 100) if total > 0 else 0

    return {
        "business_unit_id": bu.id,
        "readiness_score": readiness_score,
        "passed_count": passed,
        "total_count": total,
        "action_required_count": action_required,
        "last_audit_synced_at": audit_synced_at,
        "stages": stages,
        "alerts_config": pipeline["alerts_config"],
    }


class MilestoneUpdate(BaseModel):
    status: str
    detail: Optional[str] = None


@router.get("/pipeline")
async def get_pipeline(
    org_id: str,
    unit_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    org, bu = await _load_org_and_bu(org_id, unit_id, db, current_user)

    # Auto-verify DNS & email milestones via live checks
    pipeline = _load_pipeline(bu)
    pipeline = _auto_verify_milestones(bu, pipeline)
    bu.digital_presence_pipeline = dict(pipeline)

    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(bu, "digital_presence_pipeline")

    # Load latest audit
    audit_result = await db.execute(
        select(AuditLead)
        .where(AuditLead.business_unit_id == unit_id)
        .order_by(AuditLead.created_at.desc())
        .limit(1)
    )
    latest_audit = audit_result.scalar_one_or_none()

    result = _build_pipeline(bu, latest_audit)
    # Persist auto-verified milestones
    await db.commit()
    return result


@router.patch("/pipeline/milestones/{milestone_key}")
async def update_milestone(
    org_id: str,
    unit_id: str,
    milestone_key: str,
    payload: MilestoneUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    org, bu = await _load_org_and_bu(org_id, unit_id, db, current_user)

    pipeline = _load_pipeline(bu)
    if milestone_key not in pipeline["milestones"]:
        raise HTTPException(status_code=404, detail=f"Unknown milestone: {milestone_key}")

    # Auto-verify DNS & email milestones via live checks
    if milestone_key == "dns_propagation":
        domain = _extract_domain(bu)
        if domain:
            dns_result = _live_dns_check(domain)
            pipeline["milestones"][milestone_key] = {
                "status": dns_result["status"],
                "detail": dns_result["detail"],
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "source": "Auto-DNS",
            }
        else:
            pipeline["milestones"][milestone_key] = {
                "status": payload.status,
                "detail": payload.detail or "No domain configured",
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
    elif milestone_key == "business_email_auth":
        domain = _extract_domain(bu)
        if domain:
            email_result = _live_email_auth_check(domain)
            pipeline["milestones"][milestone_key] = {
                "status": email_result["status"],
                "detail": email_result["detail"],
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "source": "Auto-DNS",
            }
        else:
            pipeline["milestones"][milestone_key] = {
                "status": payload.status,
                "detail": payload.detail or "No domain configured",
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
    else:
        pipeline["milestones"][milestone_key] = {
            "status": payload.status,
            "detail": payload.detail or pipeline["milestones"][milestone_key].get("detail", ""),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }

    # Auto-verify both DNS and email on any milestone update (full refresh)
    pipeline = _auto_verify_milestones(bu, pipeline)
    bu.digital_presence_pipeline = dict(pipeline)  # force new object

    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(bu, "digital_presence_pipeline")

    await db.commit()
    await db.refresh(bu)

    # Rebuild full pipeline response
    audit_result = await db.execute(
        select(AuditLead)
        .where(AuditLead.business_unit_id == unit_id)
        .order_by(AuditLead.created_at.desc())
        .limit(1)
    )
    latest_audit = audit_result.scalar_one_or_none()
    result = _build_pipeline(bu, latest_audit)
    return result


class DispatchAlertRequest(BaseModel):
    channels: List[str] = ["whatsapp", "email"]
    recipient_phone: Optional[str] = None
    recipient_email: Optional[str] = None


@router.post("/pipeline/dispatch-alert")
async def dispatch_alert(
    org_id: str,
    unit_id: str,
    payload: DispatchAlertRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    org, bu = await _load_org_and_bu(org_id, unit_id, db, current_user)

    pipeline = _load_pipeline(bu)
    # Collect unresolved checkpoints
    unresolved = []
    for stage in _build_pipeline(bu, None).get("stages", []):
        for item in stage.get("items", []):
            if item["status"] in ("missing", "needs_review"):
                unresolved.append(f"- {item['title']}: {item['detail']}")

    # Also include manual milestones
    for key, m in pipeline["milestones"].items():
        if m.get("status") in ("missing", "needs_review"):
            unresolved.append(f"- {key}: {m.get('detail', '')}")

    if not unresolved:
        return {"status": "no_action_required", "message": "All checkpoints are verified/connected."}

    message = f"📋 Digital Pipeline Alert — {bu.name}\n\nOpen items requiring attention:\n" + "\n".join(unresolved[:20])
    message += f"\n\n— Mugogo Inc. Engine"

    dispatched = []
    if "whatsapp" in payload.channels and payload.recipient_phone:
        ok = await send_whatsapp_message(payload.recipient_phone, message)
        if ok:
            dispatched.append("whatsapp")
    if "email" in payload.channels and payload.recipient_email:
        ok = await send_lead_notification_email(
            payload.recipient_email, bu.name, "Pipeline Alert", payload.recipient_phone or "", "pipeline"
        )
        if ok:
            dispatched.append("email")

    # Update last dispatched
    pipeline["alerts_config"]["last_dispatched_at"] = datetime.now(timezone.utc).isoformat()
    bu.digital_presence_pipeline = dict(pipeline)

    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(bu, "digital_presence_pipeline")

    await db.commit()

    return {
        "status": "dispatched",
        "channels": dispatched,
        "unresolved_count": len(unresolved),
        "message_preview": message[:500],
    }