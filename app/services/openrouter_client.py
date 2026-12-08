"""Asynchronous client for OpenRouter LLM synthesis."""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List

import httpx

from app.core.config import settings

logger = logging.getLogger("mugogo.openrouter")


async def synthesize_ci_insights(
    business_context: dict,
    competitors: List[dict],
    negative_reviews: List[dict],
) -> Dict[str, Any]:
    """Send business context, competitors, and negative reviews to OpenRouter; return structured insights."""
    from app.services.ci_errors import LLMUnavailable

    if not settings.openrouter_api_key:
        raise LLMUnavailable("OPENROUTER_API_KEY is not configured")

    base_url = (settings.openrouter_base_url or "https://openrouter.ai/api/v1").rstrip("/")

    headers = {
        "Authorization": f"Bearer {settings.openrouter_api_key}",
        "HTTP-Referer": "https://engine.mugogoinc.com",
        "X-Title": "Mugogo Competitive Intelligence",
        "Content-Type": "application/json",
    }

    system_prompt = (
        "You are an elite local market & competitive intelligence strategist. "
        "Analyze the client business, discovered local competitors, and competitor low-rated reviews. "
        "Return ONLY a valid JSON object with exact keys:\n"
        "- 'competitor_advantages': list of 3-5 concise strings describing where rivals currently outperform or excel.\n"
        "- 'market_vulnerabilities': list of 3-5 actionable pitch wedges / market gaps the client can exploit.\n"
        "- 'suggested_blog_topics': list of 3-5 high-intent local SEO blog titles targeting competitor weaknesses."
    )

    user_payload = {
        "client_business": business_context,
        "competitors_summary": [
            {
                "name": c.get("name"),
                "rating": c.get("rating"),
                "reviews_count": c.get("reviews_count"),
                "socials": list((c.get("social_links") or {}).keys()),
            }
            for c in (competitors or [])
        ],
        "competitor_negative_reviews": (negative_reviews or [])[:25],
    }

    payload = {
        "model": settings.ai_model_slug,
        "response_format": {"type": "json_object"},
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(user_payload)},
        ],
    }

    import asyncio as _asyncio
    from app.schemas.ci import CIAnalysis

    last_error = "unknown"
    for attempt in range(3):
        try:
            async with httpx.AsyncClient(timeout=45.0) as client:
                resp = await client.post(f"{base_url}/chat/completions", headers=headers, json=payload)
                if resp.status_code != 200:
                    last_error = f"HTTP {resp.status_code}: {resp.text[:200]}"
                    logger.error(f"OpenRouter API error {resp.status_code}: {resp.text}")
                else:
                    content = resp.json()["choices"][0]["message"]["content"]
                    analysis = CIAnalysis.model_validate_json(content)
                    return {
                        "competitor_advantages": [i.summary for i in analysis.advantages],
                        "market_vulnerabilities": [i.summary for i in analysis.vulnerabilities],
                        "suggested_blog_topics": analysis.blog_topics,
                        "ci_analysis": analysis.model_dump(),
                    }
        except LLMUnavailable:
            raise
        except Exception as e:
            last_error = f"{type(e).__name__}: {e}"
            logger.warning(f"OpenRouter attempt {attempt + 1} failed: {e}")
        if attempt < 2:
            await _asyncio.sleep(2 ** attempt)

    raise LLMUnavailable(f"OpenRouter synthesis failed after 3 attempts: {last_error}")