"""Asynchronous client for OpenCode LLM synthesis.

This is the single LLM client for the API. It speaks the OpenAI-compatible
Chat Completions API exposed by OpenCode Zen / Go:

    POST {OPENCODE_BASE_URL}/chat/completions

``OPENCODE_BASE_URL`` is environment-specific (``.../zen/v1`` or
``.../zen/go/v1``) and is never hardcoded. Go requires a stable
``x-opencode-session`` header so Console can route the conversation and reuse
its prompt cache.

The API key is read from Settings and is never logged or echoed.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from typing import Any, Dict, List, Optional

import httpx

from app.core.config import settings
from app.schemas.ci import CIAnalysis

logger = logging.getLogger("mugogo.opencode")

_SESSION_PREFIX = "ses_mugogo_ci_"
_FENCE_RE = re.compile(
    r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE
)


class _JSONModeUnsupported(Exception):
    """Internal signal: retry without ``response_format``."""


def _base_url() -> str:
    from app.services.ci_errors import LLMUnavailable

    base = (settings.opencode_base_url or "").strip().rstrip("/")
    if not base:
        raise LLMUnavailable("OPENCODE_BASE_URL is not configured")
    return base


def _api_key() -> str:
    from app.services.ci_errors import LLMUnavailable

    key = (settings.opencode_api_key or "").strip()
    if not key:
        raise LLMUnavailable("OPENCODE_API_KEY is not configured")
    return key


def _session_id(business_context: dict) -> str:
    """Stable per-business session id (reuses Console prompt cache)."""
    seed = str(
        business_context.get("id")
        or business_context.get("business_unit_id")
        or business_context.get("name")
        or "ci"
    )
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:24]
    return f"{_SESSION_PREFIX}{digest}"


def _extract_json(content: str) -> str:
    """Strip Markdown code fences / prose around a JSON object."""
    text = (content or "").strip()
    match = _FENCE_RE.match(text)
    if match:
        text = match.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end != -1 and end > start:
        text = text[start : end + 1]
    return text


def _system_prompt() -> str:
    return (
        "You are an elite local market & competitive intelligence strategist. "
        "Analyze the client business, discovered local competitors, and any "
        "competitor low-rated review themes. "
        "Return ONLY a valid JSON object (no prose, no Markdown fences) with "
        "exactly these keys:\n"
        "- 'vulnerabilities': list of 1-3 objects, each with 'theme' (short "
        "label), 'summary' (one actionable sentence), 'evidence_count' "
        "(integer), and 'competitors' (list of competitor names).\n"
        "- 'advantages': list of 1-3 objects in the same shape, describing "
        "where rivals currently outperform or excel.\n"
        "- 'blog_topics': list of 1-5 high-intent local SEO blog titles "
        "targeting competitor weaknesses.\n"
        "Use an empty list when the evidence is insufficient; never invent "
        "review text."
    )


def _user_payload(
    business_context: dict, competitors: List[dict], negative_reviews: List[dict]
) -> dict:
    return {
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


def _payload(
    business_context: dict,
    competitors: List[dict],
    negative_reviews: List[dict],
    json_mode: bool,
) -> dict:
    payload: Dict[str, Any] = {
        "model": settings.ai_model_slug,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": _system_prompt()},
            {
                "role": "user",
                "content": json.dumps(
                    _user_payload(business_context, competitors, negative_reviews)
                ),
            },
        ],
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    return payload


def _looks_like_json_mode_error(status_code: int, body: str) -> bool:
    if status_code not in (400, 404, 415, 422):
        return False
    lowered = (body or "").lower()
    return "response_format" in lowered or "json_object" in lowered or "json mode" in lowered


def _parse_analysis(content: str) -> CIAnalysis:
    return CIAnalysis.model_validate_json(_extract_json(content))


async def _post_chat(
    base_url: str,
    api_key: str,
    session_id: str,
    payload: dict,
) -> httpx.Response:
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "x-opencode-session": session_id,
    }
    async with httpx.AsyncClient(timeout=60.0) as client:
        return await client.post(
            f"{base_url}/chat/completions", headers=headers, json=payload
        )


async def synthesize_ci_insights(
    business_context: dict,
    competitors: List[dict],
    negative_reviews: List[dict],
) -> Dict[str, Any]:
    """Send business context and competitors to OpenCode; return structured insights.

    Tries ``response_format={"type": "json_object"}`` first. If the selected
    model rejects it, falls back to prompt-only JSON (code fences are stripped
    before parsing). Every response is validated with :class:`CIAnalysis`.
    """
    from app.services.ci_errors import LLMUnavailable

    api_key = _api_key()
    base_url = _base_url()
    session_id = _session_id(business_context)

    json_mode = True
    last_error = "unknown"
    for attempt in range(3):
        try:
            resp = await _post_chat(
                base_url,
                api_key,
                session_id,
                _payload(business_context, competitors, negative_reviews, json_mode),
            )
            body = resp.text or ""
            if resp.status_code != 200:
                if json_mode and _looks_like_json_mode_error(resp.status_code, body):
                    # The model/endpoint does not support json_object. Retry the
                    # same attempt without it (prompt still demands JSON).
                    json_mode = False
                    logger.info(
                        "OpenCode model %s does not support response_format; "
                        "falling back to prompt-only JSON",
                        settings.ai_model_slug,
                    )
                    continue
                last_error = f"HTTP {resp.status_code}: {body[:200]}"
                logger.error(
                    "OpenCode API error %s for model %s: %s",
                    resp.status_code,
                    settings.ai_model_slug,
                    body[:300],
                )
            else:
                try:
                    data = resp.json()
                    content = data["choices"][0]["message"]["content"]
                except (KeyError, IndexError, TypeError, ValueError) as exc:
                    last_error = f"malformed response: {type(exc).__name__}"
                    logger.warning("OpenCode malformed response: %s", exc)
                else:
                    analysis = _parse_analysis(content)
                    return {
                        "competitor_advantages": [
                            i.summary for i in analysis.advantages
                        ],
                        "market_vulnerabilities": [
                            i.summary for i in analysis.vulnerabilities
                        ],
                        "suggested_blog_topics": analysis.blog_topics,
                        "ci_analysis": analysis.model_dump(),
                    }
        except LLMUnavailable:
            raise
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            logger.warning(
                "OpenCode attempt %s failed for model %s: %s",
                attempt + 1,
                settings.ai_model_slug,
                exc,
            )
        if attempt < 2:
            await asyncio.sleep(2**attempt)

    raise LLMUnavailable(
        f"OpenCode synthesis failed after 3 attempts (model={settings.ai_model_slug}): "
        f"{last_error}"
    )


async def list_models() -> List[str]:
    """Return the model slugs exposed by the configured OpenCode base URL.

    Used by ``scripts/llm_smoke.py``. Never logs the key.
    """
    api_key = _api_key()
    base_url = _base_url()
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(
            f"{base_url}/models",
            headers={"Authorization": f"Bearer {api_key}"},
        )
    if resp.status_code != 200:
        raise LLMUnavailable(f"OpenCode /models returned HTTP {resp.status_code}")
    data = resp.json()
    return [m.get("id") for m in data.get("data", []) if m.get("id")]


__all__ = ["synthesize_ci_insights", "list_models"]
