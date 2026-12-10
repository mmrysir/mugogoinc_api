"""Audit client rating provenance for every Business Unit.

Prints, for each BU: Place ID, stored rating/review count, coordinate source,
CI readiness and the resolved ``client_rating`` / ``client_rating_source``.
Also shows the latest succeeded CI run's read-time stats (the same payload the
UI receives), so before/after can be compared.

Dry run by default. ``--autobind`` runs the conservative Place ID binder for
trusted anchors that have no Place ID; ``--live`` additionally resolves live
Place Details.

    PYTHONPATH=. python scripts/audit_ci_ratings.py
    PYTHONPATH=. python scripts/audit_ci_ratings.py --autobind
    PYTHONPATH=. python scripts/audit_ci_ratings.py --autobind --live
"""

from __future__ import annotations

import argparse
import asyncio

from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.models.business_unit import BusinessUnit
from app.models.ci import CIRun
from app.services.ci_autobind import autobind_place_id
from app.services.ci_coordinates import classify_coordinate_source, coordinates_trusted
from app.services.ci_readiness import check_readiness
from app.services.ci_stats import resolve_client_rating
from app.services.ci_store import run_to_payload


async def _latest_snapshot(db, bu_id: str):
    result = await db.execute(
        select(CIRun)
        .where(CIRun.business_unit_id == bu_id, CIRun.status == "succeeded")
        .order_by(CIRun.created_at.desc())
        .limit(1)
    )
    return result.scalars().first()


async def main(autobind: bool, live: bool) -> int:
    async with AsyncSessionLocal() as db:
        bus = list(
            (await db.execute(select(BusinessUnit).order_by(BusinessUnit.name)))
            .scalars()
            .all()
        )

        print("== Business Unit rating provenance ==")
        print(
            f"{'name':<30} {'place_id':<28} {'stored':>7} {'reviews':>8} "
            f"{'coord_source':<14} {'client_source':<13} ready"
        )
        print("-" * 120)

        for bu in bus:
            meta = bu.extra_metadata or {}
            live_details = None
            if live and (bu.google_business_place_id or "").strip():
                from app.services.places import fetch_google_place_details

                live_details = await fetch_google_place_details(
                    place_id=bu.google_business_place_id
                )
            info = resolve_client_rating(bu, live_details)
            blockers, warnings = check_readiness(bu)
            place_id = bu.google_business_place_id or "—"
            stored = bu.google_business_rating
            print(
                f"{(bu.name or '')[:30]:<30} {place_id[:28]:<28} "
                f"{str(stored):>7} {str(bu.google_business_review_count):>8} "
                f"{classify_coordinate_source(bu):<14} {info['source']:<13} "
                f"{not blockers}"
            )
            print(
                f"    resolved_rating={info['rating']} "
                f"resolved_reviews={info['review_count']} "
                f"binding={(meta.get('place_id_binding') or {}).get('status')} "
                f"missing={blockers} warnings={warnings}"
            )

            latest = await _latest_snapshot(db, bu.id)
            if latest is not None:
                # Show the authoritative read-time payload (the same one the UI
                # sees), not the raw legacy snapshot which may hold 0.0.
                payload = run_to_payload(latest, 10000, 5, bu=bu)
                full = payload.get("full") or {}
                pillar = full.get("pillar_summary") or {}
                print(
                    f"    latest_run={latest.id[:8]} "
                    f"read_time_client_rating={payload.get('client_rating')} "
                    f"read_time_source={payload.get('client_rating_source')} "
                    f"market_avg={payload.get('market_avg_rating')} "
                    f"rated={payload.get('market_rated_count')} "
                    f"rank={pillar.get('market_rank')}/{pillar.get('total_evaluated')} "
                    f"visible_rows={len(payload.get('data') or [])}"
                )

        if autobind:
            print("\n== Auto-bind (trusted anchors without a Place ID) ==")
            for bu in bus:
                if (bu.google_business_place_id or "").strip():
                    continue
                if not coordinates_trusted(bu):
                    continue
                result = await autobind_place_id(db, bu)
                print(f"- {bu.name!r} [{bu.id}]: {result}")
            await db.commit()
            print("Committed auto-bind results.")

    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--autobind", action="store_true")
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main(args.autobind, args.live)))
