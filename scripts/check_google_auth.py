"""Diagnose Google OAuth credentials without printing any secret values.

Checks:
1. Google Ads refresh token (global ``GOOGLE_ADS_*`` credentials).
2. Google Ads API access (developer token + customer visibility).
3. GSC client credentials against a per-Business-Unit stored refresh token.

Run on the server (or locally with a valid .env):

    PYTHONPATH=. python scripts/check_google_auth.py

Exit code is always 0 unless ``--strict`` is passed, so it is safe to run as
a non-fatal deploy diagnostic.
"""

from __future__ import annotations

import asyncio
import sys

import httpx
from google.ads.googleads.errors import GoogleAdsException
from sqlalchemy import select

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.models.business_unit import BusinessUnit
from app.services.google_ads import get_google_ads_client

TOKEN_URL = "https://oauth2.googleapis.com/token"


async def _check_refresh(
    label: str,
    client_id: str,
    client_secret: str,
    refresh_token: str | None,
) -> bool:
    if not refresh_token:
        print(f"[{label}] MISSING refresh token")
        return False
    if not client_id or not client_secret:
        print(f"[{label}] MISSING client id/secret")
        return False

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            TOKEN_URL,
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
        )

    if resp.status_code == 200:
        print(f"[{label}] OK — refresh token is valid")
        return True

    try:
        payload = resp.json()
        error = payload.get("error", resp.text[:200])
        description = payload.get("error_description", "")
    except Exception:
        error = resp.text[:200]
        description = ""
    print(f"[{label}] FAILED HTTP {resp.status_code}: {error} {description}".rstrip())
    return False


def _list_accessible_customers() -> list[str]:
    client = get_google_ads_client()
    service = client.get_service("CustomerService")
    response = service.list_accessible_customers()
    return [name.split("/")[-1] for name in response.resource_names]


async def _check_google_ads_api() -> bool:
    if not settings.google_ads_developer_token:
        print("[GOOGLE_ADS_API] MISSING developer token")
        return False
    if not settings.google_ads_customer_id:
        print("[GOOGLE_ADS_API] MISSING configured customer id")
        return False
    configured_customer_id = settings.google_ads_customer_id.replace("-", "")
    try:
        customers = await asyncio.to_thread(_list_accessible_customers)
    except Exception as exc:  # noqa: BLE001 - diagnostic output only
        print(f"[GOOGLE_ADS_API] FAILED: {exc}")
        return False

    print(f"[GOOGLE_ADS_API] OK — {len(customers)} accessible customer(s)")

    # Verify the configured customer is actually usable for API calls (e.g.
    # Keyword Planner). A CANCELED/SUSPENDED account can still appear in the
    # accessible list, but calls fail with CUSTOMER_NOT_ENABLED.
    try:
        client = get_google_ads_client()
        service = client.get_service("GoogleAdsService")
        rows = list(
            service.search(
                customer_id=configured_customer_id,
                query=(
                    "SELECT customer.id, customer.descriptive_name, "
                    "customer.status, customer.manager FROM customer LIMIT 1"
                ),
            )
        )
        if not rows:
            print(
                f"[GOOGLE_ADS_API] FAILED: configured customer "
                f"{configured_customer_id} returned no customer record"
            )
            return False
        customer = rows[0].customer
        status_name = customer.status.name
        if status_name != "ENABLED":
            print(
                f"[GOOGLE_ADS_API] FAILED: configured customer "
                f"{configured_customer_id} is {status_name}; Keyword Planner "
                "requires an ENABLED customer (not a canceled child account)"
            )
            return False
        print(
            f"[GOOGLE_ADS_API] OK — configured customer {configured_customer_id} "
            f"({customer.descriptive_name or 'unnamed'}) is ENABLED"
            + (" (manager)" if customer.manager else "")
        )
    except GoogleAdsException as exc:
        details = []
        try:
            for error in exc.failure.errors:
                details.append(error.message or error.error_code.name)
        except Exception:  # noqa: BLE001
            pass
        reason = "; ".join(details) if details else str(exc)
        print(
            f"[GOOGLE_ADS_API] FAILED: configured customer "
            f"{configured_customer_id} is not usable: {reason[:300]}"
        )
        return False
    except Exception as exc:  # noqa: BLE001 - diagnostic output only
        print(
            f"[GOOGLE_ADS_API] FAILED: configured customer "
            f"{configured_customer_id} check error: {exc}"
        )
        return False
    return True


async def _first_gsc_token() -> tuple[str, str] | None:
    async with AsyncSessionLocal() as db:
        bu = await db.scalar(
            select(BusinessUnit)
            .where(BusinessUnit.gsc_refresh_token.is_not(None))
            .limit(1)
        )
    if not bu or not bu.gsc_refresh_token:
        return None
    return bu.id, bu.gsc_refresh_token


async def main(strict: bool = False) -> int:
    results: list[bool] = []

    results.append(
        await _check_refresh(
            "GOOGLE_ADS_TOKEN",
            settings.google_ads_client_id,
            settings.google_ads_client_secret,
            settings.google_ads_refresh_token,
        )
    )
    results.append(await _check_google_ads_api())

    gsc = await _first_gsc_token()
    if gsc:
        bu_id, token = gsc
        results.append(
            await _check_refresh(
                f"GSC_TOKEN[{bu_id}]",
                settings.gsc_client_id,
                settings.gsc_client_secret,
                token,
            )
        )
    else:
        print("[GSC_TOKEN] No Business Unit has a stored GSC refresh token")
        results.append(False)

    if strict and not all(results):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main("--strict" in sys.argv)))
