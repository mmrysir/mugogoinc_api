"""Coordinate provenance for Competitive Intelligence.

A coordinate is only usable as a CI anchor when it came from a trustworthy
source: a Google Business Profile, a Maps URL, or a human. City geocodes are
**not** trustworthy anchors (the user explicitly forbids deriving coordinates
from a city name), and unknown legacy values must be confirmed.

The provenance is persisted in ``business_units.metadata.coordinate_source``
so readiness, migration and the UI can reason about it.
"""

from __future__ import annotations

import json
from typing import Any, Optional, Tuple

TRUSTED_SOURCES = {"gbp", "map_url", "manual"}
UNTRUSTED_SOURCES = {"city_geocode", "unknown"}

# Approximate city centres used only to *detect* legacy city geocodes.
CITY_CENTERS = {
    "nairobi": (-1.2921, 36.8219),
    "mombasa": (-4.0435, 39.6682),
    "zanzibar city": (-6.1659, 39.2026),
    "stone town": (-6.1622, 39.1922),
    "nungwi": (-5.7281, 39.3100),
    "arusha": (-3.3869, 36.6830),
    "dar es salaam": (-6.7924, 39.2083),
    "kampala": (0.3476, 32.5825),
}

CITY_TOLERANCE_DEG = 0.02  # ~2.2 km
LEGACY_TOLERANCE_DEG = 0.0005  # ~55 m
GBP_TOLERANCE_DEG = 0.001  # ~110 m


def _as_dict(value: Any) -> dict:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except Exception:
            return {}
    return value if isinstance(value, dict) else {}


def _close(lat: float, lng: float, other: Tuple[float, float], tol: float) -> bool:
    return abs(float(lat) - float(other[0])) <= tol and abs(float(lng) - float(other[1])) <= tol


def stored_gbp_coords(bu: Any) -> Optional[Tuple[float, float]]:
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


def legacy_scope_coords(bu: Any) -> Optional[Tuple[float, float]]:
    dfm = _as_dict(getattr(bu, "digital_footprint_metrics", None))
    ci = _as_dict(dfm.get("competitive_intelligence"))
    scope = _as_dict(ci.get("scope_config"))
    center = scope.get("center_coords")
    if isinstance(center, (list, tuple)) and len(center) == 2:
        try:
            return float(center[0]), float(center[1])
        except (TypeError, ValueError):
            return None
    return None


def classify_coordinate_source(bu: Any) -> str:
    """Return the provenance of the BU's current coordinates.

    One of ``missing``, ``gbp``, ``map_url``, ``manual``, ``city_geocode``,
    ``unknown``. An already-recorded trusted source is kept as-is.
    """
    lat = getattr(bu, "latitude", None)
    lng = getattr(bu, "longitude", None)
    if lat is None or lng is None:
        return "missing"

    meta = _as_dict(getattr(bu, "extra_metadata", None))
    recorded = meta.get("coordinate_source")
    if recorded in TRUSTED_SOURCES:
        return recorded

    gbp = stored_gbp_coords(bu)
    if gbp and _close(lat, lng, gbp, GBP_TOLERANCE_DEG):
        return "gbp"

    try:
        from app.services.places import extract_coords_from_maps_url

        url_coords = extract_coords_from_maps_url(getattr(bu, "google_business_map_url", None))
    except Exception:
        url_coords = None
    if url_coords and _close(lat, lng, url_coords, GBP_TOLERANCE_DEG):
        return "map_url"

    legacy = legacy_scope_coords(bu)
    if legacy and _close(lat, lng, legacy, LEGACY_TOLERANCE_DEG):
        return "city_geocode"

    for _name, center in CITY_CENTERS.items():
        if _close(lat, lng, center, CITY_TOLERANCE_DEG):
            return "city_geocode"

    return "unknown"


def get_coordinate_source(bu: Any) -> str:
    return classify_coordinate_source(bu)


def coordinates_trusted(bu: Any) -> bool:
    lat = getattr(bu, "latitude", None)
    lng = getattr(bu, "longitude", None)
    if lat is None or lng is None:
        return False
    return classify_coordinate_source(bu) in TRUSTED_SOURCES


def coordinate_provenance_update(
    bu: Any, updates: dict, confirm: bool = False
) -> Optional[dict]:
    """Return the metadata changes a profile save should apply, or ``None``.

    Provenance is promoted to ``manual`` only when the submitted coordinates
    actually change or the caller explicitly confirms them (the
    "I verified these coordinates on Google Maps" checkbox). Re-saving the
    pre-filled provisional values must not turn a city geocode into a trusted
    anchor.
    """
    submitted = "latitude" in updates or "longitude" in updates
    if not submitted and not confirm:
        return None

    old_lat = getattr(bu, "latitude", None)
    old_lng = getattr(bu, "longitude", None)
    new_lat = updates.get("latitude", old_lat)
    new_lng = updates.get("longitude", old_lng)

    if new_lat is None or new_lng is None:
        return {"coordinate_source": None, "ci_geocode_pending": True}

    try:
        changed = (
            old_lat is None
            or old_lng is None
            or float(new_lat) != float(old_lat)
            or float(new_lng) != float(old_lng)
        )
    except (TypeError, ValueError):
        changed = True

    if changed or confirm:
        return {"coordinate_source": "manual", "ci_geocode_pending": False}
    return None


def apply_coordinate_provenance(
    bu: Any, updates: dict, confirm: bool = False
) -> bool:
    """Apply :func:`coordinate_provenance_update` to ``bu.extra_metadata``.

    The JSON dict is reassigned so SQLAlchemy marks the column dirty. Returns
    True when metadata was changed.
    """
    changes = coordinate_provenance_update(bu, updates, confirm)
    if changes is None:
        return False
    meta = dict(getattr(bu, "extra_metadata", None) or {})
    source = changes.pop("coordinate_source", None)
    if source is None:
        meta.pop("coordinate_source", None)
    else:
        meta["coordinate_source"] = source
    meta.update(changes)
    bu.extra_metadata = meta
    return True
