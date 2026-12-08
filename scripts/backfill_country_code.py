"""One-off backfill: derive and persist country_code for Business Units.

Run on the server (or locally with a valid .env):

    PYTHONPATH=. python scripts/backfill_country_code.py [--apply]

Without --apply it is a dry run: it prints the derivation and any BUs that
cannot be resolved, but writes nothing.
"""

from __future__ import annotations

import asyncio
import sys

from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.models.business_unit import BusinessUnit
from app.services.ci_readiness import derive_country_code


async def main(apply: bool) -> None:
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(BusinessUnit))
        bus = list(result.scalars().all())

    resolved: list[tuple] = []
    unresolved: list[tuple] = []
    already_set: int = 0

    for bu in bus:
        if bu.country_code:
            already_set += 1
            continue
        code = derive_country_code(bu)
        if code:
            resolved.append((bu.name, code, bu.target_country, bu.owner_whatsapp_number, bu.city))
            if apply:
                bu.country_code = code
        else:
            unresolved.append((bu.name, bu.target_country, bu.owner_whatsapp_number, bu.city))

    if apply:
        async with AsyncSessionLocal() as db:
            # re-select and apply (avoid stale instances)
            result = await db.execute(select(BusinessUnit))
            for bu in result.scalars().all():
                if not bu.country_code:
                    code = derive_country_code(bu)
                    if code:
                        bu.country_code = code
            await db.commit()

    print(f"\n== Backfill country_code ({'APPLIED' if apply else 'DRY RUN'}) ==")
    print(f"Already set: {already_set}")
    print(f"Resolvable ({len(resolved)}):")
    for name, code, tc, phone, city in resolved:
        print(f"  - {name!r}: {code}  (target_country={tc!r}, phone={phone!r}, city={city!r})")
    print(f"Unresolvable ({len(unresolved)}):")
    for name, tc, phone, city in unresolved:
        print(f"  - {name!r}: target_country={tc!r}, phone={phone!r}, city={city!r}")


if __name__ == "__main__":
    apply = "--apply" in sys.argv
    asyncio.run(main(apply))
