"""Typed error codes for the Competitive Intelligence pipeline."""

from __future__ import annotations

from enum import Enum


class CIErrorCode(str, Enum):
    NOT_READY = "not_ready"
    QUOTA_EXCEEDED = "quota_exceeded"
    ZERO_RESULTS = "zero_results"
    API_ERROR = "api_error"
    LLM_UNAVAILABLE = "llm_unavailable"


class CIError(Exception):
    def __init__(self, code: CIErrorCode, detail: str = ""):
        self.code = code
        self.detail = detail
        super().__init__(f"{code.value}: {detail}")


class LLMUnavailable(CIError):
    """Raised when the LLM client is not configured or the call fails."""

    def __init__(self, detail: str = "LLM is not available"):
        super().__init__(CIErrorCode.LLM_UNAVAILABLE, detail)
