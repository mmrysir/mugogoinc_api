"""One-off admin: promote a UI-confirmed coordinate anchor to trusted manual.

The Edit Profile modal saves coordinates, but until the router fix shipped the
tenant-scoped PATCH never recorded provenance. This script unblocks an
already-saved anchor by setting ``coordinate_source=manual`` and clearing
``ci_geocode_pending``.

Dry run by default. It also prints the CI readiness of every Business Unit.

    PYTHONPATH=. python scripts/unblock_coordinate_source.py
    PYTHONPATH=. python scripts/unblock_coordinate_source.py --apply
"""

from __future__ import annotations

import argparse
import asyncio

from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.models.business_unit import BusinessUnit
from app.services.ci_coordinates import coordinates_trusted
from app.services.ci_readiness import check_readiness

DEFAULT_BU_ID = "8e05e453-9213-4543-9b5a-6fd4525bf460"  # beach holiday
DEFAULT_LAT = -5.8758493
DEFAULT_LNG = 39.3478609


async def main(apply: bool, bu_id: str, lat: float, lng: float) -> int:
    async with AsyncSessionLocal() as db:
        bu = await db.get(BusinessUnit, bu_id)
        if bu is None:
            print(f"ERROR: Business Unit {bu_id!r} not found")
            return 1

        meta = dict(bu.extra_metadata or {})
        print(f"== Target ({'APPLY' if apply else 'DRY RUN'}) ==")
        print(f"  {bu.name!r} [{bu.id}]")
        print(
            "  before: "
            f"lat={bu.latitude} lng={bu.longitude} "
            f"source={meta.get('coordinate_source')} "
            f"pending={meta.get('ci_geocode_pending')} "
            f"trusted={coordinates_trusted(bu)}"
        )

        if apply:
            bu.latitude = lat
            bu.longitude = lng
            meta["coordinate_source"] = "manual"
            meta["ci_geocode_pending"] = False
            bu.extra_metadata = meta
            await db.commit()
            await db.refresh(bu)
            print(
                "  after:  "
                f"lat={bu.latitude} lng={bu.longitude} "
                f"source={meta.get('coordinate_source')} "
                f"pending={meta.get('ci_geocode_pending')} "
                f"trusted={coordinates_trusted(bu)}"
            )
        else:
            print(
                f"  would set: lat={lat} lng={lng} "
                "source=manual pending=False"
            )

        bus = list(
            (await db.execute(select(BusinessUnit).order_by(BusinessUnit.name)))
            .scalars()
            .all()
        )
        print(f"\n== /ci/readiness (all {len(bus)} BUs) ==")
        for b in bus:
            blockers, warnings = check_readiness(b)
            m = b.extra_metadata or {}
            print(f"- {b.name!r} [{b.id}]")
            print(f"    ready={not blockers} missing={blockers} warnings={warnings}")
            print(
                f"    lat={b.latitude} lng={b.longitude} "
                f"source={m.get('coordinate_source')} "
                f"pending={m.get('ci_geocode_pending')}"
            )
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--bu-id", default=DEFAULT_BU_ID)
    parser.add_argument("--lat", type=float, default=DEFAULT_LAT)
    parser.add_argument("--lng", type=float, default=DEFAULT_LNG)
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main(args.apply, args.bu_id, args.lat, args.lng)))
