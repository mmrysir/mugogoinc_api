"""Readiness checks for Competitive Intelligence.

``check_readiness`` returns ``(blockers, warnings)``. Blockers are hard
requirements (coordinates + a category); warnings are non-blocking (missing
country_code when coordinates already exist, missing city).

Country-code derivation order is city -> phone prefix. ``target_country`` is
Google Ads geo-targeting (e.g. 2404 = Kenya), NOT the business location, so it
is never used to derive ``country_code``.
"""

from __future__ import annotations

import re
from typing import Any, List, Optional, Tuple

# Common city substring -> ISO country code (primary signal, wins on conflict)
CITY_TO_COUNTRY = [
    ("stone town", "TZ"),
    ("zanzibar", "TZ"),
    ("nungwi", "TZ"),
    ("dar es salaam", "TZ"),
    ("arusha", "TZ"),
    ("dodoma", "TZ"),
    ("nairobi", "KE"),
    ("mombasa", "KE"),
    ("kampala", "UG"),
]

# Phone country prefix -> ISO country code (secondary signal)
PHONE_TO_COUNTRY = [
    ("+255", "TZ"),
    ("+254", "KE"),
    ("+256", "UG"),
    ("+1", "US"),
    ("+44", "GB"),
]


def _country_from_city(city: Optional[str]) -> Optional[str]:
    city = (city or "").lower()
    for c, code in CITY_TO_COUNTRY:
        if c in city:
            return code
    return None


def _country_from_phone(bu: Any) -> Optional[str]:
    for field in ("owner_whatsapp_number", "phone"):
        phone = str(getattr(bu, field, "") or "")
        for prefix, code in PHONE_TO_COUNTRY:
            if prefix in phone:
                return code
    return None


def derive_country_code(bu: Any) -> Optional[str]:
    """Derive a 2-letter country code: city first, then phone prefix.

    ``target_country`` is intentionally ignored (it is ad geo-targeting, not
    business location).
    """
    city_code = _country_from_city(getattr(bu, "city", None))
    if city_code:
        return city_code
    return _country_from_phone(bu)


def country_derivation_detail(bu: Any) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Return (code, source, conflict). Source is 'city' or 'phone'; conflict is
    a human-readable string when city and phone disagree."""
    city_code = _country_from_city(getattr(bu, "city", None))
    phone_code = _country_from_phone(bu)
    if city_code:
        conflict = (
            f"city={city_code} vs phone={phone_code}"
            if (phone_code and phone_code != city_code)
            else None
        )
        return city_code, "city", conflict
    if phone_code:
        return phone_code, "phone", None
    return None, None, None


def check_readiness(bu: Any) -> Tuple[List[str], List[str]]:
    """Return (blockers, warnings) for a Business Unit.

    Hard requirements: coordinates + primary_type (falling back to
    google_category or industry). Missing country_code is a non-blocking
    warning when coordinates exist, and a blocker only when coordinates are
    missing (we would need it to geocode).
    """
    blockers: List[str] = []
    warnings: List[str] = []

    from app.services.ci_coordinates import coordinates_trusted

    if getattr(bu, "latitude", None) is None or getattr(bu, "longitude", None) is None:
        blockers.append("coordinates")
    elif not coordinates_trusted(bu):
        # Present but provisional (legacy city geocode / unknown). Never use a
        # city-derived anchor for CI.
        blockers.append("coordinates")
        warnings.append("coordinates_unverified")

    primary_type = (
        getattr(bu, "primary_type", None)
        or getattr(bu, "google_category", None)
        or getattr(bu, "industry", None)
    )
    if not primary_type:
        blockers.append("primary_type")

    if not getattr(bu, "country_code", None):
        if "coordinates" in blockers:
            blockers.append("country_code")
        else:
            warnings.append("country_code")

    if not getattr(bu, "city", None):
        warnings.append("city")

    # Non-blocking: CI can discover rivals without the client's own Place ID,
    # but it cannot resolve a live client rating or benchmark reputation.
    if not (getattr(bu, "google_business_place_id", None) or "").strip():
        warnings.append("place_id_missing")

    return blockers, warnings
