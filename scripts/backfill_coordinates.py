"""One-off backfill: resolve Business Unit coordinates without Google quota.

Sources, in order:

1. ``google_business_map_url`` — ``@lat,lng`` and ``!3d<lat>!4d<lng>``
   patterns. Short links (``goo.gl`` / ``maps.app.goo.gl``) are resolved with a
   plain HTTP redirect, never a Places API call.
2. Stored GBP cache in ``digital_footprint_metrics`` (``gbp`` /
   ``google_business`` ``latitude``/``longitude``) — real Place Details data,
   not a city geocode.

Coordinates are **never** derived from a city name. BUs that cannot be
resolved are marked ``metadata.ci_geocode_pending = true`` so an explicit
geocoding job can pick them up after the Google quota resets.

Run on the server (or locally with a valid .env):

    PYTHONPATH=. python scripts/backfill_coordinates.py [--apply]
"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any, Optional, Tuple

from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.models.business_unit import BusinessUnit
from app.services.places import extract_coords_from_map_url_or_redirect


def _as_dict(value: Any) -> dict:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except Exception:
            return {}
    return value if isinstance(value, dict) else {}


def _coords_from_stored_gbp(bu: BusinessUnit) -> Optional[Tuple[float, float]]:
    dfm = _as_dict(getattr(bu, "digital_footprint_metrics", None))
    for key in ("gbp", "google_business"):
        block = _as_dict(dfm.get(key))
        lat, lng = block.get("latitude"), block.get("longitude")
        if lat is not None and lng is not None:
            try:
                return float(lat), float(lng)
            except (TypeError, ValueError):
                continue
    return None


async def main(apply: bool) -> None:
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(BusinessUnit).order_by(BusinessUnit.name))
        bus = list(result.scalars().all())

        rows: list[tuple] = []
        for bu in bus:
            if bu.latitude is not None and bu.longitude is not None:
                rows.append((bu.name, bu.latitude, bu.longitude, "already_set"))
                if apply and (bu.extra_metadata or {}).get("ci_geocode_pending"):
                    bu.extra_metadata = {**(bu.extra_metadata or {}), "ci_geocode_pending": False}
                continue

            coords = await extract_coords_from_map_url_or_redirect(
                getattr(bu, "google_business_map_url", None)
            )
            source = "map_url"
            if not coords:
                coords = _coords_from_stored_gbp(bu)
                source = "stored_gbp"
            if not coords:
                rows.append((bu.name, None, None, "needs_manual"))
                if apply:
                    bu.extra_metadata = {**(bu.extra_metadata or {}), "ci_geocode_pending": True}
                continue

            lat, lng = coords
            rows.append((bu.name, lat, lng, source))
            if apply:
                bu.latitude = lat
                bu.longitude = lng
                bu.extra_metadata = {**(bu.extra_metadata or {}), "ci_geocode_pending": False}

        if apply:
            await db.commit()

    resolved = [r for r in rows if r[3] in ("map_url", "stored_gbp", "already_set")]
    manual = [r for r in rows if r[3] == "needs_manual"]

    print(f"\n== Backfill coordinates ({'APPLIED' if apply else 'DRY RUN'}) ==")
    print(f"BUs scanned: {len(rows)}")
    print(f"\nResolved from URL / cache, {len(resolved)}:")
    for name, lat, lng, source in resolved:
        print(f"  - {name!r}: {lat}, {lng}  (source={source})")
    if not resolved:
        print("  (none)")

    print(f"\nNeed manual entry, {len(manual)}:")
    for name, _lat, _lng, _source in manual:
        print(f"  - {name!r}")
    if not manual:
        print("  (none)")


if __name__ == "__main__":
    asyncio.run(main("--apply" in sys.argv))
