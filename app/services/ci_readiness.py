"""Readiness checks for Competitive Intelligence.

``check_readiness`` returns ``(blockers, warnings)``. Blockers are hard
requirements (coordinates + a category); warnings are non-blocking (missing
country_code when coordinates already exist, missing city).
"""

from __future__ import annotations

import re
from typing import Any, List, Optional, Tuple

# Google Ads location criterion id -> ISO 3166-1 alpha-2 country code
GEO_ID_TO_COUNTRY = {
    "2404": "KE",  # Kenya
    "2834": "TZ",  # Tanzania
    "2800": "UG",  # Uganda
    "2840": "US",
}

# Phone country prefix -> ISO country code
PHONE_TO_COUNTRY = [
    ("+254", "KE"),
    ("+255", "TZ"),
    ("+256", "UG"),
    ("+1", "US"),
    ("+44", "GB"),
]

# Common city substring -> ISO country code (last-resort fallback)
CITY_TO_COUNTRY = [
    ("nairobi", "KE"),
    ("mombasa", "KE"),
    ("zanzibar", "TZ"),
    ("nungwi", "TZ"),
    ("dar es salaam", "TZ"),
    ("arusha", "TZ"),
    ("kampala", "UG"),
]


def derive_country_code(bu: Any) -> Optional[str]:
    """Derive a 2-letter country code, in order: target_country -> phone prefix -> city.

    Returns None when nothing resolves.
    """
    # 1. target_country (Google geo criterion id)
    tc = str(getattr(bu, "target_country", "") or "").strip()
    if tc in GEO_ID_TO_COUNTRY:
        return GEO_ID_TO_COUNTRY[tc]

    # 2. WhatsApp / phone prefix
    for field in ("owner_whatsapp_number", "phone"):
        phone = str(getattr(bu, field, "") or "")
        for prefix, code in PHONE_TO_COUNTRY:
            if prefix in phone:
                return code

    # 3. city
    city = str(getattr(bu, "city", "") or "").lower()
    for c, code in CITY_TO_COUNTRY:
        if c in city:
            return code
    return None


def check_readiness(bu: Any) -> Tuple[List[str], List[str]]:
    """Return (blockers, warnings) for a Business Unit.

    Hard requirements: coordinates + primary_type (falling back to
    google_category or industry). Missing country_code is a non-blocking
    warning when coordinates exist, and a blocker only when coordinates are
    missing (we would need it to geocode).
    """
    blockers: List[str] = []
    warnings: List[str] = []

    if getattr(bu, "latitude", None) is None or getattr(bu, "longitude", None) is None:
        blockers.append("coordinates")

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

    return blockers, warnings
