"""Read-only CI integrity report (zero Google calls).

Detects the two failure modes that silently corrupt anchors:

1. **Shared GBP identity** — two Business Units bound to the same
   ``google_business_place_id``. Place Details then returns the same location
   for both (the visiondrill / Waridi anomaly).
2. **Coordinate collisions** — two BUs whose stored anchors are within ~150 m
   of each other while their cities differ.

Run on the server (or locally with a valid .env):

    PYTHONPATH=. python scripts/ci_integrity_check.py
"""

from __future__ import annotations

import asyncio
import math
from collections import defaultdict

from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.models.business_unit import BusinessUnit
from app.services.ci_coordinates import classify_coordinate_source, coordinates_trusted


def _distance_m(a: BusinessUnit, b: BusinessUnit) -> float:
    lat1, lon1 = float(a.latitude), float(a.longitude)
    lat2, lon2 = float(b.latitude), float(b.longitude)
    radius = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(h))


async def main() -> None:
    async with AsyncSessionLocal() as db:
        bus = list(
            (await db.execute(select(BusinessUnit).order_by(BusinessUnit.name)))
            .scalars()
            .all()
        )

    print("\n== CI integrity report ==")
    print(f"BUs scanned: {len(bus)}")

    by_place: dict[str, list[BusinessUnit]] = defaultdict(list)
    for bu in bus:
        place_id = (bu.google_business_place_id or "").strip()
        if place_id:
            by_place[place_id].append(bu)

    shared = {pid: items for pid, items in by_place.items() if len(items) > 1}
    print(f"\nShared google_business_place_id: {len(shared)}")
    for pid, items in shared.items():
        print(f"  - place_id={pid}")
        for bu in items:
            print(
                f"      {bu.name!r}: city={bu.city!r} country={bu.country_code!r} "
                f"coords=({bu.latitude}, {bu.longitude}) "
                f"source={classify_coordinate_source(bu)} trusted={coordinates_trusted(bu)}"
            )
    if not shared:
        print("  (none)")

    located = [bu for bu in bus if bu.latitude is not None and bu.longitude is not None]
    collisions = []
    for i, a in enumerate(located):
        for b in located[i + 1 :]:
            dist = _distance_m(a, b)
            if dist <= 150 and (a.city or "").strip().lower() != (b.city or "").strip().lower():
                collisions.append((dist, a, b))

    print(f"\nCoordinate collisions (<150 m, different cities): {len(collisions)}")
    for dist, a, b in collisions:
        print(
            f"  - {a.name!r} ({a.city!r}, source={classify_coordinate_source(a)}) "
            f"vs {b.name!r} ({b.city!r}, source={classify_coordinate_source(b)}) "
            f"= {dist:.1f} m"
        )
    if not collisions:
        print("  (none)")

    print("\nAnchors:")
    for bu in bus:
        print(
            f"  - {bu.name!r}: coords=({bu.latitude}, {bu.longitude}) "
            f"source={classify_coordinate_source(bu)} trusted={coordinates_trusted(bu)} "
            f"city={bu.city!r} country={bu.country_code!r}"
        )


if __name__ == "__main__":
    asyncio.run(main())
