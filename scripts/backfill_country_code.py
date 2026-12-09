"""One-off backfill: derive and persist country_code for Business Units.

Derivation order is **city -> phone prefix**. ``target_country`` is Google Ads
geo-targeting (e.g. 2404 = Kenya), NOT the business location, so it is never
read. City wins on conflict; every conflict is printed.

Run on the server (or locally with a valid .env):

    PYTHONPATH=. python scripts/backfill_country_code.py [--apply]

Without --apply it is a dry run: it prints the before/after derivation and any
BUs that cannot be resolved, but writes nothing.
"""

from __future__ import annotations

import asyncio
import sys

from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.models.business_unit import BusinessUnit
from app.services.ci_readiness import country_derivation_detail


async def main(apply: bool) -> None:
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(BusinessUnit).order_by(BusinessUnit.name))
        bus = list(result.scalars().all())

        rows: list[tuple] = []
        conflicts: list[str] = []
        unresolved: list[tuple] = []

        for bu in bus:
            before = bu.country_code
            code, source, conflict = country_derivation_detail(bu)
            if conflict:
                conflicts.append(f"{bu.name}: {conflict}")
            if not code:
                unresolved.append((bu.name, bu.city, bu.owner_whatsapp_number, bu.phone))
                rows.append((bu.name, before, None, None))
                continue
            rows.append((bu.name, before, code, source))
            if apply and bu.country_code != code:
                bu.country_code = code

        if apply:
            await db.commit()

    print(f"\n== Backfill country_code ({'APPLIED' if apply else 'DRY RUN'}) ==")
    print(f"BUs scanned: {len(rows)}")
    print("\nBefore -> After:")
    for name, before, after, source in rows:
        arrow = f"{before or '∅'} -> {after or '∅'}"
        suffix = f"  (source={source})" if source else ""
        print(f"  - {name!r}: {arrow}{suffix}")

    print(f"\nConflicts (city wins), {len(conflicts)}:")
    for c in conflicts:
        print(f"  - {c}")
    if not conflicts:
        print("  (none)")

    print(f"\nUnresolved, {len(unresolved)}:")
    for name, city, wa, phone in unresolved:
        print(f"  - {name!r}: city={city!r}, whatsapp={wa!r}, phone={phone!r}")
    if not unresolved:
        print("  (none)")


if __name__ == "__main__":
    asyncio.run(main("--apply" in sys.argv))
