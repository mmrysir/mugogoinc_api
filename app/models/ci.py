from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import DateTime, Float, ForeignKey, Integer, JSON, Numeric, String, func
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class CIRun(Base):
    __tablename__ = "ci_runs"

    id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    business_unit_id: Mapped[str] = mapped_column(String(36), ForeignKey("business_units.id", ondelete="CASCADE"), nullable=False, index=True)
    params: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="running")
    stages: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    error_code: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    places_calls: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[Optional] = mapped_column(DateTime(timezone=True), nullable=True)


class CICompetitor(Base):
    __tablename__ = "ci_competitors"

    run_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("ci_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    place_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    address: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    lat: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    lng: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    distance_m: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    rating: Mapped[Optional[float]] = mapped_column(Numeric(3, 2), nullable=True)
    reviews_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    website: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)