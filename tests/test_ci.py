"""Quota-free unit tests for the Competitive Intelligence pipeline (Slice A)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.ci_errors import CIError, CIErrorCode, LLMUnavailable
from app.services.ci_readiness import check_readiness


def make_bu(**kwargs) -> SimpleNamespace:
    defaults = dict(
        id="bu-1",
        name="Test Spa",
        latitude=-6.1,
        longitude=39.3,
        primary_type="spa",
        country_code="TZ",
        city="Zanzibar",
        google_business_map_url=None,
        digital_footprint_metrics={},
        extra_metadata={"coordinate_source": "manual"},
    )
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


# ── check_readiness ───────────────────────────────────────────────────────────


def test_check_readiness_ready():
    blockers, warnings = check_readiness(make_bu())
    assert blockers == []
    assert warnings == []


def test_check_readiness_missing_coordinates_is_blocker():
    blockers, warnings = check_readiness(make_bu(latitude=None, longitude=None, country_code=None))
    assert "coordinates" in blockers
    # country_code becomes a blocker only when coordinates are missing
    assert "country_code" in blockers


def test_check_readiness_missing_primary_type():
    blockers, _ = check_readiness(make_bu(primary_type=None, google_category=None, industry=None))
    assert "primary_type" in blockers


def test_check_readiness_country_code_is_warning_when_coords_exist():
    blockers, warnings = check_readiness(make_bu(country_code=None))
    assert "coordinates" not in blockers
    assert "country_code" in warnings


def test_check_readiness_missing_city_is_warning():
    blockers, warnings = check_readiness(make_bu(city=None))
    assert "city" in warnings
    assert "city" not in blockers


def test_check_readiness_blocks_city_geocode_coordinates():
    bu = make_bu(
        latitude=-6.1659,
        longitude=39.2026,
        extra_metadata={},
        digital_footprint_metrics={},
    )
    blockers, warnings = check_readiness(bu)
    assert "coordinates" in blockers
    assert "coordinates_unverified" in warnings


def test_check_readiness_trusts_stored_gbp_coordinates():
    bu = make_bu(
        latitude=-5.7280604,
        longitude=39.3099939,
        extra_metadata={},
        digital_footprint_metrics={
            "gbp": {"latitude": -5.7280604, "longitude": 39.3099939}
        },
    )
    blockers, warnings = check_readiness(bu)
    assert blockers == []
    assert warnings == []


# ── coordinate provenance ─────────────────────────────────────────────────────


def test_classify_legacy_scope_coords_as_city_geocode():
    from app.services.ci_coordinates import classify_coordinate_source

    bu = make_bu(
        latitude=-5.7228729,
        longitude=39.3042925,
        extra_metadata={},
        digital_footprint_metrics={
            "competitive_intelligence": {
                "scope_config": {"center_coords": [-5.7228729, 39.3042925]}
            }
        },
    )
    assert classify_coordinate_source(bu) == "city_geocode"


def test_classify_nairobi_center_as_city_geocode():
    from app.services.ci_coordinates import classify_coordinate_source

    bu = make_bu(
        latitude=-1.2920659,
        longitude=36.8219462,
        extra_metadata={},
        digital_footprint_metrics={},
    )
    assert classify_coordinate_source(bu) == "city_geocode"


def test_classify_manual_source_is_trusted():
    from app.services.ci_coordinates import classify_coordinate_source, coordinates_trusted

    bu = make_bu(extra_metadata={"coordinate_source": "manual"})
    assert classify_coordinate_source(bu) == "manual"
    assert coordinates_trusted(bu) is True


def test_classify_missing_coordinates():
    from app.services.ci_coordinates import classify_coordinate_source

    bu = make_bu(latitude=None, longitude=None, extra_metadata={})
    assert classify_coordinate_source(bu) == "missing"


# ── derive_country_code ───────────────────────────────────────────────────────


def test_derive_country_from_phone_prefix():
    from app.services.ci_readiness import derive_country_code

    assert derive_country_code(make_bu(target_country=None, owner_whatsapp_number="+255776583434", phone="+255776583434", city="Zanzibar")) == "TZ"
    assert derive_country_code(make_bu(target_country=None, owner_whatsapp_number="0758808689", phone="+254721902248", city="Nairobi")) == "KE"


def test_derive_country_from_city_fallback():
    from app.services.ci_readiness import derive_country_code

    assert derive_country_code(make_bu(target_country=None, owner_whatsapp_number="", phone="", city="Nairobi")) == "KE"


def test_derive_country_unresolvable():
    from app.services.ci_readiness import derive_country_code

    assert derive_country_code(make_bu(target_country=None, owner_whatsapp_number="", phone="", city="")) is None


# ── build_google_places_query (no hardcoded region) ───────────────────────────


def test_build_query_uses_city_not_hardcoded():
    from app.services.competitors import build_google_places_query

    bu = make_bu(city="Arusha", industry="spa", google_category=None, name="Test Spa")
    q = build_google_places_query(bu)
    assert "Arusha" in q
    assert "Zanzibar" not in q


def test_build_query_no_city_has_no_fallback():
    from app.services.competitors import build_google_places_query

    bu = make_bu(city=None, location_name=None, industry="spa", google_category=None, name="Test Spa")
    q = build_google_places_query(bu)
    assert "Zanzibar" not in q
    assert "Nairobi" not in q


# ── fetch_scoped_competitors error mapping ────────────────────────────────────


def _fake_client_for(post_return=None, post_side_effect=None):
    """Return a patch target for httpx.AsyncClient whose .post is controlled."""
    instance = MagicMock()
    if post_return is not None:
        instance.post = AsyncMock(return_value=post_return)
    elif post_side_effect is not None:
        instance.post = AsyncMock(side_effect=post_side_effect)
    instance.__aenter__ = AsyncMock(return_value=instance)
    instance.__aexit__ = AsyncMock(return_value=False)
    return instance


@pytest.mark.asyncio
async def test_fetch_scoped_missing_api_key(monkeypatch):
    from app.services import competitors

    monkeypatch.setattr(competitors.settings, "google_places_api_key", None)
    monkeypatch.setattr(competitors.settings, "google_cloud_api_key", "")
    with pytest.raises(CIError) as exc:
        await competitors.fetch_scoped_competitors(lat=-6.1, lng=39.3, radius_meters=10000, limit=5)
    assert exc.value.code == CIErrorCode.API_ERROR


@pytest.mark.asyncio
async def test_fetch_scoped_quota_exceeded(monkeypatch):
    from app.services import competitors

    monkeypatch.setattr(competitors.settings, "google_places_api_key", "test-key")
    monkeypatch.setattr(competitors.settings, "google_cloud_api_key", "")
    resp = MagicMock()
    resp.status_code = 429
    resp.text = "quota exceeded"
    with patch("httpx.AsyncClient", return_value=_fake_client_for(post_return=resp)):
        with pytest.raises(CIError) as exc:
            await competitors.fetch_scoped_competitors(lat=-6.1, lng=39.3, radius_meters=10000, limit=5)
    assert exc.value.code == CIErrorCode.QUOTA_EXCEEDED


@pytest.mark.asyncio
async def test_fetch_scoped_api_error(monkeypatch):
    from app.services import competitors

    monkeypatch.setattr(competitors.settings, "google_places_api_key", "test-key")
    monkeypatch.setattr(competitors.settings, "google_cloud_api_key", "")
    resp = MagicMock()
    resp.status_code = 500
    resp.text = "boom"
    with patch("httpx.AsyncClient", return_value=_fake_client_for(post_return=resp)):
        with pytest.raises(CIError) as exc:
            await competitors.fetch_scoped_competitors(lat=-6.1, lng=39.3, radius_meters=10000, limit=5)
    assert exc.value.code == CIErrorCode.API_ERROR


@pytest.mark.asyncio
async def test_fetch_scoped_zero_results(monkeypatch):
    from app.services import competitors

    monkeypatch.setattr(competitors.settings, "google_places_api_key", "test-key")
    monkeypatch.setattr(competitors.settings, "google_cloud_api_key", "")
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {"places": []}
    with patch("httpx.AsyncClient", return_value=_fake_client_for(post_return=resp)):
        with pytest.raises(CIError) as exc:
            await competitors.fetch_scoped_competitors(lat=-6.1, lng=39.3, radius_meters=10000, limit=5)
    assert exc.value.code == CIErrorCode.ZERO_RESULTS


# ── synthesize_ci_insights LLMUnavailable ─────────────────────────────────────


@pytest.mark.asyncio
async def test_synthesize_missing_key_raises_llm_unavailable(monkeypatch):
    from app.services import openrouter_client

    monkeypatch.setattr(openrouter_client.settings, "openrouter_api_key", None)
    with pytest.raises(LLMUnavailable):
        await openrouter_client.synthesize_ci_insights({}, [], [])


def test_llm_unavailable_is_ci_error():
    err = LLMUnavailable("no key")
    assert isinstance(err, CIError)
    assert err.code == CIErrorCode.LLM_UNAVAILABLE


# ── Slice B: persistence / cache helpers (no DB, no quota) ────────────────────


def test_sanitize_snapshot_strips_raw_reviews():
    from app.services.ci_store import sanitize_snapshot

    snapshot = {
        "negative_reviews_pool": [{"text": "raw review"}],
        "pain_points": ["raw excerpt"],
        "competitors": [
            {
                "place_id": "p1",
                "name": "Rival",
                "lat": -5.72,
                "lng": 39.30,
                "low_rated_reviews": [{"text": "raw review"}],
            }
        ],
        "ci_analysis": {"themes": ["slow service"]},
    }
    clean = sanitize_snapshot(snapshot)

    assert "negative_reviews_pool" not in clean
    assert "pain_points" not in clean
    assert clean["competitors"][0]["place_id"] == "p1"
    assert clean["competitors"][0]["lat"] == -5.72
    assert "low_rated_reviews" not in clean["competitors"][0]
    assert clean["ci_analysis"]["themes"] == ["slow service"]
    # The caller's in-memory snapshot is not mutated.
    assert "negative_reviews_pool" in snapshot


def test_build_run_params_rounds_anchor_and_normalizes_type():
    from app.services.ci_store import build_run_params

    bu = make_bu(
        latitude=-5.7228729,
        longitude=39.3042925,
        primary_type=None,
        google_category="Day Spa",
        industry=None,
        ci_keyword=None,
    )
    params = build_run_params(bu, 40000, 5, source="cached")

    assert params["anchor_lat"] == -5.723
    assert params["anchor_lng"] == 39.304
    assert params["radius_m"] == 40000
    assert params["top_n"] == 5
    assert params["primary_type"] == "spa"
    assert params["source"] == "cached"


def test_run_matches_cache_radius_and_key():
    from app.services.ci_store import run_matches_cache

    requested = {
        "primary_type": "spa",
        "ci_keyword": None,
        "anchor_lat": -5.723,
        "anchor_lng": 39.304,
        "radius_m": 10000,
        "top_n": 5,
    }
    # Radius is a coverage dimension, not part of the identity key: a narrower
    # run still matches so /ci/latest can serve it with needs_refresh=True.
    assert run_matches_cache({**requested, "radius_m": 40000}, requested)
    assert run_matches_cache({**requested, "radius_m": 5000}, requested)
    # Identity mismatches never match.
    assert not run_matches_cache({**requested, "primary_type": "restaurant"}, requested)
    assert not run_matches_cache({**requested, "anchor_lat": -5.700}, requested)
    assert not run_matches_cache({**requested, "ci_keyword": "spa"}, requested)


def test_select_best_run_prefers_radius_coverage():
    from datetime import datetime, timedelta, timezone

    from app.services.ci_store import select_best_run

    now = datetime.now(timezone.utc)
    requested = {
        "primary_type": "spa",
        "ci_keyword": None,
        "anchor_lat": -5.723,
        "anchor_lng": 39.304,
        "radius_m": 50000,
        "top_n": 5,
    }
    narrower_newer = SimpleNamespace(
        id="narrower",
        params={**requested, "radius_m": 40000, "top_n": 5},
        created_at=now,
    )
    wider_older = SimpleNamespace(
        id="wider",
        params={**requested, "radius_m": 50000, "top_n": 5},
        created_at=now - timedelta(hours=1),
    )
    best = select_best_run([narrower_newer, wider_older], requested)
    assert best is not None and best.id == "wider"


def test_select_best_run_prefers_enough_top_n():
    from datetime import datetime, timedelta, timezone

    from app.services.ci_store import select_best_run

    now = datetime.now(timezone.utc)
    requested = {
        "primary_type": "spa",
        "ci_keyword": None,
        "anchor_lat": -5.723,
        "anchor_lng": 39.304,
        "radius_m": 10000,
        "top_n": 10,
    }
    newer_but_shallow = SimpleNamespace(
        id="newer-shallow",
        params={**requested, "radius_m": 40000, "top_n": 5},
        created_at=now,
    )
    older_but_deep = SimpleNamespace(
        id="older-deep",
        params={**requested, "radius_m": 20000, "top_n": 20},
        created_at=now - timedelta(hours=1),
    )
    best = select_best_run([newer_but_shallow, older_but_deep], requested)
    assert best is not None and best.id == "older-deep"


def test_filter_and_slice_respects_radius_and_top_n():
    from app.services.ci_store import filter_and_slice

    snapshot = {
        "competitors": [
            {"name": "A", "distance_m": 5000},
            {"name": "B", "distance_m": 12000},
            {"name": "C", "distance_m": 1000},
        ]
    }
    rows = filter_and_slice(snapshot, radius_m=10000, top_n=2)
    assert [r["name"] for r in rows] == ["C", "A"]


def test_run_to_payload_marks_stale_but_not_needing_refresh():
    from datetime import datetime, timedelta, timezone

    from app.services.ci_store import run_to_payload

    old = datetime.now(timezone.utc) - timedelta(days=13)
    run = SimpleNamespace(
        id="run-1",
        snapshot={
            "competitors": [{"name": "A", "distance_m": 1000}],
            "analysis_source": "heuristic",
        },
        params={
            "radius_m": 40000,
            "top_n": 5,
            "source": "cached",
            "primary_type": "spa",
            "ci_keyword": None,
            "anchor_lat": -5.723,
            "anchor_lng": 39.304,
        },
        created_at=old,
        stages={"anchor": "ok"},
    )
    payload = run_to_payload(run, requested_radius_m=10000, requested_top_n=3)

    assert payload["stale"] is True
    assert payload["stale_reason"]
    assert payload["needs_refresh"] is False
    assert payload["fetched_radius_m"] == 40000
    assert payload["source"] == "cached"
    assert len(payload["data"]) == 1


def test_run_to_payload_serves_narrower_run_with_needs_refresh():
    from datetime import datetime, timezone

    from app.services.ci_store import run_to_payload

    run = SimpleNamespace(
        id="run-3",
        snapshot={"competitors": [{"name": "A", "distance_m": 5000}]},
        params={"radius_m": 40000, "top_n": 5, "source": "google"},
        created_at=datetime.now(timezone.utc),
        stages={},
    )
    payload = run_to_payload(run, requested_radius_m=50000, requested_top_n=5)
    # A narrower run is still served; the UI is told a wider refresh is needed.
    assert payload["fetched_radius_m"] == 40000
    assert payload["needs_refresh"] is True
    assert len(payload["data"]) == 1


def test_run_to_payload_needs_refresh_when_top_n_exceeds_fetch():
    from datetime import datetime, timezone

    from app.services.ci_store import run_to_payload

    run = SimpleNamespace(
        id="run-2",
        snapshot={"competitors": [{"name": "A", "distance_m": 1000}]},
        params={"radius_m": 10000, "top_n": 5, "source": "google"},
        created_at=datetime.now(timezone.utc),
        stages={},
    )
    payload = run_to_payload(run, requested_radius_m=10000, requested_top_n=10)
    assert payload["needs_refresh"] is True


class _FakeSession:
    def __init__(self):
        self.added = []

    def add(self, obj):
        self.added.append(obj)

    async def flush(self):
        return None


class _FakeResult:
    def __init__(self, value):
        self._value = value

    def scalars(self):
        return self

    def first(self):
        return self._value

    def all(self):
        return self._value if isinstance(self._value, list) else [self._value]


class _FakeSessionWithRun(_FakeSession):
    def __init__(self, run):
        super().__init__()
        self._run = run

    async def execute(self, stmt):
        return _FakeResult(self._run)


@pytest.mark.asyncio
async def test_reanalyze_creates_new_run_with_zero_google_calls(monkeypatch):
    from datetime import datetime, timezone

    from app.models.ci import CIRun
    from app.services import ci_store

    source = CIRun(
        id="src-run",
        business_unit_id="bu-1",
        params={"radius_m": 40000, "top_n": 5, "source": "cached"},
        status="succeeded",
        stages={"anchor": "ok", "analyze": "ok"},
        places_calls=0,
        snapshot={
            "competitors": [
                {"place_id": "p1", "name": "Rival", "rating": 4.5, "reviews_count": 10}
            ],
            "analysis_source": "heuristic",
        },
        created_at=datetime.now(timezone.utc),
        finished_at=datetime.now(timezone.utc),
    )
    db = _FakeSessionWithRun(source)

    async def fake_synth(**kwargs):
        assert kwargs["negative_reviews"] == []
        return {
            "competitor_advantages": ["a"],
            "market_vulnerabilities": ["v"],
            "suggested_blog_topics": ["t"],
            "ci_analysis": {"advantages": [], "vulnerabilities": [], "blog_topics": ["t"]},
        }

    monkeypatch.setattr(
        "app.services.openrouter_client.synthesize_ci_insights", fake_synth
    )

    run = await ci_store.reanalyze_latest_run(db, make_bu())

    assert run is not None
    assert run.places_calls == 0
    assert run.params["source"] == "reanalysis"
    assert run.params["reanalyzed_from"] == "src-run"
    assert run.snapshot["analysis_source"] == "ai"
    assert run.snapshot["competitor_advantages"] == ["a"]
    assert run.snapshot["market_vulnerabilities"] == ["v"]


@pytest.mark.asyncio
async def test_reanalyze_returns_none_without_a_succeeded_run():
    from app.services import ci_store

    db = _FakeSessionWithRun(None)
    run = await ci_store.reanalyze_latest_run(db, make_bu())
    assert run is None


@pytest.mark.asyncio
async def test_finish_failure_marks_run_failed():
    from app.models.ci import CIRun
    from app.services.ci_store import finish_failure

    db = _FakeSession()
    run = CIRun(business_unit_id="bu-1", params={}, status="running", stages={}, places_calls=0)
    await finish_failure(db, run, CIErrorCode.QUOTA_EXCEEDED.value)

    assert run.status == "failed"
    assert run.error_code == "quota_exceeded"
    assert run.finished_at is not None


@pytest.mark.asyncio
async def test_finish_success_sanitizes_and_persists_competitors():
    from app.models.ci import CICompetitor, CIRun
    from app.services.ci_store import finish_success

    db = _FakeSession()
    run = CIRun(
        id="run-1",
        business_unit_id="bu-1",
        params={"anchor_lat": -5.723, "anchor_lng": 39.304},
        status="running",
        stages={},
        places_calls=0,
    )
    snapshot = {
        "stages": {"anchor": "ok"},
        "analysis_source": "ai",
        "negative_reviews_pool": [{"text": "raw review"}],
        "competitors": [
            {
                "place_id": "p1",
                "name": "Rival",
                "latitude": -5.72,
                "longitude": 39.30,
                "rating": 4.5,
                "reviews_count": 10,
                "low_rated_reviews": [{"text": "raw review"}],
            }
        ],
    }
    await finish_success(db, run, snapshot, places_calls=1)

    assert run.status == "succeeded"
    assert run.places_calls == 1
    assert "negative_reviews_pool" not in run.snapshot
    assert "low_rated_reviews" not in run.snapshot["competitors"][0]
    persisted = [obj for obj in db.added if isinstance(obj, CICompetitor)]
    assert len(persisted) == 1
    assert persisted[0].place_id == "p1"
    assert persisted[0].distance_m is not None
