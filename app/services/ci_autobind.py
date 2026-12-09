"""Conservative Google Place ID auto-binding.

A wrong Place ID is worse than no Place ID: the Waridi/visiondrill incident
happened because one BU inherited another's profile and therefore its
coordinates, rating and reviews. This module only binds when *both* conditions
hold:

* the Places result is within 150 m of the BU's **trusted** coordinates, and
* the result name matches the BU name closely.

Anything else is recorded as ``needs_review`` (or ``conflict``) and left
unbound. The database's partial unique index is the final guard.
"""

from __future__ import annotations

import logging
import re
from difflib import SequenceMatcher
from typing import Any, Awaitable, Callable, Dict, List, Optional

from app.services.ci_coordinates import coordinates_trusted
from app.services.ci_integrity import find_gbp_conflict
from app.services.places import search_places_near

logger = logging.getLogger("mugogo.ci_autobind")

MAX_DISTANCE_M = 150.0

# Legal/structural suffixes that should not affect a name comparison.
_NAME_NOISE = {
    "ltd",
    "limited",
    "inc",
    "llc",
    "plc",
    "co",
    "company",
    "gmbh",
    "sarl",
    "sa",
    "bv",
    "pte",
    "main",
    "the",
}


def normalize_name(value: Optional[str]) -> str:
    text = (value or "").lower()
    text = re.sub(r"[^a-z0-9]+", " ", text)
    tokens = [token for token in text.split() if token and token not in _NAME_NOISE]
    return " ".join(tokens)


def name_matches(left: Optional[str], right: Optional[str]) -> bool:
    """Return True only for a close name match (conservative)."""
    a = normalize_name(left)
    b = normalize_name(right)
    if not a or not b:
        return False
    if a == b:
        return True

    ratio = SequenceMatcher(None, a, b).ratio()
    if ratio >= 0.85:
        return True

    a_tokens = set(a.split())
    b_tokens = set(b.split())
    if a_tokens and b_tokens:
        overlap = len(a_tokens & b_tokens) / min(len(a_tokens), len(b_tokens))
        if overlap >= 0.8 and ratio >= 0.65:
            return True
    return False


def _record(bu: Any, result: Dict[str, Any]) -> Dict[str, Any]:
    meta = dict(getattr(bu, "extra_metadata", None) or {})
    meta["place_id_binding"] = result
    bu.extra_metadata = meta
    return result


SearchFn = Callable[..., Awaitable[List[Dict[str, Any]]]]


async def autobind_place_id(
    db: Any,
    bu: Any,
    *,
    search: Optional[SearchFn] = None,
    max_distance_m: float = MAX_DISTANCE_M,
    api_key: Optional[str] = None,
) -> Dict[str, Any]:
    """Try to bind a Place ID for ``bu``; never guesses.

    Returns a small status dict and records it under
    ``metadata.place_id_binding``. The caller commits the session.
    """
    from app.services.competitors import haversine_meters

    if (getattr(bu, "google_business_place_id", None) or "").strip():
        return {"status": "already_bound", "place_id": bu.google_business_place_id}

    if not coordinates_trusted(bu):
        return {"status": "untrusted"}

    name = (getattr(bu, "name", None) or "").strip()
    if not name:
        return _record(bu, {"status": "needs_review", "reason": "missing_name"})

    lat = float(bu.latitude)
    lng = float(bu.longitude)
    search_fn = search or search_places_near
    try:
        results = await search_fn(lat, lng, name, api_key=api_key)
    except TypeError:
        # Test doubles / older callables may not accept the keyword.
        results = await search_fn(lat, lng, name)

    results = results or []
    candidates: List[tuple[float, Dict[str, Any]]] = []
    for result in results:
        r_lat = result.get("latitude")
        r_lng = result.get("longitude")
        if r_lat is None or r_lng is None:
            continue
        try:
            distance = haversine_meters(lat, lng, float(r_lat), float(r_lng))
        except (TypeError, ValueError):
            continue
        if distance <= max_distance_m and name_matches(name, result.get("name")):
            candidates.append((distance, result))

    candidates.sort(key=lambda item: item[0])

    if not candidates:
        return _record(
            bu,
            {
                "status": "needs_review",
                "reason": "no_close_match",
                "results_considered": len(results),
                "max_distance_m": max_distance_m,
            },
        )

    distance, best = candidates[0]
    place_id = (best.get("place_id") or "").strip()
    if not place_id:
        return _record(
            bu,
            {"status": "needs_review", "reason": "missing_place_id"},
        )

    other = await find_gbp_conflict(
        db, place_id, exclude_bu_id=getattr(bu, "id", None)
    )
    if other is not None:
        return _record(
            bu,
            {
                "status": "conflict",
                "place_id": place_id,
                "conflicting_business_unit_id": getattr(other, "id", None),
                "conflicting_business_unit_name": getattr(other, "name", None),
            },
        )

    bu.google_business_place_id = place_id
    if best.get("map_url"):
        bu.google_business_map_url = best["map_url"]
    if best.get("rating") is not None:
        bu.google_business_rating = best["rating"]
    if best.get("review_count") is not None:
        bu.google_business_review_count = best["review_count"]

    return _record(
        bu,
        {
            "status": "bound",
            "place_id": place_id,
            "distance_m": distance,
            "matched_name": best.get("name"),
        },
    )
