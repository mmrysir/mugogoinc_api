"""Cross-Business-Unit integrity checks for Competitive Intelligence.

A Google Business Profile (place_id / Maps URL) identifies exactly one
business. Two BUs bound to the same profile will resolve the same coordinates
and review data — the root cause of the visiondrill anomaly, where a Nairobi
BU inherited Waridi's Nungwi place id and therefore its coordinates.

These helpers make the invariant explicit at write time.
"""

from __future__ import annotations

from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.business_unit import BusinessUnit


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
