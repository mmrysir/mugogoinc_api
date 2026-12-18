from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Optional

from pydantic import BaseModel, Field, model_validator


# ── Playbook schemas ──────────────────────────────────────────────────────────


class SeoPlaybookItemIn(BaseModel):
    id: Optional[str] = Field(None, max_length=36)
    label: str = Field(..., min_length=1, max_length=160)
    agent_instruction: str = Field(..., min_length=1)
    client_recommendation_template: str = Field(..., min_length=1)
    weight: int = Field(..., gt=0, strict=True)
    sort_order: int = 0


class SeoPlaybookPillarIn(BaseModel):
    id: Optional[str] = Field(None, max_length=36)
    slug: str = Field(..., min_length=1, max_length=64)
    title: str = Field(..., min_length=1, max_length=120)
    summary: str = Field(..., min_length=1)
    why_it_matters: str = Field(..., min_length=1)
    sop_markdown: str = Field(..., min_length=1)
    is_active: bool = True
    items: List[SeoPlaybookItemIn] = Field(..., min_length=1)

    @model_validator(mode="after")
    def _weights_sum_to_100(self) -> "SeoPlaybookPillarIn":
        total = sum(item.weight for item in self.items)
        if total != 100:
            raise ValueError(
                f"Pillar item weights must sum to 100 (got {total})"
            )
        return self


class SeoPlaybookPillarPatchIn(BaseModel):
    slug: Optional[str] = Field(None, min_length=1, max_length=64)
    title: Optional[str] = Field(None, min_length=1, max_length=120)
    summary: Optional[str] = Field(None, min_length=1)
    why_it_matters: Optional[str] = Field(None, min_length=1)
    sop_markdown: Optional[str] = Field(None, min_length=1)
    is_active: Optional[bool] = None


class SeoPlaybookItemOut(BaseModel):
    model_config = {"from_attributes": True}

    id: str
    pillar_id: str
    label: str
    agent_instruction: str
    client_recommendation_template: str
    weight: int
    sort_order: int


class SeoPlaybookPillarOut(BaseModel):
    model_config = {"from_attributes": True}

    id: str
    slug: str
    title: str
    summary: str
    why_it_matters: str
    sop_markdown: str
    is_active: bool
    created_at: datetime
    updated_at: datetime
    items: List[SeoPlaybookItemOut] = Field(default_factory=list)


# ── Checklist run schemas ─────────────────────────────────────────────────────


class SeoRunUpdateIn(BaseModel):
    checked_item_ids: List[str] = Field(default_factory=list)
    notes: Dict[str, str] = Field(default_factory=dict)


class SeoRunOut(BaseModel):
    id: Optional[str] = None
    business_unit_id: str
    pillar_id: str
    cycle_label: str
    score: int
    status: str
    checked_item_ids: List[str] = Field(default_factory=list)
    notes: Dict[str, str] = Field(default_factory=dict)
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
