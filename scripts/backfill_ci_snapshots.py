"""One-off migration: legacy CI snapshots -> ci_runs / ci_competitors.

Reads ``business_units.digital_footprint_metrics['competitive_intelligence']``
and writes a succeeded ``ci_runs`` row plus ``ci_competitors`` rows.

Rules:
  * BUs without coordinates are **not** migrated and not geocoded here.
  * BUs whose legacy snapshot was already empty are skipped.
  * Migrated runs are marked ``source=cached`` and keep their original
    ``last_fetched_at`` / ``audited_at`` timestamp.
  * ``distance_m`` is taken from the legacy snapshot when present, otherwise
    computed with haversine from the BU anchor.
  * Raw review text is stripped (``sanitize_snapshot``).

Run on the server (or locally with a valid .env):

    PYTHONPATH=. python scripts/backfill_ci_snapshots.py [--apply]

Dry run by default. Prints the counts that must be posted before deploying.
"""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.models.business_unit import BusinessUnit
from app.models.ci import CICompetitor, CIRun
from app.services.ci_coordinates import coordinates_trusted
from app.services.ci_store import (
    build_run_params,
    extract_competitors,
    sanitize_snapshot,
    _distance_of,
)


def _as_dict(value: Any) -> dict:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except Exception:
            return {}
    return value if isinstance(value, dict) else {}


def _parse_dt(value: Any) -> Optional[datetime]:
    if not value:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


async def main(apply: bool) -> None:
    async with AsyncSessionLocal() as db:
        bus = list((await db.execute(select(BusinessUnit).order_by(BusinessUnit.name))).scalars().all())

        # Include every status: a previously migrated run that later failed must
        # still block a duplicate on re-run.
        existing = (await db.execute(select(CIRun))).scalars().all()
        seen = {
            (
                r.business_unit_id,
                (r.params or {}).get("legacy_key")
                or (r.params or {}).get("legacy_fetched_at"),
            )
            for r in existing
            # Include runs created by the first migration (which predates
            # ``legacy_migrated``) as well as the new marker.
            if (r.params or {}).get("legacy_migrated")
            or (r.params or {}).get("legacy_fetched_at")
        }

        migrated: list[tuple] = []
        skipped_no_coords: list[str] = []
        skipped_untrusted: list[str] = []
        skipped_empty: list[str] = []
        skipped_duplicate: list[str] = []

        for bu in bus:
            if bu.latitude is None or bu.longitude is None:
                skipped_no_coords.append(bu.name)
                continue
            if not coordinates_trusted(bu):
                # City-derived / unknown anchors are not usable for CI.
                skipped_untrusted.append(bu.name)
                continue

            dfm = _as_dict(getattr(bu, "digital_footprint_metrics", None))
            ci = dfm.get("competitive_intelligence")
            if not isinstance(ci, dict) or not extract_competitors(ci):
                skipped_empty.append(bu.name)
                continue

            fetched_raw = ci.get("last_fetched_at") or ci.get("audited_at")
            # Stable key even when the legacy snapshot has no timestamp, so a
            # second --apply can never create a duplicate run.
            legacy_key = str(fetched_raw) if fetched_raw else "legacy:no-timestamp"
            key = (bu.id, legacy_key)
            if key in seen:
                skipped_duplicate.append(bu.name)
                continue
            seen.add(key)

            fetched_at = _parse_dt(fetched_raw) or datetime.now(timezone.utc)
            scope = _as_dict(ci.get("scope_config"))
            radius = int(scope.get("search_radius_meters") or bu.search_radius_meters or 10000)
            top_n = int(scope.get("competitor_limit") or bu.competitor_limit or 5)

            params = build_run_params(bu, radius, top_n, source="cached")
            params["legacy_migrated"] = True
            params["legacy_key"] = legacy_key
            params["legacy_fetched_at"] = fetched_raw

            snapshot = sanitize_snapshot(ci)
            snapshot.setdefault(
                "stages",
                {"anchor": "ok", "discover": "cached", "enrich": "cached", "analyze": "cached"},
            )
            snapshot.setdefault("analysis_source", "heuristic")
            snapshot["last_fetched_at"] = fetched_raw

            competitors = extract_competitors(ci)
            migrated.append((bu.name, fetched_raw, radius, top_n, len(competitors)))

            if not apply:
                continue

            run = CIRun(
                business_unit_id=bu.id,
                params=params,
                status="succeeded",
                stages=snapshot.get("stages") or {},
                error_code=None,
                places_calls=0,
                snapshot=snapshot,
                created_at=fetched_at,
                finished_at=fetched_at,
            )
            db.add(run)
            await db.flush()

            anchor_lat = params.get("anchor_lat")
            anchor_lng = params.get("anchor_lng")
            for c in competitors:
                if not isinstance(c, dict):
                    continue
                lat = c.get("lat") if c.get("lat") is not None else c.get("latitude")
                lng = c.get("lng") if c.get("lng") is not None else c.get("longitude")
                distance = _distance_of(c)
                if (
                    distance is None
                    and anchor_lat is not None
                    and anchor_lng is not None
                    and lat is not None
                    and lng is not None
                ):
                    from app.services.competitors import haversine_meters

                    distance = haversine_meters(
                        float(anchor_lat), float(anchor_lng), float(lat), float(lng)
                    )
                db.add(
                    CICompetitor(
                        run_id=run.id,
                        place_id=c.get("place_id"),
                        name=c.get("name"),
                        address=c.get("address"),
                        lat=float(lat) if lat is not None else None,
                        lng=float(lng) if lng is not None else None,
                        distance_m=distance,
                        rating=c.get("rating"),
                        reviews_count=c.get("reviews_count"),
                        website=c.get("websiteUri") or c.get("website"),
                    )
                )

        if apply:
            await db.commit()

    print(f"\n== Backfill CI snapshots ({'APPLIED' if apply else 'DRY RUN'}) ==")
    print(f"BUs scanned: {len(bus)}")
    print(f"Migrated: {len(migrated)}")
    for name, fetched, radius, top_n, comps in migrated:
        print(f"  - {name!r}: fetched_at={fetched}, radius_m={radius}, top_n={top_n}, competitors={comps}")
    if not migrated:
        print("  (none)")

    print(f"\nSkipped — no coordinates: {len(skipped_no_coords)}")
    for name in skipped_no_coords:
        print(f"  - {name!r}")
    if not skipped_no_coords:
        print("  (none)")

    print(f"\nSkipped — untrusted (city/unknown) coordinates: {len(skipped_untrusted)}")
    for name in skipped_untrusted:
        print(f"  - {name!r}")
    if not skipped_untrusted:
        print("  (none)")

    print(f"\nSkipped — empty legacy snapshot: {len(skipped_empty)}")
    for name in skipped_empty:
        print(f"  - {name!r}")
    if not skipped_empty:
        print("  (none)")

    if skipped_duplicate:
        print(f"\nSkipped — already migrated: {len(skipped_duplicate)}")
        for name in skipped_duplicate:
            print(f"  - {name!r}")


if __name__ == "__main__":
    asyncio.run(main("--apply" in sys.argv))
