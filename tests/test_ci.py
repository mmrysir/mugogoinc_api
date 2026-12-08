"""Quota-free unit tests for the Competitive Intelligence pipeline (Slice A)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.ci_errors import CIError, CIErrorCode, LLMUnavailable
from app.services.ci_readiness import check_readiness


def make_bu(**kwargs) -> SimpleNamespace:
    defaults = dict(
        latitude=-6.1,
        longitude=39.3,
        primary_type="spa",
        country_code="TZ",
        city="Zanzibar",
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
