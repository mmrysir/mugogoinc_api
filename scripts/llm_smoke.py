"""OpenCode LLM smoke test (never prints the API key).

Usage on the server (after .env is written):

    PYTHONPATH=. python scripts/llm_smoke.py --models-only
    PYTHONPATH=. python scripts/llm_smoke.py

``--models-only`` verifies ``OPENCODE_BASE_URL`` + ``OPENCODE_API_KEY`` and
that ``AI_MODEL_SLUG`` exists. It makes no completion call, so it still passes
when the Go usage window is exhausted.

The full run compares the configured flash model against ``deepseek-v4-pro``
and validates every response with ``CIAnalysis``.
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from app.core.config import settings
from app.services.ci_errors import CIError
from app.services.opencode_client import list_models, synthesize_ci_insights


def _mask_base(url: str | None) -> str:
    return (url or "(unset)").rstrip("/")


def _pick_flash(available: list[str]) -> str:
    # The documented slug is ``deepseek-v4-flash``; the catalog currently
    # exposes ``deepseek-v4.1-flash``. Prefer the documented one if present.
    for candidate in ("deepseek-v4-flash", "deepseek-v4.1-flash"):
        if candidate in available:
            return candidate
    return settings.ai_model_slug


async def main(models_only: bool) -> int:
    print(f"OpenCode base URL: {_mask_base(settings.opencode_base_url)}")
    print(f"Configured model:   {settings.ai_model_slug}")
    print(f"API key configured: {bool(settings.opencode_api_key)}")

    try:
        models = await list_models()
    except CIError as exc:
        print(f"ERROR: {exc.code.value}: {exc.detail}")
        return 1

    print(f"Models available:   {len(models)}")
    if settings.ai_model_slug not in models:
        print(f"ERROR: configured model {settings.ai_model_slug!r} is not in /models")
        return 1
    print(f"Configured model present: yes")

    if models_only:
        return 0

    flash = _pick_flash(models)
    candidates = [flash]
    if "deepseek-v4-pro" in models and "deepseek-v4-pro" not in candidates:
        candidates.append("deepseek-v4-pro")

    business = {
        "id": "smoke-test",
        "name": "Smoke Test Spa",
        "city": "Nungwi",
        "industry": "spa",
    }
    competitors = [
        {"name": "Rival A", "rating": 4.6, "reviews_count": 120},
        {"name": "Rival B", "rating": 4.2, "reviews_count": 80},
    ]
    reviews = [{"theme": "slow service", "summary": "guests waited long", "evidence_count": 3}]

    failures = 0
    original = settings.ai_model_slug
    for model in candidates:
        settings.ai_model_slug = model
        print(f"\n-- {model} --")
        try:
            result = await synthesize_ci_insights(business, competitors, reviews)
        except CIError as exc:
            failures += 1
            print(f"FAILED: {exc.code.value}: {exc.detail}")
            continue
        finally:
            settings.ai_model_slug = original

        print(f"advantages:    {len(result.get('competitor_advantages') or [])}")
        print(f"vulnerabilities: {len(result.get('market_vulnerabilities') or [])}")
        print(f"blog_topics:   {len(result.get('suggested_blog_topics') or [])}")
        print("CIAnalysis validation: ok")

    return 1 if failures == len(candidates) else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--models-only", action="store_true")
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.models_only)))
