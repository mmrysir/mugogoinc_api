"""Cross-Business-Unit integrity checks for Competitive Intelligence.

A Google Business Profile (place_id / Maps URL) identifies exactly one
business. Two BUs bound to the same profile will resolve the same coordinates
and review data — the root cause of the visiondrill anomaly, where a Nairobi
BU inherited Waridi's Nungwi place id and therefore its coordinates.

These helpers make the invariant explicit at write time.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.business_unit import BusinessUnit

_TRUSTED_COORDINATE_SOURCES = {"gbp", "manual"}


def _as_dict(value: Any) -> dict:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except Exception:
            return {}
    return value if isinstance(value, dict) else {}


def choose_place_id_keeper(group: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Pick the BU that should keep a duplicated Place ID.

    Preference: a trusted coordinate source (``gbp``/``manual``), then the most
    reviews, then the oldest row. This keeps Waridi and clears the BU that
    merely inherited its profile (visiondrill).
    """

    def score(row: Dict[str, Any]) -> tuple:
        meta = _as_dict(row.get("metadata") or row.get("extra_metadata"))
        source = meta.get("coordinate_source")
        trusted = 1 if source in _TRUSTED_COORDINATE_SOURCES else 0
        reviews = int(row.get("google_business_review_count") or 0)
        created = row.get("created_at")
        timestamp = created.timestamp() if isinstance(created, datetime) else 0.0
        return (trusted, reviews, -timestamp)

    return max(group, key=score)


_RATING_DERIVED_BLOCKS = ("gbp", "google_business", "competitive_intelligence")


def cleared_binding_values(row: Dict[str, Any]) -> Dict[str, Any]:
    """Column values that unbind a duplicate Place ID from a BU.

    Rating, review count and rating-derived cached blocks are removed. When the
    coordinates themselves were inherited from the shared Profile
    (``coordinate_source == "gbp"``), they are cleared too: they would otherwise
    keep anchoring CI to the other business. Human-verified (``manual``) or
    ``map_url`` coordinates are left untouched.
    """
    meta = _as_dict(row.get("metadata") or row.get("extra_metadata"))
    meta.pop("place_id_binding", None)
    footprint = _as_dict(row.get("digital_footprint_metrics"))
    for key in _RATING_DERIVED_BLOCKS:
        footprint.pop(key, None)

    values: Dict[str, Any] = {
        "google_business_place_id": None,
        "google_business_map_url": None,
        "google_business_rating": None,
        "google_business_review_count": None,
        "metadata": meta,
        "digital_footprint_metrics": footprint or None,
    }

    if meta.get("coordinate_source") == "gbp":
        meta.pop("coordinate_source", None)
        meta["ci_geocode_pending"] = True
        values.update(latitude=None, longitude=None)

    return values


async def find_gbp_conflict(
    db: AsyncSession, place_id: Optional[str], exclude_bu_id: Optional[str] = None
) -> Optional[BusinessUnit]:
    """Return another BU already bound to ``place_id``, if any."""
    clean = (place_id or "").strip()
    if not clean:
        return None
    stmt = select(BusinessUnit).where(BusinessUnit.google_business_place_id == clean)
    if exclude_bu_id:
        stmt = stmt.where(BusinessUnit.id != exclude_bu_id)
    result = await db.execute(stmt.limit(1))
    return result.scalars().first()


def conflict_detail(other: BusinessUnit) -> dict:
    return {
        "error_code": "gbp_place_already_bound",
        "detail": (
            "This Google Business Profile is already bound to another Business "
            "Unit. Each Business Unit must have its own GBP."
        ),
        "conflicting_business_unit_id": getattr(other, "id", None),
        "conflicting_business_unit_name": getattr(other, "name", None),
    }
