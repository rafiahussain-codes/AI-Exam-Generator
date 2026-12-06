"""Provider-independent LLM integration service with initial Gemini support (Phase 6.1)."""

from __future__ import annotations

import json
import logging
import math
import re
import time
from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import httpx

from app.services.exceptions import (
    LLMAuthenticationError,
    LLMConfigurationError,
    LLMError,
    LLMProviderUnavailableError,
    LLMQuotaExceededError,
    LLMRateLimitError,
    LLMResponseError,
    LLMTimeoutError,
)

logger = logging.getLogger(__name__)

_PLACEHOLDER_PREFIXES: tuple[str, ...] = (
    "replace-with",
    "your-",
    "changeme",
    "example",
)


def redact_secrets(text: str, secrets: Iterable[str]) -> str:
    """Replace any configured secret strings inside logs or errors with [REDACTED]."""
    sanitized = str(text)
    for secret in secrets:
        if isinstance(secret, str) and len(secret.strip()) >= 4:
            sanitized = sanitized.replace(secret.strip(), "[REDACTED]")
    return sanitized


def _is_placeholder_secret(api_key: str) -> bool:
    lowered = api_key.strip().lower()
    return not lowered or any(lowered.startswith(prefix) for prefix in _PLACEHOLDER_PREFIXES)


_TRUNCATION_FINISH_REASONS: frozenset[str] = frozenset(
    {"MAX_TOKENS", "LENGTH", "MAX_OUTPUT_TOKENS"}
)
_FENCE_BLOCK_RE = re.compile(r"```(?:[a-zA-Z0-9_-]+)?[ \t]*\r?\n([\s\S]*?)```")
_JSON_SYNTAX_CHAR_RE = re.compile(r"[{}\[\]:]")


def is_truncated_finish_reason(finish_reason: str | None) -> bool:
    """Return True when the upstream provider finish reason indicates token-limit truncation."""
    if not finish_reason:
        return False
    return str(finish_reason).strip().upper() in _TRUNCATION_FINISH_REASONS


def _strip_markdown_code_fences(raw_text: str) -> str:
    """Strip optional ```json ... ``` wrappers around JSON text returned by an LLM."""
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if len(lines) >= 2 and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    return cleaned


def extract_json_from_llm_text(
    raw_text: Any,
    *,
    finish_reason: str | None = None,
    require_object: bool = False,
) -> tuple[Any, dict[str, Any] | None]:
    """Parse raw LLM output supporting markdown fences and surrounding prose while detecting truncation.

    Returns (parsed_value, error_info_dict_or_None). Never repairs malformed or truncated JSON.
    """
    truncated_by_finish = is_truncated_finish_reason(finish_reason)

    if not isinstance(raw_text, str) or not raw_text.strip():
        return None, {
            "code": "empty_response",
            "message": "LLM returned an empty response.",
            "parse_error": "empty_response",
            "is_truncated": truncated_by_finish,
        }

    cleaned = raw_text.strip()
    parsed: Any = None
    parse_succeeded = False
    diag_exc: json.JSONDecodeError | None = None

    # 1. Direct JSON parse
    try:
        parsed = json.loads(cleaned)
        parse_succeeded = True
    except json.JSONDecodeError as exc:
        diag_exc = exc

    # 2. Markdown code fence(s) anywhere in the response
    unclosed_fence = False
    if not parse_succeeded:
        fence_matches = list(_FENCE_BLOCK_RE.finditer(cleaned))
        if fence_matches:
            for match in fence_matches:
                candidate = match.group(1).strip()
                if not candidate:
                    continue
                try:
                    parsed = json.loads(candidate)
                    parse_succeeded = True
                    break
                except json.JSONDecodeError as exc:
                    diag_exc = exc
        elif cleaned.startswith("```"):
            unclosed_fence = True
            stripped_fence = _strip_markdown_code_fences(cleaned)
            if stripped_fence:
                try:
                    json.loads(stripped_fence)
                except json.JSONDecodeError as exc:
                    diag_exc = exc

    # 3. Bare JSON embedded within surrounding explanatory text (scan from FIRST root opener only)
    if not parse_succeeded and not unclosed_fence:
        if require_object:
            first_idx = cleaned.find("{")
        else:
            brace_idx = cleaned.find("{")
            bracket_idx = cleaned.find("[")
            candidates_idx = [i for i in (brace_idx, bracket_idx) if i != -1]
            first_idx = min(candidates_idx) if candidates_idx else -1

        if first_idx != -1:
            decoder = json.JSONDecoder()
            try:
                candidate_obj, end_idx = decoder.raw_decode(cleaned, first_idx)
                trailing = cleaned[end_idx:].strip()
                if not trailing or not _JSON_SYNTAX_CHAR_RE.search(trailing):
                    parsed = candidate_obj
                    parse_succeeded = True
            except json.JSONDecodeError as exc:
                if diag_exc is None or first_idx > 0:
                    diag_exc = exc

    if parse_succeeded:
        if truncated_by_finish:
            return None, {
                "code": "truncated_json",
                "message": (
                    f"LLM output reached token limit (finishReason={finish_reason}) and may be truncated."
                ),
                "parse_error": f"finishReason={finish_reason}",
                "is_truncated": True,
            }
        if require_object and not isinstance(parsed, dict):
            return None, {
                "code": "invalid_root_type",
                "message": "Root JSON value must be an object.",
                "parse_error": f"root_type={type(parsed).__name__}",
                "is_truncated": False,
            }
        return parsed, None

    exc = diag_exc or json.JSONDecodeError("Invalid JSON", cleaned, 0)
    exc_msg_lower = exc.msg.lower()
    looks_truncated_eof = (
        unclosed_fence
        or "unterminated string" in exc_msg_lower
        or (
            cleaned.lstrip().startswith(("{", "[", "```"))
            and exc.pos >= max(0, len(cleaned) - 2)
        )
    )
    is_truncated = truncated_by_finish or looks_truncated_eof

    if is_truncated:
        reason_tag = f"finishReason={finish_reason}" if finish_reason else "incomplete JSON before end of output"
        return None, {
            "code": "truncated_json",
            "message": (
                f"LLM returned truncated JSON output ({reason_tag}; line {exc.lineno}, col {exc.colno}: {exc.msg})."
            ),
            "parse_error": f"{exc.msg} (line {exc.lineno}, col {exc.colno})",
            "is_truncated": True,
        }

    return None, {
        "code": "invalid_json",
        "message": f"LLM returned malformed JSON output (line {exc.lineno}, col {exc.colno}: {exc.msg}).",
        "parse_error": f"{exc.msg} (line {exc.lineno}, col {exc.colno})",
        "is_truncated": False,
    }


@dataclass(frozen=True)
class LLMGenerationRequest:
    """Provider-agnostic text/JSON generation request."""

    prompt: str
    system_prompt: str = ""
    expect_json: bool = False
    temperature: float | None = None
    max_output_tokens: int | None = None
    response_schema: dict[str, Any] | None = None


def _utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def _optional_non_negative_int(value: Any) -> int | None:
    """Return integer token count when present and valid, else None (never fabricate counts)."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int) and value >= 0:
        return value
    return None


def extract_gemini_usage_metadata(
    payload: Any,
    *,
    headers: Mapping[str, str] | None = None,
) -> tuple[LLMUsage, str | None]:
    """Normalize actual usage metadata and request ID across Gemini REST and SDK payload formats."""
    request_id: str | None = None
    usage_raw: Mapping[str, Any] = {}

    if isinstance(payload, Mapping):
        raw_rid = payload.get("responseId") or payload.get("response_id") or payload.get("requestId")
        if raw_rid is not None and str(raw_rid).strip():
            request_id = str(raw_rid).strip()
        raw_meta = payload.get("usageMetadata")
        if not isinstance(raw_meta, Mapping):
            raw_meta = payload.get("usage_metadata")
        if isinstance(raw_meta, Mapping):
            usage_raw = raw_meta
    else:
        raw_rid = getattr(payload, "response_id", None)
        if raw_rid is not None and str(raw_rid).strip():
            request_id = str(raw_rid).strip()
        raw_meta = getattr(payload, "usage_metadata", None)
        if raw_meta is not None:
            usage_raw = {
                "promptTokenCount": getattr(raw_meta, "prompt_token_count", None),
                "candidatesTokenCount": getattr(raw_meta, "candidates_token_count", None),
                "thoughtsTokenCount": getattr(raw_meta, "thoughts_token_count", None),
                "totalTokenCount": getattr(raw_meta, "total_token_count", None),
            }

    if request_id is None and headers is not None:
        hdr_id = headers.get("x-request-id") or headers.get("x-goog-request-id")
        if hdr_id and str(hdr_id).strip():
            request_id = str(hdr_id).strip()

    prompt_tokens = _optional_non_negative_int(
        usage_raw.get("promptTokenCount") if "promptTokenCount" in usage_raw else usage_raw.get("prompt_token_count")
    )
    completion_tokens = _optional_non_negative_int(
        usage_raw.get("candidatesTokenCount")
        if "candidatesTokenCount" in usage_raw
        else usage_raw.get("candidates_token_count")
    )
    thoughts_tokens = _optional_non_negative_int(
        usage_raw.get("thoughtsTokenCount")
        if "thoughtsTokenCount" in usage_raw
        else usage_raw.get("thoughts_token_count")
    )
    total_tokens = _optional_non_negative_int(
        usage_raw.get("totalTokenCount") if "totalTokenCount" in usage_raw else usage_raw.get("total_token_count")
    )

    usage = LLMUsage(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        thoughts_tokens=thoughts_tokens,
        total_tokens=total_tokens,
    )
    return usage, request_id


@dataclass(frozen=True)
class LLMUsage:
    """Actual token accounting reported by an upstream LLM provider when available."""

    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    thoughts_tokens: int | None = None

    @property
    def is_available(self) -> bool:
        return any(
            val is not None
            for val in (
                self.prompt_tokens,
                self.completion_tokens,
                self.thoughts_tokens,
                self.total_tokens,
            )
        )


@dataclass(frozen=True)
class LLMGenerationResponse:
    """Normalized provider-independent LLM response."""

    text: str
    provider: str
    model: str
    attempts: int = 1
    parsed_json: Any = None
    finish_reason: str | None = None
    usage: LLMUsage = field(default_factory=LLMUsage)
    request_id: str | None = None
    timestamp: str = field(default_factory=_utc_now_iso)
    http_status: int | None = None
    attempt_records: tuple[dict[str, Any], ...] = ()


class BaseLLMProvider(ABC):
    """Abstract contract for swappable LLM backend providers."""

    provider_name: str = "base"

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        timeout_seconds: float = 45.0,
        max_retries: int = 2,
        max_output_tokens: int = 8192,
        max_input_chars: int = 24000,
        temperature: float = 0.2,
        backoff_base_seconds: float = 0.5,
    ) -> None:
        cleaned_key = str(api_key or "").strip()
        if _is_placeholder_secret(cleaned_key):
            raise LLMConfigurationError(
                f"LLM API key is missing or still set to a placeholder for provider '{self.provider_name}'."
            )

        cleaned_model = str(model or "").strip()
        if not cleaned_model:
            raise LLMConfigurationError(
                f"LLM model name is required for provider '{self.provider_name}'."
            )

        if not isinstance(timeout_seconds, (int, float)) or isinstance(timeout_seconds, bool) or not math.isfinite(float(timeout_seconds)) or float(timeout_seconds) <= 0:
            raise LLMConfigurationError("LLM timeout_seconds must be greater than 0.")

        if not isinstance(max_retries, int) or isinstance(max_retries, bool) or max_retries < 0 or max_retries > 5:
            raise LLMConfigurationError("LLM max_retries must be an integer between 0 and 5.")

        if not isinstance(max_output_tokens, int) or isinstance(max_output_tokens, bool) or max_output_tokens <= 0:
            raise LLMConfigurationError("LLM max_output_tokens must be greater than 0.")

        if not isinstance(max_input_chars, int) or isinstance(max_input_chars, bool) or max_input_chars <= 0:
            raise LLMConfigurationError("LLM max_input_chars must be greater than 0.")

        if not isinstance(temperature, (int, float)) or isinstance(temperature, bool) or not math.isfinite(float(temperature)) or float(temperature) < 0.0 or float(temperature) > 2.0:
            raise LLMConfigurationError("LLM temperature must be between 0.0 and 2.0.")

        self._api_key = cleaned_key
        self.model = cleaned_model
        self.timeout_seconds = float(timeout_seconds)
        self.max_retries = int(max_retries)
        self.max_output_tokens = int(max_output_tokens)
        self.max_input_chars = int(max_input_chars)
        self.temperature = float(temperature)
        self.backoff_base_seconds = max(0.0, float(backoff_base_seconds))

    def _validate_request(self, req: LLMGenerationRequest) -> tuple[float, int]:
        if not isinstance(req.prompt, str) or not req.prompt.strip():
            raise LLMConfigurationError("LLM prompt must be a non-empty string.")
        total_chars = len(req.prompt) + len(req.system_prompt or "")
        if total_chars > self.max_input_chars:
            raise LLMConfigurationError(
                f"LLM prompt size ({total_chars} chars) exceeds configured limit ({self.max_input_chars} chars)."
            )

        eff_temp = self.temperature if req.temperature is None else float(req.temperature)
        if not math.isfinite(eff_temp) or eff_temp < 0.0 or eff_temp > 2.0:
            raise LLMConfigurationError("LLM request temperature must be between 0.0 and 2.0.")

        eff_tokens = (
            self.max_output_tokens
            if req.max_output_tokens is None
            else int(req.max_output_tokens)
        )
        if eff_tokens <= 0 or eff_tokens > self.max_output_tokens:
            raise LLMConfigurationError(
                f"LLM max_output_tokens must be between 1 and {self.max_output_tokens}."
            )
        return eff_temp, eff_tokens

    def _parse_json_if_expected(
        self,
        text: str,
        expect_json: bool,
        *,
        finish_reason: str | None = None,
    ) -> Any:
        if not expect_json:
            return None
        parsed, err_info = extract_json_from_llm_text(text, finish_reason=finish_reason)
        if err_info is not None:
            raise LLMResponseError(
                err_info["message"],
                details={
                    "error_code": err_info["code"],
                    "parse_error": err_info["parse_error"],
                    "is_truncated": err_info["is_truncated"],
                    "finish_reason": finish_reason,
                    "raw_length": len(text),
                    "raw_text": redact_secrets(text, [self._api_key]),
                },
            )
        return parsed

    @abstractmethod
    def generate(self, req: LLMGenerationRequest) -> LLMGenerationResponse:
        """Execute a prompt against the provider and return a normalized response."""


class GeminiLLMProvider(BaseLLMProvider):
    """Google Gemini REST API adapter using header-based auth and httpx."""

    provider_name: str = "gemini"

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gemini-3.5-flash-lite",
        timeout_seconds: float = 45.0,
        max_retries: int = 2,
        max_output_tokens: int = 8192,
        max_input_chars: int = 24000,
        temperature: float = 0.2,
        backoff_base_seconds: float = 0.5,
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        super().__init__(
            api_key=api_key,
            model=model,
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
            max_output_tokens=max_output_tokens,
            max_input_chars=max_input_chars,
            temperature=temperature,
            backoff_base_seconds=backoff_base_seconds,
        )
        cleaned_base = str(base_url or "").strip().rstrip("/")
        if not cleaned_base.startswith(("https://", "http://")):
            raise LLMConfigurationError("LLM Gemini base_url must be an HTTP(S) URL.")
        self.base_url = cleaned_base
        self._transport = transport

    def _endpoint_url(self) -> str:
        return f"{self.base_url}/models/{self.model}:generateContent"

    def _extract_error_message(self, response: httpx.Response) -> str:
        raw_msg = ""
        try:
            payload = response.json()
            if isinstance(payload, dict):
                err = payload.get("error")
                if isinstance(err, dict):
                    raw_msg = str(err.get("message") or err.get("status") or "")
        except Exception:
            raw_msg = response.text[:300]
        return redact_secrets(raw_msg, [self._api_key]).strip()

    def _map_http_error(self, response: httpx.Response) -> tuple[LLMError, bool]:
        """Convert HTTP error status/body into a domain error and retryable flag."""
        status = response.status_code
        upstream_msg = self._extract_error_message(response)
        lowered = upstream_msg.lower()

        if status in (401, 403):
            return (
                LLMAuthenticationError(
                    "LLM authentication failed. Verify the configured LLM API key."
                ),
                False,
            )

        if status == 402 or (
            status == 429
            and any(kw in lowered for kw in ("quota", "credit", "billing", "insufficient", "exhausted billing"))
        ):
            return (
                LLMQuotaExceededError(
                    "LLM provider quota or credits exceeded."
                ),
                False,
            )

        if status == 429:
            return (
                LLMRateLimitError(
                    "LLM provider rate limit exceeded. Please retry shortly."
                ),
                True,
            )

        if status in (500, 502, 503, 504):
            return (
                LLMProviderUnavailableError(
                    f"LLM provider temporarily unavailable (HTTP {status})."
                ),
                True,
            )

        if status == 404:
            return (
                LLMConfigurationError(
                    f"Configured LLM model '{self.model}' was not found or is no longer available (HTTP 404)."
                ),
                False,
            )

        if 400 <= status < 500:
            return (
                LLMResponseError(
                    f"LLM provider rejected the request (HTTP {status})."
                ),
                False,
            )

        return (
            LLMProviderUnavailableError(
                f"LLM provider returned unexpected HTTP {status}."
            ),
            False,
        )

    def _build_attempt_record(
        self,
        *,
        attempt_number: int,
        request_status: str,
        http_status: int | None = None,
        finish_reason: str | None = None,
        usage: LLMUsage | None = None,
        provider_request_id: str | None = None,
        raw_output_chars: int = 0,
        error_code: str | None = None,
        recorded_at: str | None = None,
    ) -> dict[str, Any]:
        u = usage or LLMUsage()
        return {
            "attempt_number": attempt_number,
            "provider": self.provider_name,
            "model": self.model,
            "provider_request_id": provider_request_id,
            "http_status": http_status,
            "finish_reason": finish_reason,
            "request_status": request_status,
            "prompt_tokens": u.prompt_tokens,
            "candidates_tokens": u.completion_tokens,
            "thoughts_tokens": u.thoughts_tokens,
            "total_tokens": u.total_tokens,
            "raw_output_chars": raw_output_chars,
            "error_code": error_code,
            "recorded_at": recorded_at or _utc_now_iso(),
        }

    def _parse_gemini_body(
        self,
        response: httpx.Response,
        req: LLMGenerationRequest,
        attempts: int,
        prior_attempt_records: list[dict[str, Any]] | None = None,
    ) -> LLMGenerationResponse:
        prior = list(prior_attempt_records or [])
        now_ts = _utc_now_iso()
        try:
            payload = response.json()
        except Exception as exc:
            logger.warning(
                "LLM HTTP response body non-JSON status=%s provider=%s model=%s attempt=%s",
                response.status_code,
                self.provider_name,
                self.model,
                attempts,
            )
            rec = self._build_attempt_record(
                attempt_number=attempts,
                request_status="malformed_json",
                http_status=response.status_code,
                error_code="non_json_http_body",
                recorded_at=now_ts,
            )
            raise LLMResponseError(
                "LLM provider returned non-JSON HTTP response.",
                details={
                    "provider": self.provider_name,
                    "model": self.model,
                    "status_code": response.status_code,
                    "attempts": attempts,
                    "error_code": "non_json_http_body",
                    "timestamp": now_ts,
                    "attempt_records": [*prior, rec],
                },
            ) from exc

        if not isinstance(payload, dict):
            rec = self._build_attempt_record(
                attempt_number=attempts,
                request_status="malformed_json",
                http_status=response.status_code,
                error_code="invalid_envelope",
                recorded_at=now_ts,
            )
            raise LLMResponseError(
                "LLM provider returned an unexpected response envelope.",
                details={
                    "provider": self.provider_name,
                    "model": self.model,
                    "status_code": response.status_code,
                    "attempts": attempts,
                    "error_code": "invalid_envelope",
                    "timestamp": now_ts,
                    "attempt_records": [*prior, rec],
                },
            )

        usage, request_id = extract_gemini_usage_metadata(payload, headers=response.headers)
        usage_dict = {
            "prompt_tokens": usage.prompt_tokens,
            "completion_tokens": usage.completion_tokens,
            "thoughts_tokens": usage.thoughts_tokens,
            "total_tokens": usage.total_tokens,
        }

        prompt_feedback = payload.get("promptFeedback")
        if isinstance(prompt_feedback, dict) and prompt_feedback.get("blockReason"):
            block_reason = prompt_feedback.get("blockReason")
            logger.warning(
                "LLM prompt blocked provider=%s model=%s status=%s block_reason=%s prompt_tokens=%s",
                self.provider_name,
                self.model,
                response.status_code,
                block_reason,
                usage.prompt_tokens,
            )
            rec = self._build_attempt_record(
                attempt_number=attempts,
                request_status="blocked",
                http_status=response.status_code,
                finish_reason=str(block_reason),
                usage=usage,
                provider_request_id=request_id,
                error_code="blocked",
                recorded_at=now_ts,
            )
            raise LLMResponseError(
                f"LLM prompt was blocked by provider safety filters ({block_reason}).",
                details={
                    "provider": self.provider_name,
                    "model": self.model,
                    "status_code": response.status_code,
                    "finish_reason": str(block_reason),
                    "attempts": attempts,
                    "usage": usage_dict,
                    "request_id": request_id,
                    "timestamp": now_ts,
                    "raw_length": 0,
                    "error_code": "blocked",
                    "attempt_records": [*prior, rec],
                },
            )

        candidates = payload.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            logger.warning(
                "LLM returned no candidates provider=%s model=%s status=%s prompt_tokens=%s",
                self.provider_name,
                self.model,
                response.status_code,
                usage.prompt_tokens,
            )
            rec = self._build_attempt_record(
                attempt_number=attempts,
                request_status="empty_response",
                http_status=response.status_code,
                usage=usage,
                provider_request_id=request_id,
                error_code="empty_response",
                recorded_at=now_ts,
            )
            raise LLMResponseError(
                "LLM provider returned no candidate completions.",
                details={
                    "provider": self.provider_name,
                    "model": self.model,
                    "status_code": response.status_code,
                    "attempts": attempts,
                    "usage": usage_dict,
                    "request_id": request_id,
                    "timestamp": now_ts,
                    "raw_length": 0,
                    "error_code": "empty_response",
                    "attempt_records": [*prior, rec],
                },
            )

        first = candidates[0] if isinstance(candidates[0], dict) else {}
        finish_reason = first.get("finishReason")
        finish_reason_str = str(finish_reason) if finish_reason is not None else None
        content = first.get("content") if isinstance(first.get("content"), dict) else {}
        parts = content.get("parts") if isinstance(content.get("parts"), list) else []

        # Ignore internal thinking parts (thought=True) so reasoning text never corrupts JSON output
        text_segments = [
            str(part.get("text"))
            for part in parts
            if isinstance(part, dict) and part.get("text") is not None and not part.get("thought")
        ]
        combined_text = "".join(text_segments).strip()
        raw_length = len(combined_text)

        if not combined_text:
            logger.warning(
                "LLM empty completion provider=%s model=%s status=%s finish_reason=%s tokens=(prompt=%s, completion=%s, thoughts=%s, total=%s) raw_length=0",
                self.provider_name,
                self.model,
                response.status_code,
                finish_reason_str,
                usage.prompt_tokens,
                usage.completion_tokens,
                usage.thoughts_tokens,
                usage.total_tokens,
            )
            rec = self._build_attempt_record(
                attempt_number=attempts,
                request_status="empty_response",
                http_status=response.status_code,
                finish_reason=finish_reason_str,
                usage=usage,
                provider_request_id=request_id,
                raw_output_chars=0,
                error_code="empty_response",
                recorded_at=now_ts,
            )
            raise LLMResponseError(
                f"LLM provider returned empty content (finishReason={finish_reason_str}).",
                details={
                    "provider": self.provider_name,
                    "model": self.model,
                    "status_code": response.status_code,
                    "finish_reason": finish_reason_str,
                    "is_truncated": is_truncated_finish_reason(finish_reason_str),
                    "attempts": attempts,
                    "usage": usage_dict,
                    "request_id": request_id,
                    "timestamp": now_ts,
                    "raw_length": 0,
                    "raw_text": "",
                    "error_code": "empty_response",
                    "parse_error": "empty_response",
                    "attempt_records": [*prior, rec],
                },
            )

        try:
            parsed_json = self._parse_json_if_expected(
                combined_text,
                req.expect_json,
                finish_reason=finish_reason_str,
            )
        except LLMResponseError as exc:
            err_details = dict(exc.details)
            req_stat = "truncated" if err_details.get("is_truncated") else "malformed_json"
            rec = self._build_attempt_record(
                attempt_number=attempts,
                request_status=req_stat,
                http_status=response.status_code,
                finish_reason=finish_reason_str,
                usage=usage,
                provider_request_id=request_id,
                raw_output_chars=raw_length,
                error_code=str(err_details.get("error_code") or "invalid_json"),
                recorded_at=now_ts,
            )
            err_details.update(
                {
                    "provider": self.provider_name,
                    "model": self.model,
                    "status_code": response.status_code,
                    "finish_reason": finish_reason_str,
                    "attempts": attempts,
                    "usage": usage_dict,
                    "request_id": request_id,
                    "timestamp": now_ts,
                    "raw_length": raw_length,
                    "attempt_records": [*prior, rec],
                }
            )
            logger.warning(
                "LLM response parsing failed provider=%s model=%s status=%s finish_reason=%s is_truncated=%s tokens=(prompt=%s, completion=%s, thoughts=%s, total=%s) raw_length=%s parse_error=%s",
                self.provider_name,
                self.model,
                response.status_code,
                finish_reason_str,
                err_details.get("is_truncated"),
                usage.prompt_tokens,
                usage.completion_tokens,
                usage.thoughts_tokens,
                usage.total_tokens,
                raw_length,
                redact_secrets(str(err_details.get("parse_error") or exc.message), [self._api_key]),
            )
            raise LLMResponseError(exc.message, details=err_details) from exc

        logger.info(
            "LLM response received provider=%s model=%s status=%s finish_reason=%s tokens=(prompt=%s, completion=%s, thoughts=%s, total=%s) raw_length=%s expect_json=%s request_id=%s",
            self.provider_name,
            self.model,
            response.status_code,
            finish_reason_str,
            usage.prompt_tokens,
            usage.completion_tokens,
            usage.thoughts_tokens,
            usage.total_tokens,
            raw_length,
            req.expect_json,
            request_id,
        )

        success_rec = self._build_attempt_record(
            attempt_number=attempts,
            request_status="success",
            http_status=response.status_code,
            finish_reason=finish_reason_str,
            usage=usage,
            provider_request_id=request_id,
            raw_output_chars=raw_length,
            recorded_at=now_ts,
        )

        return LLMGenerationResponse(
            text=combined_text,
            parsed_json=parsed_json,
            provider=self.provider_name,
            model=self.model,
            attempts=attempts,
            finish_reason=finish_reason_str,
            usage=usage,
            request_id=request_id,
            timestamp=now_ts,
            http_status=response.status_code,
            attempt_records=(*prior, success_rec),
        )

    def generate(self, req: LLMGenerationRequest) -> LLMGenerationResponse:
        eff_temp, eff_tokens = self._validate_request(req)

        body: dict[str, Any] = {
            "contents": [
                {"role": "user", "parts": [{"text": req.prompt}]}
            ],
            "generationConfig": {
                "temperature": eff_temp,
                "maxOutputTokens": eff_tokens,
            },
        }
        if req.expect_json:
            body["generationConfig"]["responseMimeType"] = "application/json"
            if isinstance(req.response_schema, Mapping):
                body["generationConfig"]["responseSchema"] = dict(req.response_schema)
        if req.system_prompt and req.system_prompt.strip():
            body["systemInstruction"] = {
                "parts": [{"text": req.system_prompt.strip()}]
            }

        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self._api_key,
        }
        client_kwargs: dict[str, Any] = {"timeout": self.timeout_seconds}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport

        total_attempts = self.max_retries + 1
        last_error: LLMError | None = None
        attempt_records: list[dict[str, Any]] = []

        with httpx.Client(**client_kwargs) as client:
            for attempt_idx in range(total_attempts):
                attempt_num = attempt_idx + 1
                try:
                    response = client.post(
                        self._endpoint_url(),
                        headers=headers,
                        json=body,
                    )
                except httpx.TimeoutException as exc:
                    safe_exc = redact_secrets(str(exc), [self._api_key])
                    logger.warning(
                        "LLM timeout on provider=%s model=%s attempt=%s/%s: %s",
                        self.provider_name,
                        self.model,
                        attempt_num,
                        total_attempts,
                        safe_exc,
                    )
                    attempt_records.append(
                        self._build_attempt_record(
                            attempt_number=attempt_num,
                            request_status="timeout",
                            error_code="timeout",
                        )
                    )
                    last_error = LLMTimeoutError(
                        f"LLM provider request timed out after {self.timeout_seconds}s.",
                        details={"attempt_records": list(attempt_records)},
                    )
                    if attempt_num < total_attempts:
                        self._sleep_backoff(attempt_idx)
                        continue
                    raise last_error from exc
                except httpx.RequestError as exc:
                    safe_exc = redact_secrets(str(exc), [self._api_key])
                    logger.error(
                        "LLM transport error on provider=%s model=%s attempt=%s/%s: %s",
                        self.provider_name,
                        self.model,
                        attempt_num,
                        total_attempts,
                        safe_exc,
                    )
                    attempt_records.append(
                        self._build_attempt_record(
                            attempt_number=attempt_num,
                            request_status="transport_error",
                            error_code="transport_error",
                        )
                    )
                    last_error = LLMProviderUnavailableError(
                        "Unable to reach upstream LLM provider.",
                        details={"attempt_records": list(attempt_records)},
                    )
                    if attempt_num < total_attempts:
                        self._sleep_backoff(attempt_idx)
                        continue
                    raise last_error from exc

                if response.status_code == 200:
                    return self._parse_gemini_body(
                        response,
                        req,
                        attempt_num,
                        prior_attempt_records=attempt_records,
                    )

                mapped_err, retryable = self._map_http_error(response)
                upstream_safe_msg = self._extract_error_message(response)
                attempt_records.append(
                    self._build_attempt_record(
                        attempt_number=attempt_num,
                        request_status="http_error",
                        http_status=response.status_code,
                        error_code=f"http_{response.status_code}",
                    )
                )
                mapped_err.details["attempt_records"] = list(attempt_records)
                logger.error(
                    "LLM HTTP error status=%s provider=%s model=%s attempt=%s/%s detail=%s",
                    response.status_code,
                    self.provider_name,
                    self.model,
                    attempt_num,
                    total_attempts,
                    upstream_safe_msg or "(none)",
                )
                last_error = mapped_err
                if retryable and attempt_num < total_attempts:
                    self._sleep_backoff(attempt_idx)
                    continue
                raise mapped_err

        raise last_error or LLMProviderUnavailableError(
            "LLM request failed.",
            details={"attempt_records": list(attempt_records)},
        )

    def _sleep_backoff(self, attempt_idx: int) -> None:
        if self.backoff_base_seconds > 0:
            time.sleep(self.backoff_base_seconds * (2 ** attempt_idx))


_PROVIDER_REGISTRY: dict[str, type[BaseLLMProvider]] = {
    "gemini": GeminiLLMProvider,
}


def register_llm_provider(name: str, provider_cls: type[BaseLLMProvider]) -> None:
    """Register a BaseLLMProvider implementation under a normalized provider name."""
    cleaned = str(name or "").strip().lower()
    if not cleaned:
        raise LLMConfigurationError("Provider name cannot be empty.")
    if not isinstance(provider_cls, type) or not issubclass(provider_cls, BaseLLMProvider):
        raise LLMConfigurationError("provider_cls must subclass BaseLLMProvider.")
    _PROVIDER_REGISTRY[cleaned] = provider_cls


def list_supported_providers() -> list[str]:
    """Return registered LLM provider identifiers."""
    return sorted(_PROVIDER_REGISTRY.keys())


def create_llm_provider(
    *,
    provider_name: str,
    api_key: str,
    model: str,
    timeout_seconds: float = 45.0,
    max_retries: int = 2,
    max_output_tokens: int = 4096,
    max_input_chars: int = 24000,
    temperature: float = 0.2,
    **provider_kwargs: Any,
) -> BaseLLMProvider:
    """Instantiate a configured LLM provider without binding callers to one vendor."""
    cleaned = str(provider_name or "").strip().lower()
    if not cleaned:
        raise LLMConfigurationError("LLM_PROVIDER is not configured.")
    provider_cls = _PROVIDER_REGISTRY.get(cleaned)
    if provider_cls is None:
        raise LLMConfigurationError(
            f"Unsupported LLM provider '{cleaned}'. Supported: {', '.join(list_supported_providers())}."
        )
    return provider_cls(
        api_key=api_key,
        model=model,
        timeout_seconds=timeout_seconds,
        max_retries=max_retries,
        max_output_tokens=max_output_tokens,
        max_input_chars=max_input_chars,
        temperature=temperature,
        **provider_kwargs,
    )


def get_llm_provider_from_config(config: Mapping[str, Any]) -> BaseLLMProvider:
    """Construct an LLM provider from Flask app.config values."""
    provider_name = str(config.get("LLM_PROVIDER") or "").strip().lower()
    extra_kwargs: dict[str, Any] = {}
    if provider_name == "gemini" and config.get("LLM_GEMINI_BASE_URL"):
        extra_kwargs["base_url"] = str(config["LLM_GEMINI_BASE_URL"])

    return create_llm_provider(
        provider_name=provider_name,
        api_key=str(config.get("LLM_API_KEY") or ""),
        model=str(config.get("LLM_MODEL") or ""),
        timeout_seconds=float(config.get("LLM_TIMEOUT_SECONDS", 45.0)),
        max_retries=int(config.get("LLM_MAX_RETRIES", 2)),
        max_output_tokens=int(config.get("LLM_MAX_OUTPUT_TOKENS", 8192)),
        max_input_chars=int(config.get("LLM_MAX_INPUT_CHARS", 24000)),
        temperature=float(config.get("LLM_TEMPERATURE", 0.2)),
        **extra_kwargs,
    )


def get_llm_provider_status(config: Mapping[str, Any]) -> dict[str, Any]:
    """Return safe, secret-free LLM provider readiness metadata for API/UI diagnostics."""
    provider_name = str(config.get("LLM_PROVIDER") or "").strip().lower()
    model = str(config.get("LLM_MODEL") or "").strip()
    api_key = str(config.get("LLM_API_KEY") or "").strip()

    configured = bool(
        provider_name
        and provider_name in _PROVIDER_REGISTRY
        and model
        and not _is_placeholder_secret(api_key)
    )
    return {
        "configured": configured,
        "provider": provider_name or None,
        "model": model or None,
        "timeout_seconds": float(config.get("LLM_TIMEOUT_SECONDS", 45.0)),
        "max_retries": int(config.get("LLM_MAX_RETRIES", 2)),
        "max_output_tokens": int(config.get("LLM_MAX_OUTPUT_TOKENS", 8192)),
        "max_input_chars": int(config.get("LLM_MAX_INPUT_CHARS", 24000)),
        "temperature": float(config.get("LLM_TEMPERATURE", 0.2)),
        "supported_providers": list_supported_providers(),
    }
