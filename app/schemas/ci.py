from __future__ import annotations

from typing import List

from pydantic import BaseModel, Field


class Insight(BaseModel):
    theme: str
    summary: str
    evidence_count: int = 0
    competitors: List[str] = Field(default_factory=list)


class CIAnalysis(BaseModel):
    vulnerabilities: List[Insight] = Field(default_factory=list, max_length=3)
    advantages: List[Insight] = Field(default_factory=list, max_length=3)
    blog_topics: List[str] = Field(default_factory=list, max_length=5)