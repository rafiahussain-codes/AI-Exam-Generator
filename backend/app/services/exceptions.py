"""Domain and API exception types for clean HTTP error responses."""

from __future__ import annotations

from typing import Any


class ApiError(Exception):
    """Base application error translated into structured JSON responses."""

    status_code: int = 400
    error: str = "Bad Request"

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        error: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if status_code is not None:
            self.status_code = status_code
        if error is not None:
            self.error = error
        self.details = details or {}


class ValidationError(ApiError):
    """Raised when request payload validation fails."""

    status_code = 400
    error = "Validation Error"


class NotFoundError(ApiError):
    """Raised when a requested resource does not exist."""

    status_code = 404
    error = "Not Found"


class LLMError(ApiError):
    """Base error for provider-independent LLM integration failures."""

    status_code = 502
    error = "LLM Provider Error"


class LLMConfigurationError(LLMError):
    """Raised when LLM provider configuration or input limits are invalid."""

    status_code = 503
    error = "LLM Configuration Error"


class LLMAuthenticationError(LLMError):
    """Raised when the upstream LLM provider rejects authentication credentials."""

    status_code = 502
    error = "LLM Authentication Error"


class LLMRateLimitError(LLMError):
    """Raised when the upstream LLM provider enforces request rate limits."""

    status_code = 429
    error = "LLM Rate Limit Exceeded"


class LLMQuotaExceededError(LLMError):
    """Raised when provider credits, billing quota, or usage allowance is exhausted."""

    status_code = 402
    error = "LLM Quota Exceeded"


class LLMTimeoutError(LLMError):
    """Raised when an upstream LLM provider call times out."""

    status_code = 504
    error = "LLM Request Timeout"


class LLMProviderUnavailableError(LLMError):
    """Raised when an upstream LLM provider is unreachable or returns server errors."""

    status_code = 503
    error = "LLM Provider Unavailable"


class LLMResponseError(LLMError):
    """Raised when the LLM provider returns empty, blocked, or malformed output."""

    status_code = 502
    error = "Malformed LLM Response"
