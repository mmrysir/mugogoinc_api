from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

PriorityTier = Literal["P0", "P1", "P2", "P3"]
TrackTag = Literal["SEO", "AEO", "BOTH"]


# ── Playbook schemas ──────────────────────────────────────────────────────────


class SeoPlaybookItemIn(BaseModel):
    id: Optional[str] = Field(None, max_length=36)
    label: str = Field(..., min_length=1, max_length=160)
    agent_instruction: str = Field(..., min_length=1)
    client_recommendation_template: str = Field(..., min_length=1)
    weight: int = Field(..., ge=0, strict=True)
    sort_order: int = 0
    avoid_rules: List[str] = Field(default_factory=list)
    is_scored: bool = True


class SeoPlaybookPillarIn(BaseModel):
    id: Optional[str] = Field(None, max_length=36)
    slug: str = Field(..., min_length=1, max_length=64)
    title: str = Field(..., min_length=1, max_length=120)
    summary: str = Field(..., min_length=1)
    why_it_matters: str = Field(..., min_length=1)
    sop_markdown: str = Field(..., min_length=1)
    priority_tier: PriorityTier = "P1"
    track: TrackTag = "BOTH"
    is_active: bool = True
    items: List[SeoPlaybookItemIn] = Field(..., min_length=1)

    @model_validator(mode="after")
    def _validate_weights(self) -> "SeoPlaybookPillarIn":
        scored_items = [item for item in self.items if item.is_scored]
        for item in scored_items:
            if item.weight <= 0:
                raise ValueError(
                    f"Scored item '{item.label}' must have a positive integer weight"
                )
        if scored_items:
            total = sum(item.weight for item in scored_items)
            if total != 100:
                raise ValueError(
                    f"Scored pillar item weights must sum to 100 (got {total})"
                )
        return self


class SeoPlaybookPillarPatchIn(BaseModel):
    slug: Optional[str] = Field(None, min_length=1, max_length=64)
    title: Optional[str] = Field(None, min_length=1, max_length=120)
    summary: Optional[str] = Field(None, min_length=1)
    why_it_matters: Optional[str] = Field(None, min_length=1)
    sop_markdown: Optional[str] = Field(None, min_length=1)
    priority_tier: Optional[PriorityTier] = None
    track: Optional[TrackTag] = None
    is_active: Optional[bool] = None


def _coerce_string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except Exception:
            return []
        value = parsed
    if not isinstance(value, list):
        return []
    return [str(item) for item in value]


class SeoPlaybookItemOut(BaseModel):
    model_config = {"from_attributes": True}

    id: str
    pillar_id: str
    label: str
    agent_instruction: str
    client_recommendation_template: str
    weight: int
    sort_order: int
    avoid_rules: List[str] = Field(default_factory=list)
    is_scored: bool = True

    @field_validator("avoid_rules", mode="before")
    @classmethod
    def _parse_avoid_rules(cls, value: Any) -> list[str]:
        return _coerce_string_list(value)

    @field_validator("is_scored", mode="before")
    @classmethod
    def _default_is_scored(cls, value: Any) -> bool:
        return True if value is None else value


class SeoPlaybookPillarOut(BaseModel):
    model_config = {"from_attributes": True}

    id: str
    slug: str
    title: str
    summary: str
    why_it_matters: str
    sop_markdown: str
    priority_tier: PriorityTier = "P1"
    track: TrackTag = "BOTH"
    is_active: bool
    created_at: datetime
    updated_at: datetime
    items: List[SeoPlaybookItemOut] = Field(default_factory=list)

    @field_validator("priority_tier", mode="before")
    @classmethod
    def _default_priority_tier(cls, value: Any) -> str:
        return value or "P1"

    @field_validator("track", mode="before")
    @classmethod
    def _default_track(cls, value: Any) -> str:
        return value or "BOTH"


# ── Checklist run schemas ─────────────────────────────────────────────────────


class SeoRunUpdateIn(BaseModel):
    checked_item_ids: List[str] = Field(default_factory=list)
    notes: Dict[str, str] = Field(default_factory=dict)


class SeoRunWarning(BaseModel):
    code: str
    item_id: Optional[str] = None
    item_label: Optional[str] = None
    message: str


class SeoRunOut(BaseModel):
    id: Optional[str] = None
    business_unit_id: str
    pillar_id: str
    cycle_label: str
    score: int
    status: str
    checked_item_ids: List[str] = Field(default_factory=list)
    notes: Dict[str, str] = Field(default_factory=dict)
    warnings: List[SeoRunWarning] = Field(default_factory=list)
    completed_by: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class SeoPillarRunOut(BaseModel):
    pillar: SeoPlaybookPillarOut
    run: SeoRunOut


class SeoRunsResponse(BaseModel):
    cycle: str
    pillars: List[SeoPillarRunOut] = Field(default_factory=list)


class SeoRecommendationOut(BaseModel):
    business_unit_id: str
    pillar_id: str
    cycle_label: str
    score: int
    status: str
    recommendation: str
