"""Readiness checks for Competitive Intelligence."""

from __future__ import annotations

from typing import Any, List


def check_readiness(bu: Any) -> List[str]:
    """Return a list of missing anchors. Empty list means ready."""
    missing: List[str] = []
    if getattr(bu, "latitude", None) is None or getattr(bu, "longitude", None) is None:
        missing.append("coordinates")
    primary_type = getattr(bu, "primary_type", None) or getattr(bu, "google_category", None) or getattr(bu, "industry", None)
    if not primary_type:
        missing.append("primary_type")
    if not getattr(bu, "country_code", None):
        missing.append("country_code")
    if not getattr(bu, "city", None):
        missing.append("city")
    return missing