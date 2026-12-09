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
    from app.services import opencode_client

    monkeypatch.setattr(opencode_client.settings, "opencode_api_key", None)
    monkeypatch.setattr(opencode_client.settings, "opencode_base_url", "https://example.test/v1")
    with pytest.raises(LLMUnavailable):
        await opencode_client.synthesize_ci_insights({}, [], [])


@pytest.mark.asyncio
async def test_synthesize_missing_base_url_raises_llm_unavailable(monkeypatch):
    from app.services import opencode_client

    monkeypatch.setattr(opencode_client.settings, "opencode_api_key", "test-key")
    monkeypatch.setattr(opencode_client.settings, "opencode_base_url", None)
    with pytest.raises(LLMUnavailable):
        await opencode_client.synthesize_ci_insights({}, [], [])


def test_extract_json_strips_code_fences():
    from app.services.opencode_client import _extract_json

    assert _extract_json('```json\n{"a": 1}\n```') == '{"a": 1}'
    assert _extract_json('Here you go:\n{"a": 1}\nThanks') == '{"a": 1}'


def test_json_mode_error_detection():
    from app.services.opencode_client import _looks_like_json_mode_error

    assert _looks_like_json_mode_error(400, "response_format is not supported")
    assert not _looks_like_json_mode_error(400, "bad model")
    assert not _looks_like_json_mode_error(429, "quota")


@pytest.mark.asyncio
async def test_synthesize_falls_back_when_json_mode_unsupported(monkeypatch):
    from app.services import opencode_client

    monkeypatch.setattr(opencode_client.settings, "opencode_api_key", "test-key")
    monkeypatch.setattr(opencode_client.settings, "opencode_base_url", "https://example.test/v1")
    monkeypatch.setattr(opencode_client.settings, "ai_model_slug", "deepseek-v4.1-flash")

    calls = []

    class _Resp:
        def __init__(self, status_code, body):
            self.status_code = status_code
            self._body = body
            self.text = body

        def json(self):
            import json

            return json.loads(self._body)

    async def fake_post(base_url, api_key, session_id, payload):
        calls.append(dict(payload))
        if "response_format" in payload:
            return _Resp(400, '{"error":"response_format is not supported"}')
        return _Resp(
            200,
            '{"choices":[{"message":{"content":"```json\\n{\\"vulnerabilities\\":[],\\"advantages\\":[],\\"blog_topics\\":[\\"t\\"]}\\n```"}}]}',
        )

    monkeypatch.setattr(opencode_client, "_post_chat", fake_post)

    result = await opencode_client.synthesize_ci_insights({"id": "bu-1"}, [], [])

    assert "response_format" in calls[0]
    assert "response_format" not in calls[1]
    assert result["suggested_blog_topics"] == ["t"]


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


# ── Slice B: DB-backed failed-run-preserves-last-good ─────────────────────────


@pytest.mark.asyncio
async def test_failed_run_preserves_last_good_run(monkeypatch):
    """A quota failure writes a new failed row and never touches the last good run.

    This is the core behaviour of the rebuild: ``/ci/latest`` must keep serving
    the previous succeeded snapshot (marked ``stale``) while Google quota is
    exhausted.
    """
    from datetime import datetime, timedelta, timezone

    import app.models  # noqa: F401  (register every table before create_all)
    from app.core.database import AsyncSessionLocal, Base, engine
    from app.models.business_unit import BusinessUnit
    from app.models.ci import CIRun
    from app.models.organization import Organization
    from app.services import ci_store, competitors
    from app.services.ci_errors import CIError, CIErrorCode

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    now = datetime.now(timezone.utc)
    old = now - timedelta(days=13)
    params = {
        "radius_m": 10000,
        "top_n": 5,
        "primary_type": "spa",
        "ci_keyword": None,
        "anchor_lat": -5.728,
        "anchor_lng": 39.31,
        "source": "google",
    }

    async with AsyncSessionLocal() as db:
        db.add(Organization(id="org-1", name="Test Org"))
        db.add(
            BusinessUnit(
                id="bu-1",
                organization_id="org-1",
                name="Waridi",
                owner_whatsapp_number="+255700000000",
                owner_email="owner@example.com",
                latitude=-5.728,
                longitude=39.31,
                primary_type="spa",
                country_code="TZ",
                city="Nungwi",
                extra_metadata={"coordinate_source": "manual"},
            )
        )
        db.add(
            CIRun(
                id="good-run",
                business_unit_id="bu-1",
                params=dict(params),
                status="succeeded",
                stages={"anchor": "ok"},
                places_calls=1,
                snapshot={
                    "competitors": [{"name": "Last Good Rival", "distance_m": 1000}],
                    "analysis_source": "heuristic",
                },
                created_at=old,
                finished_at=old,
            )
        )
        db.add(
            CIRun(
                id="bad-run",
                business_unit_id="bu-1",
                params=dict(params),
                status="running",
                stages={},
                places_calls=0,
                created_at=now,
            )
        )
        await db.commit()

    async def fake_core(*args, **kwargs):
        raise CIError(CIErrorCode.QUOTA_EXCEEDED, "Google quota exhausted")

    monkeypatch.setattr(competitors, "_ci_core", fake_core)

    await ci_store.execute_ci_run_job("bad-run", "bu-1", 10000, 5)

    async with AsyncSessionLocal() as db:
        bad = await db.get(CIRun, "bad-run")
        good = await db.get(CIRun, "good-run")
        bu = await db.get(BusinessUnit, "bu-1")

        assert bad.status == "failed"
        assert bad.error_code == "quota_exceeded"

        assert good.status == "succeeded"
        assert good.snapshot["competitors"][0]["name"] == "Last Good Rival"

        cached = await ci_store.find_cached_run(db, bu, params)
        assert cached is not None and cached.id == "good-run"

        payload = ci_store.run_to_payload(cached, 10000, 5)
        assert payload["stale"] is True
        assert payload["needs_refresh"] is False
        assert payload["data"][0]["name"] == "Last Good Rival"


@pytest.mark.asyncio
async def test_gbp_place_id_conflict_is_detected():
    """A place_id bound to one BU cannot be bound to another (visiondrill fix)."""
    import app.models  # noqa: F401
    from app.core.database import AsyncSessionLocal, Base, engine
    from app.models.business_unit import BusinessUnit
    from app.models.organization import Organization
    from app.services.ci_integrity import find_gbp_conflict

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    async with AsyncSessionLocal() as db:
        db.add(Organization(id="org-2", name="Test Org 2"))
        db.add_all(
            [
                BusinessUnit(
                    id="bu-a",
                    organization_id="org-2",
                    name="Waridi",
                    owner_whatsapp_number="+255700000001",
                    owner_email="a@example.com",
                    google_business_place_id="ChIJshared",
                ),
                BusinessUnit(
                    id="bu-b",
                    organization_id="org-2",
                    name="visiondrill",
                    owner_whatsapp_number="+254700000001",
                    owner_email="b@example.com",
                    google_business_place_id="ChIJshared",
                ),
            ]
        )
        await db.commit()

        other = await find_gbp_conflict(db, "ChIJshared", exclude_bu_id="bu-b")
        assert other is not None and other.id == "bu-a"
        # Clearing / unset ids are never conflicts.
        assert await find_gbp_conflict(db, None, exclude_bu_id="bu-b") is None


def test_sanitize_snapshot_strips_matrix_review_text():
    """The legacy audit_runner path must not persist review excerpts either."""
    from app.services.ci_store import sanitize_snapshot

    snapshot = {
        "negative_reviews_pool": [{"text": "raw review"}],
        "competitor_matrix": [
            {"name": "Rival", "low_rated_reviews": [{"text": "raw review"}]}
        ],
    }
    clean = sanitize_snapshot(snapshot)
    assert "negative_reviews_pool" not in clean
    assert "low_rated_reviews" not in clean["competitor_matrix"][0]


@pytest.mark.asyncio
async def test_backfill_ci_snapshots_is_idempotent_and_prunes_duplicates():
    """Re-running the migration must not create rows; duplicate artifacts are pruned.

    Real CI runs keep rewriting the legacy snapshot's ``last_fetched_at``, so
    the migration dedupes per Business Unit and keeps the earliest run (the
    true original timestamp).
    """
    import importlib.util
    from datetime import datetime, timezone
    from pathlib import Path

    from sqlalchemy import select

    import app.models  # noqa: F401
    from app.core.database import AsyncSessionLocal, Base, engine
    from app.models.business_unit import BusinessUnit
    from app.models.ci import CIRun
    from app.models.organization import Organization

    spec = importlib.util.spec_from_file_location(
        "backfill_ci_snapshots",
        Path(__file__).resolve().parents[1] / "scripts" / "backfill_ci_snapshots.py",
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    original = datetime(2026, 11, 26, 19, 5, 54, tzinfo=timezone.utc)
    duplicate = datetime(2026, 12, 9, 0, 33, 19, tzinfo=timezone.utc)
    legacy_snapshot = {
        "competitive_intelligence": {
            "last_fetched_at": duplicate.isoformat(),
            "audited_at": duplicate.isoformat(),
            "competitors": [{"name": "Rival", "distance_m": 1000}],
        }
    }

    async with AsyncSessionLocal() as db:
        db.add(Organization(id="org-bf", name="Backfill Org"))
        db.add(
            BusinessUnit(
                id="bu-bf",
                organization_id="org-bf",
                name="Waridi",
                owner_whatsapp_number="+255700000009",
                owner_email="bf@example.com",
                latitude=-5.728,
                longitude=39.31,
                primary_type="spa",
                country_code="TZ",
                city="Nungwi",
                extra_metadata={"coordinate_source": "gbp"},
                digital_footprint_metrics=legacy_snapshot,
            )
        )
        db.add_all(
            [
                CIRun(
                    id="legacy-old",
                    business_unit_id="bu-bf",
                    params={"legacy_fetched_at": original.isoformat(), "source": "cached"},
                    status="succeeded",
                    stages={},
                    places_calls=0,
                    snapshot=legacy_snapshot,
                    created_at=original,
                    finished_at=original,
                ),
                CIRun(
                    id="legacy-dup",
                    business_unit_id="bu-bf",
                    params={"legacy_migrated": True, "source": "cached"},
                    status="succeeded",
                    stages={},
                    places_calls=0,
                    snapshot=legacy_snapshot,
                    created_at=duplicate,
                    finished_at=duplicate,
                ),
            ]
        )
        await db.commit()

    await module.main(True)

    async with AsyncSessionLocal() as db:
        runs = (await db.execute(select(CIRun))).scalars().all()
        assert [r.id for r in runs] == ["legacy-old"]
        assert runs[0].created_at.replace(tzinfo=timezone.utc) == original


# ── Coordinate provenance: UI save must mark the anchor manual ────────────────


async def _seed_bu_with_coords(org_id: str, bu_id: str) -> None:
    """Seed a BU whose coords already equal the value the owner will re-save.

    Mirrors beach holiday: coordinates present but ``coordinate_source`` is
    ``unknown``, so readiness blocks CI until a manual save promotes it.
    """
    import app.models  # noqa: F401
    from app.core.database import AsyncSessionLocal, Base, engine
    from app.models.business_unit import BusinessUnit
    from app.models.organization import Organization

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    async with AsyncSessionLocal() as db:
        db.add(Organization(id=org_id, name="Coord Org"))
        db.add(
            BusinessUnit(
                id=bu_id,
                organization_id=org_id,
                name="beach holiday",
                owner_whatsapp_number="+255700000010",
                owner_email="bh@example.com",
                latitude=-5.8758493,
                longitude=39.3478609,
                primary_type="tour_operator",
                country_code="TZ",
                city="Zanzibar",
                extra_metadata={"coordinate_source": "unknown", "ci_geocode_pending": True},
            )
        )
        await db.commit()


def _super_admin() -> "object":
    from app.models.user import User, UserRole

    return User(
        id="admin-coord",
        email="admin-coord@example.com",
        name="Coord Admin",
        hashed_password="x",
        role=UserRole.SUPER_ADMIN,
        is_approved=True,
        is_frozen=False,
    )


async def _assert_manual(bu_id: str) -> None:
    from app.core.database import AsyncSessionLocal
    from app.models.business_unit import BusinessUnit
    from app.services.ci_readiness import check_readiness

    async with AsyncSessionLocal() as db:
        bu = await db.get(BusinessUnit, bu_id)
        meta = bu.extra_metadata or {}
        assert bu.latitude == pytest.approx(-5.8758493)
        assert bu.longitude == pytest.approx(39.3478609)
        assert meta.get("coordinate_source") == "manual"
        assert meta.get("ci_geocode_pending") is False
        blockers, _warnings = check_readiness(bu)
        assert "coordinates" not in blockers


@pytest.mark.asyncio
async def test_tenant_patch_persists_manual_coordinate_source():
    """The Edit Profile modal calls PATCH /organizations/{org}/business-units/{id}."""
    from app.core.database import AsyncSessionLocal
    from app.routers.business_unit_audits import update_business_unit_full_profile
    from app.schemas.business_unit import BusinessUnitUpdate

    await _seed_bu_with_coords("org-coord-tenant", "bu-coord-tenant")

    async with AsyncSessionLocal() as db:
        await update_business_unit_full_profile(
            "org-coord-tenant",
            "bu-coord-tenant",
            BusinessUnitUpdate(latitude=-5.8758493, longitude=39.3478609),
            db,
            _super_admin(),
        )

    await _assert_manual("bu-coord-tenant")


@pytest.mark.asyncio
async def test_patch_business_unit_persists_manual_coordinate_source():
    from app.core.database import AsyncSessionLocal
    from app.routers.business_units import update_business_unit
    from app.schemas.business_unit import BusinessUnitUpdate

    await _seed_bu_with_coords("org-coord-patch", "bu-coord-patch")

    async with AsyncSessionLocal() as db:
        await update_business_unit(
            "bu-coord-patch",
            BusinessUnitUpdate(latitude=-5.8758493, longitude=39.3478609),
            db,
            _super_admin(),
        )

    await _assert_manual("bu-coord-patch")


@pytest.mark.asyncio
async def test_put_profile_persists_manual_coordinate_source():
    from app.core.database import AsyncSessionLocal
    from app.routers.business_units import update_business_unit_profile
    from app.schemas.business_unit import BusinessUnitUpdate

    await _seed_bu_with_coords("org-coord-put", "bu-coord-put")

    async with AsyncSessionLocal() as db:
        await update_business_unit_profile(
            "bu-coord-put",
            BusinessUnitUpdate(latitude=-5.8758493, longitude=39.3478609),
            db,
            _super_admin(),
        )

    await _assert_manual("bu-coord-put")
