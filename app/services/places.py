from __future__ import annotations

import logging
import os
import re
from typing import Any, Dict, Optional
from urllib.parse import parse_qs, urlparse, unquote

import httpx

from app.core.config import settings

logger = logging.getLogger("mugogo.places")


def extract_cid_from_maps_url(maps_url: Optional[str]) -> Optional[str]:
    """Advanced specific CID extractor.

    Targets the exact Google Maps business identifier container pattern
    (0x...:0x[HEX_CID]) to capture the unique business identifier rather than
    map coordinates or zoom levels. Falls back to an explicit ?cid= param.
    """
    if not maps_url:
        return None

    # 1. Target the precise Google Maps business identifier (12-18 hex chars)
    match = re.search(r"0x[a-fA-F0-9]+:0x([a-fA-F0-9]{12,18})", maps_url)
    if match:
        try:
            hex_str = match.group(1)
            decimal_cid = str(int(hex_str, 16))
            logger.info("[PLACES_API] Resolved specific hex CID -> Decimal: %s", decimal_cid)
            return decimal_cid
        except ValueError:
            pass

    # 2. Fallback to strict query parameter check (?cid= with 15-22 digits)
    cid_match = re.search(r"[?&]cid=([0-9]{15,22})", maps_url)
    if cid_match:
        logger.info("[PLACES_API] Resolved explicit URL cid parameter: %s", cid_match.group(1))
        return cid_match.group(1)

    logger.info("[PLACES_API] Could not find a specific business CID pattern in the provided URL.")
    return None


def extract_place_id_from_url(url: str) -> Optional[str]:
    """Extract an embedded ChIJ... Place ID from a Google Maps URL."""
    if not url:
        return None
    match = re.search(r"(ChI[a-zA-Z0-9_-]{20,})", url)
    if match:
        return match.group(1)
    return None


def extract_query_from_maps_url(url: str) -> Optional[str]:
    """Extract a human-readable business name from a Google Maps URL path."""
    if not url:
        return None
    match = re.search(r"/maps/place/([^/@]+)", url)
    if not match:
        return None
    raw_slug = match.group(1)
    return unquote(raw_slug.replace("+", " ")).strip() or None


def extract_coords_from_maps_url(url: str) -> Optional[tuple[float, float]]:
    """Extract (latitude, longitude) from a Google Maps URL.

    Handles the ``@lat,lng`` segment and the ``!3d<lat>!4d<lng>`` parameter pair.
    """
    if not url:
        return None
    # @lat,lng
    match = re.search(r"@(-?\d+\.\d+),(-?\d+\.\d+)", url)
    if match:
        try:
            return float(match.group(1)), float(match.group(2))
        except ValueError:
            pass
    # !3d<lat>!4d<lng>
    match = re.search(r"!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)", url)
    if match:
        try:
            return float(match.group(1)), float(match.group(2))
        except ValueError:
            pass
    return None


async def resolve_map_short_link(url: str) -> Optional[str]:
    """Resolve a Google Maps short link via plain HTTP redirect (no Places API)."""
    if not url or ("goo.gl" not in url and "maps.app.goo.gl" not in url):
        return url
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=15.0) as client:
            resp = await client.get(
                url,
                headers={"User-Agent": "Mozilla/5.0 (compatible; MugogoCI/1.0)"},
            )
            return str(resp.url)
    except Exception as e:
        logger.warning("[PLACES_API] short-link resolve failed for %s: %s", url, e)
        return None


async def extract_coords_from_map_url_or_redirect(url: Optional[str]) -> Optional[tuple[float, float]]:
    """Extract coordinates from a Maps URL, resolving short links via HTTP redirect."""
    if not url:
        return None
    coords = extract_coords_from_maps_url(url)
    if coords:
        return coords
    if "goo.gl" in url or "maps.app.goo.gl" in url:
        final = await resolve_map_short_link(url)
        if final and final != url:
            return extract_coords_from_maps_url(final)
    return None


def _api_key() -> Optional[str]:
    return (
        (getattr(settings, "google_places_api_key", None) or "").strip()
        or (getattr(settings, "google_cloud_api_key", "") or "").strip()
        or os.getenv("GOOGLE_PLACES_API_KEY", "").strip()
        or os.getenv("GOOGLE_MAPS_API_KEY", "").strip()
        or None
    )


async def fetch_place_details_from_url(url: str) -> Optional[Dict[str, Any]]:
    """Resolve business details from a full Google Maps URL using the modern
    Places API (New) Text Search endpoint. Returns a normalized dict.
    """
    query = extract_query_from_maps_url(url)
    if not query:
        logger.info("[PLACES_API] Could not extract business name from URL")
        return None

    api_key = _api_key()
    if not api_key:
        logger.warning("[PLACES_API] No Google API key configured.")
        return None

    logger.info("[PLACES_API] Searching modern Places API for query: %s", query)
    async with httpx.AsyncClient(timeout=15.0) as client:
        search_url = "https://places.googleapis.com/v1/places:searchText"
        headers = {
            "Content-Type": "application/json",
            "X-Goog-Api-Key": api_key,
            "X-Goog-FieldMask": "places.id,places.displayName,places.rating,places.userRatingCount,places.businessStatus,places.googleMapsUri,places.websiteUri",
        }
        payload: Dict[str, Any] = {"textQuery": query}
        coords = extract_coords_from_maps_url(url)
        if coords:
            payload["locationBias"] = {
                "circle": {
                    "center": {"latitude": coords[0], "longitude": coords[1]},
                    "radius": 5000.0,
                }
            }
        try:
            resp = await client.post(search_url, json=payload, headers=headers)
            logger.info(f"PLACES API RAW RESPONSE: {resp.status_code} - {resp.text[:500]}...")
            if resp.status_code != 200:
                logger.warning("[PLACES_API] Text Search failed: %d - %s", resp.status_code, resp.text[:200])
                return None
            places = resp.json().get("places", []) or []
            if not places:
                logger.info("[PLACES_API] No places found for query")
                return None
            place = places[0]
            return {
                "place_id": place.get("id"),
                "name": (place.get("displayName") or {}).get("text"),
                "rating": place.get("rating"),
                "review_count": place.get("userRatingCount"),
                "business_status": place.get("businessStatus"),
                "map_url": place.get("googleMapsUri"),
                "website": place.get("websiteUri"),
            }
        except Exception as e:
            logger.warning("[PLACES_API] Text Search error: %s", e)
            return None


async def resolve_and_persist_business_unit_gbp(bu: Any) -> Optional[Dict[str, Any]]:
    """Resolve GBP details for a business unit and persist them to the BU record.

    Respects locked/verified state: if the BU is verified, uses the verified
    place_id exclusively and does not overwrite it.
    """
    import json as _json

    # Check if verified
    metrics = bu.digital_footprint_metrics
    if isinstance(metrics, str):
        try:
            metrics = _json.loads(metrics)
        except Exception:
            metrics = {}
    if not isinstance(metrics, dict):
        metrics = {}
    gbp_meta = metrics.get("gbp") or {}
    is_verified = bool(gbp_meta.get("verified"))

    place_id = bu.google_business_place_id
    maps_url = bu.google_business_map_url

    place_data = await fetch_google_place_details(place_id=place_id, maps_url=maps_url)
    if not place_data:
        return None

    # Persist place_id if not verified and we got a new one
    if not is_verified and place_data.get("place_id"):
        bu.google_business_place_id = place_data["place_id"]
    if place_data.get("rating") is not None:
        bu.google_business_rating = place_data["rating"]
    if place_data.get("review_count") is not None:
        bu.google_business_review_count = place_data["review_count"]
    if place_data.get("map_url"):
        bu.google_business_map_url = place_data["map_url"]

    return place_data


async def fetch_google_place_details(
    cid: Optional[str] = None,
    place_id: Optional[str] = None,
    maps_url: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Unified hybrid resolver with strict priority:

    1. place_id           -> modern Place Details API (Places API New)
    2. maps_url + ChIJ...  -> modern Place Details API
    3. maps_url + text     -> modern Text Search (Places API New)
    4. cid (direct/URL)    -> legacy Place Details (best-effort)
    """
    resolved_place_id = (place_id or "").strip() or None

    # Priority 2: extract embedded ChIJ... from maps_url
    if not resolved_place_id and maps_url:
        resolved_place_id = extract_place_id_from_url(maps_url)

    # Priority 3: text search using the business-name slug from the Maps URL
    if not resolved_place_id and maps_url:
        details = await fetch_place_details_from_url(maps_url)
        if details and details.get("place_id"):
            resolved_place_id = details["place_id"]

    # Collect cid from direct param or maps_url
    resolved_cid = (cid or "").strip() or None
    if not resolved_place_id and maps_url and not resolved_cid:
        resolved_cid = extract_cid_from_maps_url(maps_url)

    api_key = _api_key()
    if not api_key:
        logger.warning("[PLACES_API] No Google API key configured.")
        return None

    # Priority 1 & 2 & 3: Modern Place ID Lookup (Places API New)
    if resolved_place_id:
        async with httpx.AsyncClient(timeout=10.0) as client:
            url = f"https://places.googleapis.com/v1/places/{resolved_place_id}"
            headers = {
                "X-Goog-Api-Key": api_key,
                "X-Goog-FieldMask": "id,displayName,rating,userRatingCount,businessStatus,googleMapsUri,location",
            }
            try:
                resp = await client.get(url, headers=headers)
                logger.info(f"PLACES API RAW RESPONSE: {resp.status_code} - {resp.text[:500]}...")
                if resp.status_code == 200:
                    data = resp.json()
                    display_name = data.get("displayName", {})
                    name_str = display_name.get("text") if isinstance(display_name, dict) else None
                    loc = data.get("location", {}) or {}
                    # Validate that we received a valid business name
                    if name_str:
                        return {
                            "place_id": resolved_place_id,
                            "name": name_str,
                            "rating": data.get("rating"),
                            "review_count": data.get("userRatingCount"),
                            "business_status": data.get("businessStatus"),
                            "map_url": data.get("googleMapsUri"),
                            "latitude": loc.get("latitude"),
                            "longitude": loc.get("longitude"),
                        }
                    logger.warning("[PLACES_API] Place Details returned no business name for %s", resolved_place_id)
                else:
                    logger.warning("[PLACES_API] Place Details returned %d: %s", resp.status_code, resp.text[:200])
            except Exception as e:
                logger.warning("[PLACES_API] Place Details error: %s", e)

    # Priority 4: Legacy CID Lookup (best-effort, may return REQUEST_DENIED)
    if resolved_cid:
        async with httpx.AsyncClient(timeout=10.0) as client:
            url_legacy = f"https://maps.googleapis.com/maps/api/place/details/json?cid={resolved_cid}&key={api_key}"
            try:
                resp_legacy = await client.get(url_legacy)
                if resp_legacy.status_code == 200:
                    legacy_data = resp_legacy.json()
                    if legacy_data.get("status") == "OK":
                        result = legacy_data.get("result", {}) or {}
                        # Validate that we received a valid business name
                        if result.get("name"):
                            return {
                                "place_id": result.get("place_id") or resolved_place_id,
                                "name": result.get("name"),
                                "rating": result.get("rating"),
                                "review_count": result.get("user_ratings_total"),
                                "business_status": result.get("business_status"),
                                "map_url": result.get("url"),
                            }
                        logger.warning("[PLACES_API] Legacy CID %s returned no business name", resolved_cid)
                    else:
                        logger.warning("[PLACES_API] Legacy returned status: %s for CID: %s", legacy_data.get("status"), resolved_cid)
            except Exception as e:
                logger.error("[PLACES_API] Legacy error: %s", e)

    return None

async def search_places_near(
    lat: float,
    lng: float,
    query: str,
    radius_m: float = 150.0,
    api_key: Optional[str] = None,
) -> list[dict]:
    """Search Places (New) around a trusted anchor and return normalized rows.

    Used only by the conservative auto-bind job. It never guesses: the caller
    still enforces the distance and name-match thresholds.
    """
    text = (query or "").strip()
    if not text:
        return []
    key = (api_key or _api_key() or "").strip()
    if not key:
        return []

    url = "https://places.googleapis.com/v1/places:searchText"
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": key,
        "X-Goog-FieldMask": (
            "places.id,places.displayName,places.location,places.rating,"
            "places.userRatingCount,places.googleMapsUri,places.formattedAddress"
        ),
    }
    payload: Dict[str, Any] = {
        "textQuery": text,
        "maxResultCount": 10,
        "locationRestriction": {
            "circle": {
                "center": {"latitude": float(lat), "longitude": float(lng)},
                "radius": float(max(radius_m, 1.0)),
            }
        },
    }
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=payload, headers=headers)
            if resp.status_code != 200:
                logger.warning(
                    "[PLACES_API] Nearby text search failed: %d - %s",
                    resp.status_code,
                    resp.text[:200],
                )
                return []
            places = resp.json().get("places", []) or []
    except Exception as exc:
        logger.warning("[PLACES_API] Nearby text search error: %s", exc)
        return []

    results: list[dict] = []
    for place in places:
        location = place.get("location") or {}
        results.append(
            {
                "place_id": place.get("id"),
                "name": (place.get("displayName") or {}).get("text"),
                "latitude": location.get("latitude"),
                "longitude": location.get("longitude"),
                "rating": place.get("rating"),
                "review_count": place.get("userRatingCount"),
                "map_url": place.get("googleMapsUri"),
                "address": place.get("formattedAddress"),
            }
        )
    return results


async def geocode_city_anchor(city: str) -> tuple[float, float] | None:
    """Resolve a city name to lat/lng via Google Places Text Search."""
    if not city:
        return None
    api_key = _api_key()
    if not api_key:
        return None
    url = "https://places.googleapis.com/v1/places:searchText"
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": api_key,
        "X-Goog-FieldMask": "places.location",
    }
    async with httpx.AsyncClient(timeout=15.0) as client:
        try:
            resp = await client.post(url, json={"textQuery": city, "maxResultCount": 1}, headers=headers)
            if resp.status_code == 200:
                places = resp.json().get("places", [])
                if places and "location" in places[0]:
                    loc = places[0]["location"]
                    return float(loc["latitude"]), float(loc["longitude"])
        except Exception as e:
            logger.warning("[PLACES_API] geocode failed for %s: %s", city, e)
    return None
