"""Dynamic local competitor benchmarking via Google Places API (New)."""

from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import httpx

from app.core.config import settings
from app.services.ci_errors import CIError, CIErrorCode
from app.services.semantic_nlp import analyze_review_corpus

logger = logging.getLogger("mugogo.competitors")

PLACES_TEXT_SEARCH_URL = "https://places.googleapis.com/v1/places:searchText"
PLACES_NEARBY_URL = "https://places.googleapis.com/v1/places:searchNearby"

DISCOVERY_MASK = (
    "places.id,places.displayName,places.formattedAddress,places.location,"
    "places.primaryType,places.rating,places.userRatingCount,places.websiteUri"
)

# Map human-readable / legacy categories to official Google Place Types
PLACE_TYPE_MAPPING = {
    "day spa": "spa",
    "wellness spa": "spa",
    "spa": "spa",
    "wellness center": "spa",
    "massage therapist": "spa",
    "tour operator": "travel_agency",
    "tour agency": "travel_agency",
    "travel agency": "travel_agency",
    "safari company": "travel_agency",
    "safari lodge": "lodging",
    "restaurant": "restaurant",
    "cafe": "cafe",
    "hotel": "lodging",
    "resort": "resort",
    "digital marketing agency": "marketing_consultant",
    "software company": "software_company",
    "real estate agency": "real_estate_agency",
    "accounting firm": "accounting",
    "law firm": "lawyer",
    "dental clinic": "dentist",
}


def normalize_place_type(raw: str | None) -> str | None:
    if not raw:
        return None
    key = raw.strip().lower()
    return PLACE_TYPE_MAPPING.get(key, key)

class PlacesUpstreamError(CIError):
    """Backwards-compatible alias for Google Places upstream failures.

    New call sites should raise ``CIError`` with a typed ``CIErrorCode`` directly.
    """
    def __init__(self, detail: str = ""):
        super().__init__(CIErrorCode.API_ERROR, detail)


CACHE_TTL_DAYS = 7
GOOGLE_PLACES_MAX_RADIUS_M = 50_000.0  # Google Places API (New) hard ceiling
GOOGLE_PLACES_MAX_RESULTS = 20


def is_cache_valid(
    cached_snapshot: Optional[Dict[str, Any]],
    requested_radius_km: float,
    requested_rivals: int,
) -> bool:
    """Return True if cached snapshot is under the 7-day TTL AND params match."""
    if not cached_snapshot or not cached_snapshot.get("last_fetched_at"):
        return False
    try:
        last_fetched = datetime.fromisoformat(str(cached_snapshot["last_fetched_at"]).replace("Z", "+00:00"))
    except ValueError:
        return False
    if last_fetched.tzinfo is None:
        last_fetched = last_fetched.replace(tzinfo=timezone.utc)
    is_fresh = (datetime.now(timezone.utc) - last_fetched) < timedelta(days=CACHE_TTL_DAYS)
    cached_params = cached_snapshot.get("search_params") or {}
    params_match = (
        float(cached_params.get("radius_km") or 0) == float(requested_radius_km)
        and int(cached_params.get("rivals_count") or 0) == int(requested_rivals)
    )
    return bool(is_fresh and params_match)


def haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> int:
    R = 6371000
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return int(2 * R * math.atan2(math.sqrt(a), math.sqrt(1 - a)))


async def fetch_scoped_competitors(
    lat: Optional[float] = None,
    lng: Optional[float] = None,
    radius_meters: int = 10000,
    limit: int = 5,
    included_types: List[str] = None,
    city: str = "",
    query: Optional[str] = None,
    exclude_place_id: str | None = None,
) -> List[Dict[str, Any]]:
    """Fetch scoped competitors using Places API (New) searchNearby."""
    if included_types is None:
        included_types = []

    api_key = (settings.google_places_api_key or settings.google_cloud_api_key or "").strip()
    if not api_key:
        raise CIError(
            CIErrorCode.API_ERROR,
            "Google Places API key is not configured (set GOOGLE_PLACES_API_KEY or GOOGLE_CLOUD_API_KEY).",
        )

    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": api_key,
        "X-Goog-FieldMask": (
            "places.id,places.displayName,places.formattedAddress,"
            "places.location,places.rating,places.userRatingCount,"
            "places.websiteUri,places.reviews"
        ),
    }

    # Build text query: prefer explicit normalized query, else derive from industry + city
    if query and query.strip():
        query_text = query.strip()
    else:
        industry = included_types[0] if included_types else "business"
        query_text = f"{industry} in {city}".strip() if city else industry

    payload: Dict[str, Any] = {
        "textQuery": query_text,
        "maxResultCount": min(max(limit + 1, 1), 20),
    }
    if lat is not None and lng is not None:
        payload["locationBias"] = {
            "circle": {
                "center": {"latitude": lat, "longitude": lng},
                "radius": float(min(max(radius_meters, 1000), 50000)),
            }
        }

    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(PLACES_TEXT_SEARCH_URL, json=payload, headers=headers)
        logger.info(f"PLACES API RAW RESPONSE: {resp.status_code} - {resp.text[:500]}...")
        if resp.status_code == 429:
            raise CIError(CIErrorCode.QUOTA_EXCEEDED, resp.text[:200])
        if resp.status_code >= 400:
            raise CIError(CIErrorCode.API_ERROR, f"{resp.status_code} {resp.text[:200]}")
        places = resp.json().get("places", [])

    if not places:
        raise CIError(CIErrorCode.ZERO_RESULTS, "No places returned for the given query and radius.")

    raw: List[Dict[str, Any]] = []
    for p in places:
        pid = p.get("id")
        if exclude_place_id and pid == exclude_place_id:
            continue
        raw.append(p)
        if len(raw) >= limit:
            break
    return raw


async def discover_competitors(
    lat: float | None,
    lng: float | None,
    radius_meters: int,
    primary_type: Optional[str],
    ci_keyword: Optional[str],
    exclude_place_id: Optional[str],
    api_key: str,
) -> List[Dict[str, Any]]:
    """Discover competitors via Nearby Search (New) or Text Search, with haversine post-filter."""
    radius_m = float(min(max(radius_meters, 1000), 50000))

    if lat is None or lng is None:
        raise CIError(CIErrorCode.NOT_READY, "Missing coordinates; cannot anchor search.")

    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": api_key,
        "X-Goog-FieldMask": DISCOVERY_MASK,
    }

    async with httpx.AsyncClient(timeout=30.0) as client:
        text_query = (ci_keyword or "").strip() or (primary_type or "").strip()
        if text_query and (ci_keyword or not primary_type):
            # Text Search (biases by location)
            body = {
                "textQuery": text_query,
                "maxResultCount": 20,
                "locationBias": {
                    "circle": {"center": {"latitude": lat, "longitude": lng}, "radius": radius_m}
                },
            }
            url = PLACES_TEXT_SEARCH_URL
        else:
            body = {
                "includedTypes": [normalize_place_type(primary_type)] if primary_type else [],
                "maxResultCount": 20,
                "rankPreference": "DISTANCE",
                "locationRestriction": {
                    "circle": {"center": {"latitude": lat, "longitude": lng}, "radius": radius_m}
                },
            }
            url = PLACES_NEARBY_URL

        resp = await client.post(url, json=body, headers=headers)
        if resp.status_code == 429:
            raise CIError(CIErrorCode.QUOTA_EXCEEDED, resp.text[:200])
        if resp.status_code >= 400:
            raise CIError(CIErrorCode.API_ERROR, f"{resp.status_code} {resp.text[:200]}")
        places = resp.json().get("places", [])

    if not places:
        raise CIError(CIErrorCode.ZERO_RESULTS, "No competitors found in the selected radius and category.")

    # Post-filter by haversine distance for Text Search (bias only) and dedupe
    result: List[Dict[str, Any]] = []
    seen: set = set()
    for p in places:
        pid = p.get("id")
        if exclude_place_id and pid == exclude_place_id:
            continue
        if pid in seen:
            continue
        loc = p.get("location", {}) or {}
        if loc.get("latitude") is not None and loc.get("longitude") is not None:
            dist = haversine_meters(lat, lng, loc["latitude"], loc["longitude"])
            if dist > radius_meters:
                continue
            p["_distance_m"] = dist
        seen.add(pid)
        result.append(p)
    return result


def build_google_places_query(business_unit: Any, payload_query: Optional[str] = None) -> str:
    """Normalize internal categories into a high-yield Google Places search phrase."""
    # 1. Use incoming payload query if explicitly provided
    if payload_query and payload_query.strip():
        return payload_query.strip()

    # 2. Check stored default search query
    stored_query = getattr(business_unit, "default_search_query", None)
    if stored_query and str(stored_query).strip():
        return str(stored_query).strip()

    # 3. Normalize category/industry/name into a Google-friendly search phrase
    raw_cat = (
        getattr(business_unit, "google_category", None)
        or getattr(business_unit, "industry", None)
        or getattr(business_unit, "category", None)
        or getattr(business_unit, "name", "local business")
    )
    base_term = str(raw_cat).split("-")[0].strip().lower()

    if "tour" in base_term or "safari" in base_term or "travel" in base_term:
        search_phrase = "tour operator"
    elif "spa" in base_term or "massage" in base_term or "wellness" in base_term:
        search_phrase = "spa wellness"
    elif "restaurant" in base_term or "bantu" in base_term or "cafe" in base_term or "café" in base_term:
        search_phrase = "restaurant dining"
    else:
        search_phrase = base_term

    # Append regional anchor only when explicitly configured (never a hardcoded fallback)
    region = getattr(business_unit, "city", None) or getattr(business_unit, "location_name", None)
    if region:
        return f"{search_phrase} in {region}"
    return search_phrase


def _letter_grade(score: int) -> str:
    if score >= 90:
        return "A"
    if score >= 80:
        return "B"
    if score >= 70:
        return "C"
    if score >= 60:
        return "D"
    return "F"


def _market_rank(client_rating: float, rival_ratings: List[float]) -> int:
    all_ratings = sorted(rival_ratings + [client_rating], reverse=True)
    return sum(1 for r in all_ratings if r > client_rating) + 1


def build_competitive_intelligence_payload(
    business_unit: Any,
    raw_places: List[Dict[str, Any]],
    radius_meters: float,
    limit: int,
    llm_swot: Optional[Dict[str, List[str]]] = None,
) -> Dict[str, Any]:
    """Build a complete, deterministic competitive intelligence payload.

    Never returns None/NaN for the core metrics — falls back to deterministic
    defaults when data is sparse or the client's own place can't be matched.
    """
    # 1. Resolve Client Rating (fallback to stored BU rating if place match isn't in results)
    client_rating = float(
        getattr(business_unit, "google_rating", None)
        or getattr(business_unit, "google_business_rating", None)
        or 0.0
    )
    client_place_id = (
        getattr(business_unit, "google_place_id", None)
        or getattr(business_unit, "google_business_place_id", None)
    )

    competitors: List[Dict[str, Any]] = []
    negative_reviews_pool: List[Dict[str, Any]] = []
    ratings: List[float] = []

    for place in raw_places:
        pid = place.get("id")
        rating = float(place.get("rating") or 0.0)
        review_count = int(place.get("userRatingCount") or 0)
        name = (place.get("displayName") or {}).get("text", "Unknown Competitor")

        # If the client's own business appears in Places results, sync its live rating and skip as rival
        if client_place_id and pid == client_place_id:
            if rating > 0:
                client_rating = rating
            continue

        if len(competitors) >= limit:
            continue

        if rating > 0:
            ratings.append(rating)

        # Extract negative/neutral reviews (<= 3 stars) for NLP pitch wedges
        low_rated: List[Dict[str, Any]] = []
        for rev in place.get("reviews", []) or []:
            rev_rating = rev.get("rating", 5)
            rev_text = (rev.get("text") or {}).get("text", "").strip()
            if rev_rating <= 3 and rev_text:
                entry = {
                    "competitor_name": name,
                    "rating": rev_rating,
                    "text": rev_text,
                }
                low_rated.append(
                    {
                        "rating": rev_rating,
                        "text": rev_text,
                        "publishTime": rev.get("publishTime"),
                    }
                )
                negative_reviews_pool.append(entry)

        competitors.append(
            {
                "place_id": pid,
                "name": name,
                "address": place.get("formattedAddress", "") or "",
                "rating": rating,
                "reviews_count": review_count,
                "location": place.get("location", {}) or {},
                "distance_m": place.get("_distance_m"),
                "website_uri": place.get("websiteUri"),
                "social_links": place.get("social_links", {}) or {},
                "low_rated_reviews": low_rated,
            }
        )

    # 2. Deterministic Metric Calculations (Never return None/NaN)
    market_avg_rating = round(sum(ratings) / len(ratings), 2) if ratings else 0.0
    sentiment_delta = round(client_rating - market_avg_rating, 2) if client_rating > 0 else 0.0

    base_score = (client_rating / 5.0) * 70.0 if client_rating > 0 else 40.0
    delta_bonus = max(-20.0, min(30.0, sentiment_delta * 15.0))
    pillar_grade = int(round(max(0.0, min(100.0, base_score + delta_bonus))))

    # 3. Ensure Advantages & Vulnerabilities always populate
    advantages = (llm_swot or {}).get("competitor_advantages") or []
    vulnerabilities = (llm_swot or {}).get("market_vulnerabilities") or []

    if not advantages:
        if competitors:
            top_rival = max(competitors, key=lambda x: (x["rating"], x["reviews_count"]))
            advantages = [
                f"{top_rival['name']} leads local volume with {top_rival['reviews_count']} reviews ({top_rival['rating']}★).",
                f"Average competitor rating across {len(competitors)} local rivals sits at {market_avg_rating}★.",
            ]
        else:
            advantages = [
                "No direct rivals detected in scope — prime opportunity to dominate local search unchallenged.",
                "Establish category authority before competitors enter this radius.",
            ]

    if not vulnerabilities:
        if negative_reviews_pool:
            vulnerabilities = [
                f"Service gap detected in {r['competitor_name']} ({r['rating']}★): \"{r['text'][:110]}...\""
                for r in negative_reviews_pool[:3]
            ]
        else:
            vulnerabilities = [
                "Low review response velocity among top local competitors creates an immediate trust wedge.",
                "Opportunity to capture long-tail local search queries where rivals lack dedicated landing pages.",
            ]

    return {
        "last_fetched_at": datetime.now(timezone.utc).isoformat(),
        "fetch_unavailable": len(competitors) == 0,
        "search_params": {
            "radius_km": (radius_meters or 0) / 1000.0,
            "rivals_count": limit,
        },
        "pillar_grade": pillar_grade,
        "client_rating": client_rating,
        "market_avg_rating": market_avg_rating,
        "sentiment_delta": sentiment_delta,
        "competitor_advantages": advantages,
        "market_vulnerabilities": vulnerabilities,
        "competitors": competitors,
        "negative_reviews_pool": negative_reviews_pool,
    }


def build_advantage_matrix(client_bu: Any, competitors: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Structured advantage matrix comparing client vs. market."""
    if not competitors:
        return []

    avg_rating = sum(c.get("rating", 0) or 0 for c in competitors) / len(competitors)
    avg_reviews = sum(c.get("reviews_count", 0) or 0 for c in competitors) / len(competitors)
    client_rating = float(getattr(client_bu, "google_business_rating", None) or getattr(client_bu, "google_rating", None) or 0.0)
    client_reviews = int(getattr(client_bu, "google_business_review_count", None) or getattr(client_bu, "google_review_count", None) or 0)

    social_active_rivals = sum(1 for c in competitors if len(c.get("social_links", {}) or {}) >= 2)
    client_socials = len([v for v in (getattr(client_bu, "social_profiles", None) or {}).values() if v]) if isinstance(getattr(client_bu, "social_profiles", None), dict) else 0

    return [
        {
            "dimension": "Reputation & Rating",
            "client_value": f"{client_rating:.1f} ★",
            "market_benchmark": f"{avg_rating:.1f} ★",
            "status": "leading" if client_rating >= avg_rating else "trailing",
            "pitch_wedge": "Leverage higher star rating in ad copy" if client_rating >= avg_rating else "Launch automated post-service review campaign",
        },
        {
            "dimension": "Review Volume & Velocity",
            "client_value": f"{client_reviews} reviews",
            "market_benchmark": f"{int(avg_reviews)} avg reviews",
            "status": "leading" if client_reviews >= avg_reviews else "trailing",
            "pitch_wedge": "Dominate local pack social proof" if client_reviews >= avg_reviews else f"Close {max(int(avg_reviews - client_reviews), 10)}-review gap via SMS/WhatsApp follow-ups",
        },
        {
            "dimension": "Omnichannel Social Presence",
            "client_value": f"{client_socials}/5 channels",
            "market_benchmark": f"{social_active_rivals}/{len(competitors)} rivals active",
            "status": "leading" if client_socials >= 2 else "trailing",
            "pitch_wedge": "Cross-promote GBP posts to social channels" if client_socials >= 2 else "Claim and link Instagram/Facebook profiles to boost brand entity signals",
        },
    ]


async def _ci_core(
    bu: Any,
    radius_meters: Optional[int] = None,
    limit: Optional[int] = None,
    search_query: Optional[str] = None,
) -> dict:
    """Run competitor fetch + NLP + pillar rollup for a business unit.

    Returns the updated digital_footprint_metrics snapshot fragment.
    """
    import json as _json

    # Resolve lat/lng
    lat = getattr(bu, "latitude", None)
    lng = getattr(bu, "longitude", None)
    if lat is None or lng is None:
        # Try to get from place details
        from app.services.places import fetch_google_place_details

        place_data = await fetch_google_place_details(
            place_id=getattr(bu, "google_business_place_id", None),
            maps_url=getattr(bu, "google_business_map_url", None),
        )
        if place_data and place_data.get("map_url"):
            # We don't have lat/lng from place details in the normalized shape;
            # fall back to text search with city
            pass

    radius = radius_meters if radius_meters is not None else (getattr(bu, "search_radius_meters", 10000) or 10000)
    limit = limit if limit is not None else (getattr(bu, "competitor_limit", 5) or 5)
    industry = getattr(bu, "industry", "business") or "business"
    city = getattr(bu, "city", "") or ""

    # If no lat/lng, use text search fallback (existing competitors.py logic)
    # Try to resolve lat/lng from place details if not stored
    if lat is None or lng is None:
        place_id = getattr(bu, "google_business_place_id", None)
        if place_id:
            try:
                from app.services.places import fetch_google_place_details

                pd = await fetch_google_place_details(place_id=place_id)
                if pd:
                    lat = pd.get("latitude")
                    lng = pd.get("longitude")
                    if lat is not None:
                        bu.latitude = lat
                    if lng is not None:
                        bu.longitude = lng
            except Exception:
                pass

    normalized_query = build_google_places_query(bu, search_query)

    # Geocode city anchor if coordinates are missing
    if lat is None or lng is None:
        city_for_geo = city or getattr(bu, "city", None)
        if city_for_geo:
            try:
                from app.services.places import geocode_city_anchor
                coords = await geocode_city_anchor(city_for_geo)
                if coords:
                    lat, lng = coords
                    bu.latitude, bu.longitude = coords
            except Exception:
                pass

    from app.core.config import settings as _settings
    api_key = _settings.google_places_api_key or _settings.google_cloud_api_key or ""
    if not api_key:
        raise CIError(
            CIErrorCode.API_ERROR,
            "Google Places API key is not configured (set GOOGLE_PLACES_API_KEY or GOOGLE_CLOUD_API_KEY).",
        )

    # Geocode if missing
    if lat is None or lng is None:
        city_for_geo = city or getattr(bu, "city", None)
        if city_for_geo:
            try:
                from app.services.places import geocode_city_anchor
                coords = await geocode_city_anchor(city_for_geo)
                if coords:
                    lat, lng = coords
                    bu.latitude, bu.longitude = coords
            except Exception:
                pass

    primary_type = normalize_place_type(getattr(bu, "primary_type", None) or getattr(bu, "google_category", None) or getattr(bu, "industry", None))
    ci_keyword = getattr(bu, "ci_keyword", None) or (search_query if search_query else None)

    raw_places = await discover_competitors(
        lat=lat,
        lng=lng,
        radius_meters=radius,
        primary_type=primary_type,
        ci_keyword=ci_keyword,
        exclude_place_id=getattr(bu, "google_business_place_id", None),
        api_key=api_key,
    )

    # Attach distance to each place
    for p in raw_places:
        p.setdefault("_distance_m", p.get("_distance_m"))

    competitors = raw_places

    # Extract social footprint from each competitor's website
    try:
        import asyncio as _asyncio
        from app.services.social_scraper import extract_competitor_socials
        social_results = await _asyncio.gather(
            *[extract_competitor_socials(p.get("websiteUri")) for p in competitors],
            return_exceptions=True,
        )
        for p, res in zip(competitors, social_results):
            p["social_links"] = res if isinstance(res, dict) else {}
    except Exception:
        for p in competitors:
            p.setdefault("social_links", {})

    # Build deterministic competitive intelligence payload (never None/NaN core metrics)
    llm_swot = None  # Phase 2: wire LLM pass here

    payload = build_competitive_intelligence_payload(
        business_unit=bu,
        raw_places=competitors,
        radius_meters=radius,
        limit=limit,
        llm_swot=llm_swot,
    )

    # Attach structured advantage matrix
    payload["advantage_matrix"] = build_advantage_matrix(bu, payload.get("competitors", []))

    # Track per-stage status for the frontend stage chips
    stages = {
        "anchor": "ok",
        "discover": "ok",
        "enrich": "ok",
        "analyze": "pending",
    }

    # AI synthesis via OpenRouter — overrides deterministic fallbacks
    try:
        from app.services.ci_errors import LLMUnavailable
        from app.services.openrouter_client import synthesize_ci_insights

        ai_insights = await synthesize_ci_insights(
            business_context={
                "name": getattr(bu, "name", None),
                "industry": getattr(bu, "industry", None),
                "city": getattr(bu, "city", None),
                "google_category": getattr(bu, "google_category", None),
            },
            competitors=payload.get("competitors", []),
            negative_reviews=payload.get("negative_reviews_pool", []),
        )
        if ai_insights:
            if ai_insights.get("market_vulnerabilities"):
                payload["market_vulnerabilities"] = ai_insights["market_vulnerabilities"]
            if ai_insights.get("competitor_advantages"):
                payload["competitor_advantages"] = ai_insights["competitor_advantages"]
            if ai_insights.get("suggested_blog_topics"):
                payload["suggested_blog_topics"] = ai_insights["suggested_blog_topics"]
            if ai_insights.get("ci_analysis"):
                payload["ci_analysis"] = ai_insights["ci_analysis"]
            stages["analyze"] = "ok"
            payload["analysis_source"] = "ai"
        else:
            stages["analyze"] = "failed: empty_response"
            payload["analysis_source"] = "heuristic"
    except LLMUnavailable as e:
        stages["analyze"] = f"failed: {e.code.value}"
        payload["analysis_source"] = "heuristic"
        logger.warning("OpenRouter synthesis unavailable: %s", e)
    except Exception as e:
        stages["analyze"] = f"failed: {type(e).__name__}"
        payload["analysis_source"] = "heuristic"
        logger.warning("OpenRouter synthesis failed: %s", e)

    payload["stages"] = stages

    # Legacy enrichment for audit_runner & older frontend caches
    payload["audited_at"] = payload["last_fetched_at"]
    payload["scope_config"] = {
        "search_radius_meters": radius,
        "competitor_limit": limit,
        "center_coords": [lat, lng] if lat is not None else None,
        "scope_label": f"{radius // 1000}km Radius" + (f" around {city}" if city else ""),
    }
    clean_competitors = []
    for idx, c in enumerate(payload["competitors"], start=1):
        clean_competitors.append(
            {
                "rank": idx,
                "is_client": False,
                "place_id": c.get("place_id"),
                "name": c.get("name"),
                "distance_meters": c.get("distance_m"),
                "rating": c.get("rating"),
                "review_count": c.get("reviews_count"),
                "sentiment_compound": 0.0,
                "top_advantage": None,
                "top_vulnerability": None,
                "low_rated_reviews": c.get("low_rated_reviews") or [],
            }
        )
    payload["competitor_matrix"] = clean_competitors
    payload["pillar_summary"] = {
        "pillar_name": "Competitive & Semantic Intelligence",
        "score": payload["pillar_grade"],
        "grade": _letter_grade(payload["pillar_grade"]),
        "weight": 0.15,
        "market_rank": _market_rank(payload["client_rating"], [c.get("rating", 0) for c in payload["competitors"]]),
        "total_evaluated": len(payload["competitors"]) + 1,
        "pitch_bullets": [],
    }
    payload["semantic_intelligence"] = {
        "status": "ok" if payload["competitors"] else "fetch_unavailable",
        "client_sentiment": {"compound": 0.0, "positive_pct": 0, "negative_pct": 0, "neutral_pct": 0},
        "market_avg_sentiment": {"compound": 0.0, "positive_pct": 0, "negative_pct": 0, "neutral_pct": 0},
        "sentiment_delta": payload["sentiment_delta"],
        "client_strengths": [],
        "client_vulnerabilities": [],
        "competitor_advantages": payload["competitor_advantages"],
        "competitor_vulnerabilities": payload["market_vulnerabilities"],
    }

    # Pain points (snippets) for Phase 2 content pipeline
    pain_points: List[str] = []
    for r in (payload.get("negative_reviews_pool") or [])[:25]:
        text = (r.get("text") or "").strip()
        if text and text not in pain_points:
            pain_points.append(text[:140])
    payload["pain_points"] = pain_points

    snapshot = payload

    # Persist to digital_footprint_metrics
    existing = bu.digital_footprint_metrics
    if isinstance(existing, str):
        try:
            existing = __import__("json").loads(existing)
        except Exception:
            existing = {}
    if not isinstance(existing, dict):
        existing = {}
    existing["competitive_intelligence"] = snapshot
    bu.digital_footprint_metrics = existing

    return snapshot

async def run_competitive_semantic_module(
    bu: Any,
    radius_meters: Optional[int] = None,
    limit: Optional[int] = None,
    search_query: Optional[str] = None,
) -> dict:
    """Non-committing core entry point (used by audit_runner)."""
    return await _ci_core(bu, radius_meters=radius_meters, limit=limit, search_query=search_query)


async def run_clean_ci_pipeline(
    db: Any,
    bu: Any,
    radius_meters: int,
    top_n: int,
    force_refresh: bool = True,
    search_query: Optional[str] = None,
) -> dict:
    """Full CI pipeline used by the refresh endpoint: runs core, commits, returns snapshot."""
    # Apply scope settings to the BU
    bu.search_radius_meters = min(max(int(radius_meters), 1000), 50000)
    bu.competitor_limit = min(max(int(top_n), 1), 100)

    snapshot = await _ci_core(bu, radius_meters=bu.search_radius_meters, limit=bu.competitor_limit, search_query=search_query)

    # Persist
    existing = bu.digital_footprint_metrics
    if isinstance(existing, str):
        try:
            existing = __import__("json").loads(existing)
        except Exception:
            existing = {}
    if not isinstance(existing, dict):
        existing = {}
    existing["competitive_intelligence"] = snapshot
    bu.digital_footprint_metrics = existing

    await db.commit()
    await db.refresh(bu)
    return snapshot
