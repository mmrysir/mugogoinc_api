from __future__ import annotations

import enum
import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import DateTime, Enum, Float, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class RouteType(str, enum.Enum):
    EXPRESS = "EXPRESS"      # Instant WhatsApp push
    ENTERPRISE = "ENTERPRISE"  # Signed webhook forward to external CRM


class BusinessUnit(Base):
    __tablename__ = "business_units"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    organization_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    route_type: Mapped[RouteType] = mapped_column(
        Enum(RouteType, name="route_type"),
        default=RouteType.EXPRESS,
        nullable=False,
    )
    webhook_url: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    owner_whatsapp_number: Mapped[str] = mapped_column(String(20), nullable=False)
    owner_email: Mapped[str] = mapped_column(String(255), nullable=False)
    primary_url: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    # ── Audit profile (additive, nullable) ──────────────────────────────────
    website_url: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    city: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    industry: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    phone: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    social_media_links: Mapped[Optional[str]] = mapped_column(String(2048), nullable=True)
    # ── Verified social profiles (JSONB) ────────────────────────────────────
    # Stores per-platform status: { "instagram": { "url": ..., "handle": ...,
    #   "verified": true, "followers": ..., "posts_count": ..., "last_audited": ... } }
    social_profiles: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True, default=dict)
    # ── Multi-channel audit configuration (additive, nullable) ───────────────
    search_radius_meters: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=5000)
    geographic_scope_type: Mapped[Optional[str]] = mapped_column(String(20), nullable=True, default="radius")
    # ── Competitive scoping (additive, nullable) ─────────────────────────────
    competitor_limit: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=5)
    # ── Google Places category & custom metadata (additive, nullable) ────────
    google_category: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    # "metadata" is a reserved attribute name in SQLAlchemy Declarative, so store
    # under extra_metadata while keeping the DB column named "metadata".
    extra_metadata: Mapped[Optional[dict]] = mapped_column("metadata", JSON, nullable=True, default=dict)
    primary_type: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    ci_keyword: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    country_code: Mapped[Optional[str]] = mapped_column(String(2), nullable=True)
    latitude: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    longitude: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    google_ads_customer_id: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    google_search_console_site: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    google_business_place_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    google_business_map_url: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    google_business_rating: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    google_business_review_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    digital_footprint_metrics: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True, default=dict)
    # ── Digital Presence Pipeline (JSONB, lifecycle tracker) ──────────────────
    digital_presence_pipeline: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)

    # ── Google Search Console OAuth & Telemetry ───────────────────────────────
    gsc_site_url: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    gsc_access_token: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    gsc_refresh_token: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    gsc_metrics: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True, default=dict)

    target_country: Mapped[Optional[str]] = mapped_column(String(10), default="2404", nullable=True)
    target_language: Mapped[Optional[str]] = mapped_column(String(10), default="1000", nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    # Relationships
    organization: Mapped["Organization"] = relationship(  # noqa: F821
        "Organization", back_populates="business_units"
    )
    leads: Mapped[list["Lead"]] = relationship(  # noqa: F821
        "Lead", back_populates="business_unit", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<BusinessUnit id={self.id!r} name={self.name!r} route={self.route_type}>"
