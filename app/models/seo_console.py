from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class SeoPlaybookPillar(Base):
    __tablename__ = "seo_playbook_pillars"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    slug: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    why_it_matters: Mapped[str] = mapped_column(Text, nullable=False)
    sop_markdown: Mapped[str] = mapped_column(Text, nullable=False)
    priority_tier: Mapped[str] = mapped_column(
        String(8),
        nullable=False,
        default="P1",
        server_default=text("'P1'"),
    )
    track: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="BOTH",
        server_default=text("'BOTH'"),
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        server_default=func.now(),
    )

    items: Mapped[list["SeoPlaybookItem"]] = relationship(
        "SeoPlaybookItem",
        back_populates="pillar",
        cascade="all, delete-orphan",
        order_by="SeoPlaybookItem.sort_order",
    )

    def __repr__(self) -> str:
        return f"<SeoPlaybookPillar id={self.id!r} slug={self.slug!r}>"


class SeoPlaybookItem(Base):
    __tablename__ = "seo_playbook_items"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    pillar_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("seo_playbook_pillars.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    label: Mapped[str] = mapped_column(String(160), nullable=False)
    agent_instruction: Mapped[str] = mapped_column(Text, nullable=False)
    client_recommendation_template: Mapped[str] = mapped_column(Text, nullable=False)
    weight: Mapped[int] = mapped_column(Integer, nullable=False)
    sort_order: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    avoid_rules: Mapped[list] = mapped_column(
        JSON,
        nullable=False,
        default=list,
        server_default=text("'[]'"),
    )
    is_scored: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )

    pillar: Mapped["SeoPlaybookPillar"] = relationship(
        "SeoPlaybookPillar",
        back_populates="items",
    )

    def __repr__(self) -> str:
        return f"<SeoPlaybookItem id={self.id!r} label={self.label!r} weight={self.weight}>"


class BuSeoChecklistRun(Base):
    __tablename__ = "bu_seo_checklist_runs"
    __table_args__ = (
        UniqueConstraint(
            "business_unit_id",
            "pillar_id",
            "cycle_label",
            name="uq_bu_seo_checklist_runs_cycle",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    business_unit_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("business_units.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    pillar_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("seo_playbook_pillars.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    cycle_label: Mapped[str] = mapped_column(String(32), nullable=False)
    score: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    checked_item_ids: Mapped[list] = mapped_column(
        JSON,
        nullable=False,
        default=list,
        server_default=text("'[]'"),
    )
    notes: Mapped[dict] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
    )
    completed_by: Mapped[Optional[str]] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        server_default=func.now(),
    )

    def __repr__(self) -> str:
        return (
            f"<BuSeoChecklistRun id={self.id!r} bu={self.business_unit_id!r} "
            f"pillar={self.pillar_id!r} cycle={self.cycle_label!r} score={self.score}>"
        )
