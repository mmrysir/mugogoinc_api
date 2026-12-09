"""Persistence and cache helpers for Competitive Intelligence runs.

``ci_runs`` is the source of truth for every CI execution.  A failed run is a
new row with ``status='failed'``; the last good run is never overwritten.

Raw review text is deliberately stripped before anything is persisted
(``sanitize_snapshot``) until Google's caching terms are confirmed.  Derived
themes, place ids, coordinates and distance are kept.
"""

from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Optional

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ci import CICompetitor, CIRun
from app.services.ci_errors import CIError, CIErrorCode
from app.services.ci_stats import (
    clean_count,
    clean_rating,
    client_social_count,
    compute_market_stats,
    letter_grade,
    resolve_client_rating,
)

CACHE_TTL_DAYS = 7

# Fields that can contain raw review text or excerpts copied from it.
_RAW_REVIEW_FIELDS = ("negative_reviews_pool", "pain_points", "reviews")
_COMPETITOR_RAW_FIELDS = ("low_rated_reviews", "reviews")


# ── Pure helpers (unit-tested without a database) ────────────────────────────


def sanitize_snapshot(snapshot: Optional[dict]) -> dict:
    """Return a deep copy with raw review text removed.

    Derived analysis (themes, advantages, vulnerabilities, grades) and
    structured competitor data (place_id, coordinates, distance, rating) are
    preserved.
    """
    if not isinstance(snapshot, dict):
        return {}
    snap = copy.deepcopy(snapshot)
    for field in _RAW_REVIEW_FIELDS:
        snap.pop(field, None)
    for key in ("competitors", "competitor_matrix"):
        items = snap.get(key)
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, dict):
                for field in _COMPETITOR_RAW_FIELDS:
                    item.pop(field, None)
    return snap


def build_run_params(bu: Any, radius_m: int, top_n: int, source: str = "google") -> dict:
    """Build the params blob stored on a run and used as the cache key.

    The cache key is ``(primary_type, ci_keyword, anchor rounded to 3dp)``;
    radius is stored so a wider run can satisfy a narrower request.
    """
    from app.services.competitors import build_google_places_query, normalize_place_type

    primary_type = normalize_place_type(
        getattr(bu, "primary_type", None)
        or getattr(bu, "google_category", None)
        or getattr(bu, "industry", None)
    )
    lat = getattr(bu, "latitude", None)
    lng = getattr(bu, "longitude", None)
    return {
        "radius_m": int(radius_m),
        "top_n": int(top_n),
        "primary_type": primary_type,
        "ci_keyword": getattr(bu, "ci_keyword", None),
        "anchor_lat": round(float(lat), 3) if lat is not None else None,
        "anchor_lng": round(float(lng), 3) if lng is not None else None,
        "country_code": getattr(bu, "country_code", None),
        "city": getattr(bu, "city", None),
        "query_text": build_google_places_query(bu),
        "source": source,
    }


def _round_coord(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        return round(float(value), 3)
    except (TypeError, ValueError):
        return None


def run_matches_cache(cached: dict, requested: dict) -> bool:
    """Return True when a cached run's *key* matches.

    The key is ``(primary_type, ci_keyword, anchor rounded to 3dp)``. Radius and
    Top-N are **coverage** dimensions, not identity: a narrower run still
    matches so ``/ci/latest`` can serve it with ``needs_refresh=True`` instead
    of returning no data. ``select_best_run`` prefers runs that cover the
    request, and ``run_to_payload`` flags when a refresh is required.
    """
    if (cached.get("primary_type") or None) != (requested.get("primary_type") or None):
        return False
    if (cached.get("ci_keyword") or None) != (requested.get("ci_keyword") or None):
        return False
    if _round_coord(cached.get("anchor_lat")) != _round_coord(requested.get("anchor_lat")):
        return False
    if _round_coord(cached.get("anchor_lng")) != _round_coord(requested.get("anchor_lng")):
        return False
    return True


def select_best_run(runs: Iterable[CIRun], requested: dict) -> Optional[CIRun]:
    """Pick the best matching run.

    Preference order: covers radius *and* Top-N, then covers radius, then
    covers Top-N, then newest. A partial match is still returned so the UI can
    show the last good snapshot and mark it as needing a refresh.
    """
    candidates = [r for r in runs if run_matches_cache(r.params or {}, requested)]
    if not candidates:
        return None
    requested_top = int(requested.get("top_n") or 0)
    requested_radius = int(requested.get("radius_m") or 0)
    epoch = datetime.min.replace(tzinfo=timezone.utc)

    def sort_key(run: CIRun):
        params = run.params or {}
        enough_radius = int(params.get("radius_m") or 0) >= requested_radius
        enough_top = int(params.get("top_n") or 0) >= requested_top
        created = run.created_at or epoch
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        return (enough_radius and enough_top, enough_radius, enough_top, created)

    return max(candidates, key=sort_key)


def extract_competitors(snapshot: dict) -> list:
    comps = snapshot.get("competitors")
    if not isinstance(comps, list):
        comps = snapshot.get("competitor_matrix")
    return comps if isinstance(comps, list) else []


def _distance_of(competitor: dict) -> Optional[int]:
    value = competitor.get("distance_m")
    if value is None:
        value = competitor.get("distance_meters")
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def filter_and_slice(snapshot: dict, radius_m: int, top_n: int) -> list:
    rows = []
    for c in extract_competitors(snapshot):
        if not isinstance(c, dict):
            continue
        dist = _distance_of(c)
        if dist is not None and dist > radius_m:
            continue
        rows.append(c)
    rows.sort(key=lambda c: (_distance_of(c) is None, _distance_of(c) or 0))
    return rows[:top_n]


def _client_info_from_snapshot(snapshot: dict, bu: Any = None) -> dict:
    """Resolve the client rating for a cached run.

    New snapshots carry ``client_rating_source``. Legacy snapshots may store
    ``0.0`` for an unknown rating; that is treated as missing and falls back to
    the BU's stored fields when available.
    """
    rating = clean_rating(snapshot.get("client_rating"))
    review_count = clean_count(snapshot.get("client_review_count"))
    source = snapshot.get("client_rating_source")
    if rating is None and bu is not None:
        return resolve_client_rating(bu)
    if rating is None:
        return {"rating": None, "review_count": review_count, "source": "missing"}
    if source not in ("live", "stored", "missing"):
        source = "stored"
    if review_count is None and bu is not None:
        review_count = clean_count(
            getattr(bu, "google_business_review_count", None)
        )
    return {"rating": rating, "review_count": review_count, "source": source}


def run_to_payload(
    run: CIRun,
    requested_radius_m: int,
    requested_top_n: int,
    bu: Any = None,
) -> dict:
    """Serialize a succeeded run into the ``/ci/latest`` response shape.

    Rating-derived stats are recomputed over the *displayed slice* so the rank
    denominator, market average and pillar grade always match the visible rows.
    """
    snapshot = run.snapshot or {}
    params = run.params or {}
    fetched_radius = int(params.get("radius_m") or 0)
    fetched_top = int(params.get("top_n") or 0)
    fetched_at = run.created_at
    now = datetime.now(timezone.utc)
    stale = False
    stale_reason = None
    if fetched_at is not None:
        created = fetched_at if fetched_at.tzinfo else fetched_at.replace(tzinfo=timezone.utc)
        age = now - created
        if age > timedelta(days=CACHE_TTL_DAYS):
            stale = True
            stale_reason = f"cached run is {age.days} days old (> {CACHE_TTL_DAYS} day TTL)"

    needs_refresh = fetched_radius < requested_radius_m or fetched_top < requested_top_n

    # Recompute over the slice the user is actually looking at.
    slice_rows = filter_and_slice(snapshot, requested_radius_m, requested_top_n)
    client_info = _client_info_from_snapshot(snapshot, bu)
    client_socials = snapshot.get("client_socials")
    if client_socials is None and bu is not None:
        client_socials = client_social_count(bu)
    stats = compute_market_stats(
        client_info["rating"],
        client_info["review_count"],
        slice_rows,
        int(client_socials or 0),
    )

    full = copy.deepcopy(snapshot)
    full.update(
        {
            "client_rating": client_info["rating"],
            "client_rating_source": client_info["source"],
            "client_review_count": client_info["review_count"],
            "client_socials": int(client_socials or 0),
            "market_avg_rating": stats["market_avg_rating"],
            "market_rated_count": stats["market_rated_count"],
            "sentiment_delta": stats["sentiment_delta"],
            "pillar_grade": stats["pillar_grade"],
            "advantage_matrix": stats["advantage_matrix"],
        }
    )
    pillar_summary = dict(full.get("pillar_summary") or {})
    pillar_summary.update(
        {
            "score": stats["pillar_grade"],
            "grade": letter_grade(stats["pillar_grade"]),
            "market_rank": stats["market_rank"],
            "total_evaluated": stats["total_evaluated"],
            "market_rated_count": stats["market_rated_count"],
        }
    )
    full["pillar_summary"] = pillar_summary
    semantic = dict(full.get("semantic_intelligence") or {})
    semantic["sentiment_delta"] = stats["sentiment_delta"]
    full["semantic_intelligence"] = semantic

    return {
        "run_id": run.id,
        "status": "success",
        "params": {"radius_m": requested_radius_m, "top_n": requested_top_n},
        "fetched_params": params,
        "fetched_radius_m": fetched_radius,
        "fetched_top_n": fetched_top,
        "fetched_at": fetched_at.isoformat() if fetched_at else None,
        "source": params.get("source") or "google",
        "stale": stale,
        "stale_reason": stale_reason,
        "needs_refresh": needs_refresh,
        "stages": run.stages or snapshot.get("stages") or {},
        "analysis_source": snapshot.get("analysis_source"),
        "client_rating": client_info["rating"],
        "client_rating_source": client_info["source"],
        "market_avg_rating": stats["market_avg_rating"],
        "market_rated_count": stats["market_rated_count"],
        "sentiment_delta": stats["sentiment_delta"],
        "pillar_grade": stats["pillar_grade"],
        "data": slice_rows,
        "full": full,
    }


# ── Database helpers ─────────────────────────────────────────────────────────


async def create_run(db: AsyncSession, bu: Any, params: dict) -> CIRun:
    run = CIRun(
        business_unit_id=bu.id,
        params=params,
        status="running",
        stages={},
        places_calls=0,
        created_at=datetime.now(timezone.utc),
    )
    db.add(run)
    await db.flush()
    return run


async def finish_success(
    db: AsyncSession, run: CIRun, snapshot: dict, places_calls: int = 1
) -> CIRun:
    sanitized = sanitize_snapshot(snapshot)
    run.status = "succeeded"
    run.stages = snapshot.get("stages") or {}
    run.error_code = None
    run.places_calls = int(places_calls)
    run.snapshot = sanitized
    run.finished_at = datetime.now(timezone.utc)

    anchor_lat = (run.params or {}).get("anchor_lat")
    anchor_lng = (run.params or {}).get("anchor_lng")
    for c in extract_competitors(snapshot):
        if not isinstance(c, dict):
            continue
        lat = c.get("lat") if c.get("lat") is not None else c.get("latitude")
        lng = c.get("lng") if c.get("lng") is not None else c.get("longitude")
        distance = _distance_of(c)
        if (
            distance is None
            and anchor_lat is not None
            and anchor_lng is not None
            and lat is not None
            and lng is not None
        ):
            from app.services.competitors import haversine_meters

            distance = haversine_meters(
                float(anchor_lat), float(anchor_lng), float(lat), float(lng)
            )
        db.add(
            CICompetitor(
                run_id=run.id,
                place_id=c.get("place_id"),
                name=c.get("name"),
                address=c.get("address"),
                lat=float(lat) if lat is not None else None,
                lng=float(lng) if lng is not None else None,
                distance_m=distance,
                rating=c.get("rating"),
                reviews_count=c.get("reviews_count"),
                website=c.get("websiteUri") or c.get("website"),
            )
        )
    await db.flush()
    return run


async def finish_failure(
    db: AsyncSession, run: CIRun, error_code: str, stages: Optional[dict] = None
) -> CIRun:
    run.status = "failed"
    run.error_code = error_code
    if stages is not None:
        run.stages = stages
    run.finished_at = datetime.now(timezone.utc)
    await db.flush()
    return run


async def find_cached_run(db: AsyncSession, bu: Any, requested: dict) -> Optional[CIRun]:
    result = await db.execute(
        select(CIRun)
        .where(CIRun.business_unit_id == bu.id, CIRun.status == "succeeded")
        .order_by(CIRun.created_at.desc())
        .limit(100)
    )
    return select_best_run(result.scalars().all(), requested)


async def reap_stuck_runs(
    db: AsyncSession, business_unit_id: Optional[str] = None, older_than_minutes: int = 10
) -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=older_than_minutes)
    stmt = update(CIRun).where(CIRun.status == "running", CIRun.created_at < cutoff)
    if business_unit_id:
        stmt = stmt.where(CIRun.business_unit_id == business_unit_id)
    stmt = stmt.values(
        status="failed",
        error_code="timeout",
        finished_at=datetime.now(timezone.utc),
    )
    result = await db.execute(stmt)
    count = result.rowcount or 0
    if count:
        await db.commit()
    return count


def persist_compat_copy(bu: Any, snapshot: dict) -> None:
    """Keep the legacy ``digital_footprint_metrics`` snapshot in sync (sanitized)."""
    existing = getattr(bu, "digital_footprint_metrics", None)
    if isinstance(existing, str):
        try:
            existing = json.loads(existing)
        except Exception:
            existing = {}
    if not isinstance(existing, dict):
        existing = {}
    merged = dict(existing)
    merged["competitive_intelligence"] = sanitize_snapshot(snapshot)
    bu.digital_footprint_metrics = merged


async def execute_ci_run_job(
    run_id: str,
    bu_id: str,
    radius_m: int,
    top_n: int,
    search_query: Optional[str] = None,
) -> None:
    """Background job for ``POST /ci/runs``.

    Opens its own session because the request session is closed when the
    response is returned.
    """
    from app.core.database import AsyncSessionLocal
    from app.models.business_unit import BusinessUnit
    from app.services.competitors import _ci_core

    async with AsyncSessionLocal() as db:
        run = await db.get(CIRun, run_id)
        bu = await db.get(BusinessUnit, bu_id)
        if not run or not bu:
            return
        try:
            snapshot = await _ci_core(
                bu, radius_meters=radius_m, limit=top_n, search_query=search_query
            )
        except CIError as exc:
            places = 0 if exc.code == CIErrorCode.NOT_READY else 1
            run.places_calls = places
            await finish_failure(db, run, exc.code.value)
            await db.commit()
            return
        except Exception:
            await finish_failure(db, run, CIErrorCode.API_ERROR.value)
            await db.commit()
            return

        await finish_success(db, run, snapshot, places_calls=1)
        persist_compat_copy(bu, snapshot)
        await db.commit()
