"""One-off backfill: resolve Business Unit coordinates without Google quota.

Sources, in order:

1. ``google_business_map_url`` — ``@lat,lng`` and ``!3d<lat>!4d<lng>``
   patterns. Short links (``goo.gl`` / ``maps.app.goo.gl``) are resolved with a
   plain HTTP redirect, never a Places API call.
2. Stored GBP cache in ``digital_footprint_metrics`` (``gbp`` /
   ``google_business`` ``latitude``/``longitude``) — real Place Details data,
   not a city geocode.

Coordinates are **never** derived from a city name. Existing coordinates are
classified and written to ``metadata.coordinate_source``:

  * ``gbp`` / ``map_url`` / ``manual`` — trusted anchors
  * ``city_geocode`` / ``unknown`` — provisional; CI stays blocked until a
    human confirms them (or a trusted source is found)
  * missing — marked ``metadata.ci_geocode_pending = true`` for an explicit
    geocoding job after the Google quota resets

Run on the server (or locally with a valid .env):

    PYTHONPATH=. python scripts/backfill_coordinates.py [--apply]
"""

from __future__ import annotations

import asyncio
import sys
from typing import Optional, Tuple

from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.models.business_unit import BusinessUnit
from app.services.ci_coordinates import (
    TRUSTED_SOURCES,
    classify_coordinate_source,
    stored_gbp_coords,
)
from app.services.places import extract_coords_from_map_url_or_redirect


def _set_meta(bu: BusinessUnit, source: Optional[str], pending: bool) -> None:
    meta = dict(bu.extra_metadata or {})
    if source:
        meta["coordinate_source"] = source
    meta["ci_geocode_pending"] = pending
    bu.extra_metadata = meta


async def main(apply: bool) -> None:
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(BusinessUnit).order_by(BusinessUnit.name))
        bus = list(result.scalars().all())

        trusted: list[tuple] = []
        provisional: list[tuple] = []
        missing: list[tuple] = []

        for bu in bus:
            if bu.latitude is not None and bu.longitude is not None:
                source = classify_coordinate_source(bu)
                if source in TRUSTED_SOURCES:
                    trusted.append((bu.name, bu.latitude, bu.longitude, source))
                    if apply:
                        _set_meta(bu, source, pending=False)
                else:
                    provisional.append((bu.name, bu.latitude, bu.longitude, source))
                    if apply:
                        _set_meta(bu, source, pending=True)
                continue

            coords = await extract_coords_from_map_url_or_redirect(
                getattr(bu, "google_business_map_url", None)
            )
            source = "map_url"
            if not coords:
                coords = stored_gbp_coords(bu)
                source = "gbp"
            if not coords:
                missing.append((bu.name, bu.google_business_map_url))
                if apply:
                    _set_meta(bu, None, pending=True)
                continue

            lat, lng = coords
            trusted.append((bu.name, lat, lng, source))
            if apply:
                bu.latitude = lat
                bu.longitude = lng
                _set_meta(bu, source, pending=False)

        if apply:
            await db.commit()

    print(f"\n== Backfill coordinates ({'APPLIED' if apply else 'DRY RUN'}) ==")
    print(f"BUs scanned: {len(bus)}")

    print(f"\nTrusted anchors (URL / GBP / manual), {len(trusted)}:")
    for name, lat, lng, source in trusted:
        print(f"  - {name!r}: {lat}, {lng}  (source={source})")
    if not trusted:
        print("  (none)")

    print(f"\nProvisional / unverified existing coords, {len(provisional)}:")
    for name, lat, lng, source in provisional:
        print(f"  - {name!r}: {lat}, {lng}  (source={source}) — needs manual confirmation")
    if not provisional:
        print("  (none)")

    print(f"\nMissing — needs manual entry / geocode queue, {len(missing)}:")
    for name, map_url in missing:
        print(f"  - {name!r}: map_url={map_url!r}")
    if not missing:
        print("  (none)")


if __name__ == "__main__":
    asyncio.run(main("--apply" in sys.argv))
