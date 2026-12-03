"""Asynchronous client for the Beam Contributor (OpenCode gateway) LLM."""

from __future__ import annotations

import json
import logging
import os
from typing import Any, Dict, List

import httpx

logger = logging.getLogger("mugogo.beam")


async def analyze_reviews_with_beam(negative_reviews: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Send cached negative reviews to Beam Contributor and return structured insights."""
    api_key = os.getenv("OPENCODE_API_KEY")
    base_url = os.getenv("OPENCODE_BASE_URL", "https://opencode.ai/inference/go/openai/v1")
    model_slug = os.getenv("AI_MODEL_SLUG", "beam-contributor")

    if not api_key:
        logger.warning("OPENCODE_API_KEY is missing. Falling back to deterministic analysis.")
        return {}

    reviews_text = "\n".join(
        [f"- [{r.get('rating', 3)}★] {r.get('text', '')}" for r in (negative_reviews or [])[:20]]
    )
    if not reviews_text.strip():
        return {}

    prompt = f"""
    You are an expert AEO and SEO local marketing strategist.
    Analyze the following competitor negative/constructive customer reviews:
    {reviews_text}

    Return a clean, valid JSON object with the following keys:
    1. "market_vulnerabilities": A list of 3 specific operational pitch wedges or service gaps we can exploit.
    2. "competitor_advantages": A list of 2 prevailing competitor strengths observed in the market.
    3. "suggested_blog_topics": A list of 2 SEO blog article titles targeting these exact customer pain points.
    """

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    payload = {
        "model": model_slug,
        "messages": [
            {"role": "system", "content": "You are a precise marketing data analyst that outputs strictly valid JSON objects."},
            {"role": "user", "content": prompt},
        ],
        "response_format": {"type": "json_object"},
    }

    async with httpx.AsyncClient(timeout=45.0) as client:
        try:
            response = await client.post(f"{base_url}/chat/completions", headers=headers, json=payload)
            if response.status_code == 200:
                data = response.json()
                content = data["choices"][0]["message"]["content"]
                return json.loads(content)
            else:
                logger.error(f"Beam Contributor API error [{response.status_code}]: {response.text}")
                return {}
        except Exception as e:
            logger.exception(f"Failed to communicate with Beam Contributor: {e}")
            return {}