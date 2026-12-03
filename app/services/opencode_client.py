"""Asynchronous client for the Beam Contributor (OpenCode gateway) LLM."""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List

import httpx

from app.core.config import settings

logger = logging.getLogger("mugogo.beam")


async def analyze_reviews_with_beam(negative_reviews: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Send cached negative reviews to Beam Contributor and return structured insights."""
    api_key = settings.opencode_api_key
    if not api_key:
        logger.warning("OPENCODE_API_KEY is missing in settings. Falling back to deterministic analysis.")
        return {}

    base_url = (settings.opencode_base_url or "https://opencode.ai/inference/go/openai/v1").rstrip("/")
    model_slug = settings.ai_model_slug or "opencode-go/beam-contributor"

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    payload = {
        "model": model_slug,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are a competitive intelligence strategist. Analyze competitor negative reviews "
                    "and output valid JSON with keys: 'competitor_advantages' (list of strings), "
                    "'market_vulnerabilities' (list of strings), and 'suggested_blog_topics' (list of strings)."
                ),
            },
            {
                "role": "user",
                "content": f"Analyze these competitor pain points: {json.dumps((negative_reviews or [])[:25])}",
            },
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0.2,
    }

    try:
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(f"{base_url}/chat/completions", json=payload, headers=headers)
            if resp.status_code != 200:
                logger.error(f"OpenCode Gateway error {resp.status_code}: {resp.text}")
                return {}
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
            return json.loads(content)
    except Exception as e:
        logger.error(f"Beam LLM synthesis failed: {e}")
        return {}