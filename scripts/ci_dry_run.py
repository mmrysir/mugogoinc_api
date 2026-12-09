"""Step 0b dry run: show the exact CI search inputs for every Business Unit.

For each BU prints:
  - readiness blockers / warnings
  - anchor (latitude, longitude)
  - normalized Google category (primary_type -> google_category -> industry)
  - query_text (what the Places text search would send)
  - country_code (city -> phone derivation, target_country ignored)

Makes **zero** Google calls.

    PYTHONPATH=. python scripts/ci_dry_run.py
"""

from __future__ import annotations

import asyncio

from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.models.business_unit import BusinessUnit
from app.services.ci_readiness import check_readiness, country_derivation_detail
from app.services.competitors import build_google_places_query, normalize_place_type


async def main() -> None:
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(BusinessUnit).order_by(BusinessUnit.name))
        bus = list(result.scalars().all())

    print(f"== Step 0b CI dry run ({len(bus)} BUs, zero Google calls) ==")
    for bu in bus:
        blockers, warnings = check_readiness(bu)
        category = normalize_place_type(
            getattr(bu, "primary_type", None)
            or getattr(bu, "google_category", None)
            or getattr(bu, "industry", None)
        )
        cc, cc_source, cc_conflict = country_derivation_detail(bu)
        print(f"\n- {bu.name!r} [{bu.id}]")
        print(f"    ready: {'yes' if not blockers else 'no'}")
        print(f"    blockers: {blockers or '[]'}")
        print(f"    warnings: {warnings or '[]'}")
        print(f"    anchor: ({bu.latitude}, {bu.longitude})")
        print(f"    category: {category!r}")
        print(f"    query_text: {build_google_places_query(bu)!r}")
        print(f"    country_code: {cc!r} (source={cc_source}, conflict={cc_conflict})")
        print(f"    radius_m: {bu.search_radius_meters}, top_n: {bu.competitor_limit}")


if __name__ == "__main__":
    asyncio.run(main())
