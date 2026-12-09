"""Null-safe rating and market statistics for Competitive Intelligence.

The client rating is resolved in a strict order:

1. live Google Place Details (only when a place id is bound),
2. the stored ``google_business_rating`` / ``google_business_review_count``,
3. ``None``.

``None`` means *unknown*, never ``0.0``. Unrated entities are excluded from the
market average, the rank, the sentiment delta, the pillar grade and the
reputation/review rows of the advantage matrix. The market average is always
the mean of *rated* competitors in the displayed slice, so the card and the
matrix can never disagree.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional


def clean_rating(value: Any) -> Optional[float]:
    """Return a valid 1..5 rating, or ``None`` for missing/zero/invalid."""
    if value is None or isinstance(value, bool):
        return None
    try:
        rating = float(value)
    except (TypeError, ValueError):
        return None
    if rating <= 0.0 or rating > 5.0:
        return None
    return rating


def clean_count(value: Any) -> Optional[int]:
    """Return a non-negative integer count, or ``None`` when unknown."""
    if value is None or isinstance(value, bool):
        return None
    try:
        count = int(value)
    except (TypeError, ValueError):
        return None
    return count if count >= 0 else None


def resolve_client_rating(
    bu: Any, live_details: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """Resolve the client rating: live -> stored -> missing.

    Returns ``{"rating", "review_count", "source"}`` where source is one of
    ``live``, ``stored`` or ``missing``. A missing rating is ``None`` — it is
    never coerced to zero.
    """
    live = live_details or {}
    live_rating = clean_rating(live.get("rating"))
    if live_rating is not None:
        return {
            "rating": live_rating,
            "review_count": clean_count(live.get("review_count")),
            "source": "live",
        }

    stored_rating = clean_rating(getattr(bu, "google_business_rating", None))
    if stored_rating is not None:
        return {
            "rating": stored_rating,
            "review_count": clean_count(
                getattr(bu, "google_business_review_count", None)
            ),
            "source": "stored",
        }

    return {"rating": None, "review_count": None, "source": "missing"}


def client_social_count(bu: Any) -> int:
    profiles = getattr(bu, "social_profiles", None)
    if not isinstance(profiles, dict):
        return 0
    return sum(1 for value in profiles.values() if value)


def letter_grade(score: Optional[int]) -> str:
    if score is None:
        return "—"
    if score >= 90:
        return "A"
    if score >= 80:
        return "B"
    if score >= 70:
        return "C"
    if score >= 60:
        return "D"
    return "F"


def _rated_ratings(competitors: List[Dict[str, Any]]) -> List[float]:
    ratings: List[float] = []
    for competitor in competitors:
        rating = clean_rating(competitor.get("rating"))
        if rating is not None:
            ratings.append(rating)
    return ratings


def _review_counts(competitors: List[Dict[str, Any]]) -> List[int]:
    counts: List[int] = []
    for competitor in competitors:
        count = clean_count(
            competitor.get("reviews_count")
            if competitor.get("reviews_count") is not None
            else competitor.get("review_count")
        )
        if count is not None:
            counts.append(count)
    return counts


def build_advantage_matrix(
    client_rating: Optional[float],
    client_review_count: Optional[int],
    client_socials: int,
    competitors: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Structured comparison. Unknown client values are never shown as zero.

    Reputation and review-volume rows report ``unrated`` (with a prompt to link
    the listing) when the client rating is missing. A ``trailing`` status and a
    review-campaign pitch are only produced from a real client rating.
    """
    comps = [c for c in (competitors or []) if isinstance(c, dict)]
    ratings = _rated_ratings(comps)
    rated_count = len(ratings)
    avg_rating = round(sum(ratings) / rated_count, 2) if rated_count else None

    review_counts = _review_counts(comps)
    avg_reviews = (
        sum(review_counts) / len(review_counts) if review_counts else None
    )
    social_active_rivals = sum(
        1 for c in comps if len(c.get("social_links", {}) or {}) >= 2
    )

    # ── Reputation & Rating ────────────────────────────────────────────────
    if client_rating is None:
        reputation = {
            "dimension": "Reputation & Rating",
            "client_value": "Rating unavailable",
            "market_benchmark": (
                f"{avg_rating:.2f} ★ ({rated_count} rated)"
                if avg_rating is not None
                else "No rated rivals"
            ),
            "status": "unrated",
            "pitch_wedge": "Link your Google listing to unlock rating benchmarking",
        }
    elif avg_rating is None:
        reputation = {
            "dimension": "Reputation & Rating",
            "client_value": f"{client_rating:.1f} ★",
            "market_benchmark": "No rated rivals",
            "status": "unrated",
            "pitch_wedge": (
                "No rated rivals in scope — publish reviews to establish a benchmark"
            ),
        }
    else:
        leading = client_rating >= avg_rating
        reputation = {
            "dimension": "Reputation & Rating",
            "client_value": f"{client_rating:.1f} ★",
            "market_benchmark": f"{avg_rating:.2f} ★ ({rated_count} rated)",
            "status": "leading" if leading else "trailing",
            "pitch_wedge": (
                "Leverage higher star rating in ad copy"
                if leading
                else "Launch automated post-service review campaign"
            ),
        }

    # ── Review Volume & Velocity ───────────────────────────────────────────
    if client_rating is None or client_review_count is None:
        review_volume = {
            "dimension": "Review Volume & Velocity",
            "client_value": (
                "Review count unavailable"
                if client_review_count is None
                else f"{client_review_count} reviews"
            ),
            "market_benchmark": (
                f"{int(avg_reviews)} avg reviews"
                if avg_reviews is not None
                else "No review data"
            ),
            "status": "unrated",
            "pitch_wedge": (
                "Link your Google listing to unlock review benchmarking"
            ),
        }
    elif avg_reviews is None:
        review_volume = {
            "dimension": "Review Volume & Velocity",
            "client_value": f"{client_review_count} reviews",
            "market_benchmark": "No review data",
            "status": "unrated",
            "pitch_wedge": "Publish reviews to establish a local benchmark",
        }
    else:
        leading = client_review_count >= avg_reviews
        review_volume = {
            "dimension": "Review Volume & Velocity",
            "client_value": f"{client_review_count} reviews",
            "market_benchmark": f"{int(avg_reviews)} avg reviews",
            "status": "leading" if leading else "trailing",
            "pitch_wedge": (
                "Dominate local pack social proof"
                if leading
                else f"Close {max(int(avg_reviews - client_review_count), 10)}-review gap via SMS/WhatsApp follow-ups"
            ),
        }

    social_leading = client_socials >= 2
    social = {
        "dimension": "Omnichannel Social Presence",
        "client_value": f"{client_socials}/5 channels",
        "market_benchmark": (
            f"{social_active_rivals}/{len(comps)} rivals active"
            if comps
            else "No rivals in scope"
        ),
        "status": "leading" if social_leading else "trailing",
        "pitch_wedge": (
            "Cross-promote GBP posts to social channels"
            if social_leading
            else "Claim and link Instagram/Facebook profiles to boost brand entity signals"
        ),
    }

    return [reputation, review_volume, social]


def compute_market_stats(
    client_rating: Optional[float],
    client_review_count: Optional[int],
    competitors: List[Dict[str, Any]],
    client_socials: int = 0,
) -> Dict[str, Any]:
    """Compute every rating-derived metric over the given competitor slice.

    ``competitors`` must be the *displayed* slice, not the fetched superset.
    Only rated competitors contribute to the average and the rank.
    """
    comps = [c for c in (competitors or []) if isinstance(c, dict)]
    ratings = _rated_ratings(comps)
    rated_count = len(ratings)
    market_avg = round(sum(ratings) / rated_count, 2) if rated_count else None

    sentiment_delta: Optional[float] = None
    if client_rating is not None and market_avg is not None:
        sentiment_delta = round(client_rating - market_avg, 2)

    if client_rating is not None:
        market_rank: Optional[int] = (
            1 + sum(1 for rating in ratings if rating > client_rating)
        )
        total_evaluated = len(comps) + 1
        base_score = (client_rating / 5.0) * 70.0
        delta_bonus = max(
            -20.0, min(30.0, (sentiment_delta or 0.0) * 15.0)
        )
        pillar_grade: Optional[int] = int(
            round(max(0.0, min(100.0, base_score + delta_bonus)))
        )
    else:
        market_rank = None
        total_evaluated = len(comps)
        pillar_grade = None

    return {
        "client_rating": client_rating,
        "client_review_count": client_review_count,
        "client_socials": client_socials,
        "market_avg_rating": market_avg,
        "market_rated_count": rated_count,
        "sentiment_delta": sentiment_delta,
        "market_rank": market_rank,
        "total_evaluated": total_evaluated,
        "pillar_grade": pillar_grade,
        "advantage_matrix": build_advantage_matrix(
            client_rating, client_review_count, client_socials, comps
        ),
    }
