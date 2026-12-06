"""Phase 6.1 TDD unit and integration tests for provider-independent LLM service."""

from __future__ import annotations

import json
import logging
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app
from app.services.exceptions import (
    LLMAuthenticationError,
    LLMConfigurationError,
    LLMProviderUnavailableError,
    LLMQuotaExceededError,
    LLMRateLimitError,
    LLMResponseError,
    LLMTimeoutError,
)
from app.services.llm_service import (
    BaseLLMProvider,
    GeminiLLMProvider,
    LLMGenerationRequest,
    LLMGenerationResponse,
    create_llm_provider,
    get_llm_provider_from_config,
    get_llm_provider_status,
    redact_secrets,
    register_llm_provider,
)


def _gemini_success_payload(text: str, *, finish_reason: str = "STOP") -> dict:
    return {
        "candidates": [
            {
                "content": {"parts": [{"text": text}], "role": "model"},
                "finishReason": finish_reason,
            }
        ],
        "usageMetadata": {
            "promptTokenCount": 42,
            "candidatesTokenCount": 18,
            "totalTokenCount": 60,
        },
    }


def _mock_transport(handler):
    return httpx.MockTransport(handler)


class LLMServiceUnitTestCase(unittest.TestCase):
    """Unit tests covering provider abstraction, Gemini adapter, retries, limits, errors, and redaction."""

    def test_provider_abstraction_supports_swappable_custom_provider(self) -> None:
        class _DummyProvider(BaseLLMProvider):
            provider_name = "dummy_test"

            def generate(self, req: LLMGenerationRequest) -> LLMGenerationResponse:
                return LLMGenerationResponse(
                    text='{"ok": true}',
                    parsed_json={"ok": True},
                    provider=self.provider_name,
                    model=self.model,
                    attempts=1,
                )

        register_llm_provider("dummy_test", _DummyProvider)
        provider = create_llm_provider(
            provider_name="dummy_test",
            api_key="dummy-key-123",
            model="dummy-v1",
        )
        res = provider.generate(LLMGenerationRequest(prompt="Hello", expect_json=True))
        self.assertEqual(res.provider, "dummy_test")
        self.assertEqual(res.parsed_json, {"ok": True})

    def test_configuration_validation_rejects_missing_or_invalid_settings(self) -> None:
        with self.assertRaises(LLMConfigurationError):
            create_llm_provider(provider_name="", api_key="secret", model="gemini-2.5-flash")
        with self.assertRaises(LLMConfigurationError):
            create_llm_provider(provider_name="unknown_llm", api_key="secret", model="m")
        with self.assertRaises(LLMConfigurationError):
            create_llm_provider(provider_name="gemini", api_key="", model="gemini-2.5-flash")
        with self.assertRaises(LLMConfigurationError):
            create_llm_provider(provider_name="gemini", api_key="replace-with-your-key", model="gemini-2.5-flash")
        with self.assertRaises(LLMConfigurationError):
            create_llm_provider(provider_name="gemini", api_key="secret", model="", timeout_seconds=10)
        with self.assertRaises(LLMConfigurationError):
            create_llm_provider(provider_name="gemini", api_key="secret", model="gemini-2.5-flash", timeout_seconds=0)
        with self.assertRaises(LLMConfigurationError):
            create_llm_provider(provider_name="gemini", api_key="secret", model="gemini-2.5-flash", max_retries=-1)
        with self.assertRaises(LLMConfigurationError):
            create_llm_provider(provider_name="gemini", api_key="secret", model="gemini-2.5-flash", max_output_tokens=0)

    def test_gemini_request_format_headers_limits_and_json_fences(self) -> None:
        captured: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["headers"] = dict(request.headers)
            captured["body"] = json.loads(request.content.decode("utf-8"))
            return httpx.Response(
                200,
                json=_gemini_success_payload('```json\n{"questions": [1, 2]}\n```'),
            )

        provider = GeminiLLMProvider(
            api_key="AIzaTestKeySecretValue",
            model="gemini-2.5-flash",
            timeout_seconds=15,
            max_retries=1,
            max_output_tokens=1024,
            max_input_chars=200,
            temperature=0.2,
            transport=_mock_transport(handler),
        )

        # Prompt exceeding max_input_chars is rejected before HTTP call
        with self.assertRaises(LLMConfigurationError):
            provider.generate(LLMGenerationRequest(prompt="x" * 201))

        res = provider.generate(
            LLMGenerationRequest(
                prompt="Return JSON array.",
                system_prompt="You output JSON only.",
                expect_json=True,
            )
        )
        # Key must pass in header, never query string URL
        self.assertNotIn("AIzaTestKeySecretValue", captured["url"])
        self.assertEqual(captured["headers"].get("x-goog-api-key"), "AIzaTestKeySecretValue")
        self.assertEqual(captured["body"]["generationConfig"]["maxOutputTokens"], 1024)
        self.assertEqual(captured["body"]["generationConfig"]["responseMimeType"], "application/json")
        self.assertEqual(captured["body"]["systemInstruction"]["parts"][0]["text"], "You output JSON only.")
        self.assertEqual(res.parsed_json, {"questions": [1, 2]})
        self.assertEqual(res.usage.total_tokens, 60)

    def test_authentication_error_does_not_retry_and_redacts_secret(self) -> None:
        calls = {"count": 0}
        secret = "AIzaUltraSecretAuthLeak999"

        def handler(request: httpx.Request) -> httpx.Response:
            calls["count"] += 1
            return httpx.Response(
                401,
                json={"error": {"message": f"Invalid API key provided: {secret}"}},
            )

        provider = GeminiLLMProvider(
            api_key=secret,
            model="gemini-2.5-flash",
            max_retries=2,
            transport=_mock_transport(handler),
        )
        with self.assertLogs("app.services.llm_service", level=logging.ERROR) as log_cm:
            with self.assertRaises(LLMAuthenticationError) as exc_ctx:
                provider.generate(LLMGenerationRequest(prompt="Hi"))

        self.assertEqual(calls["count"], 1)
        self.assertNotIn(secret, exc_ctx.exception.message)
        self.assertNotIn(secret, "\n".join(log_cm.output))
        self.assertIn("[REDACTED]", redact_secrets(f"leak {secret}", [secret]))

    def test_retries_on_rate_limit_then_succeeds_or_raises_exhausted(self) -> None:
        attempts = {"n": 0}

        def flaky_handler(request: httpx.Request) -> httpx.Response:
            attempts["n"] += 1
            if attempts["n"] < 2:
                return httpx.Response(429, json={"error": {"message": "Rate limit exceeded"}})
            return httpx.Response(200, json=_gemini_success_payload('{"ok": "recovered"}'))

        provider = GeminiLLMProvider(
            api_key="test-key",
            model="gemini-2.5-flash",
            max_retries=2,
            backoff_base_seconds=0.0,
            transport=_mock_transport(flaky_handler),
        )
        res = provider.generate(LLMGenerationRequest(prompt="Retry test", expect_json=True))
        self.assertEqual(res.attempts, 2)
        self.assertEqual(res.parsed_json, {"ok": "recovered"})

        # Exhausted rate limit raises LLMRateLimitError
        always_429 = GeminiLLMProvider(
            api_key="test-key",
            model="gemini-2.5-flash",
            max_retries=1,
            backoff_base_seconds=0.0,
            transport=_mock_transport(lambda r: httpx.Response(429, json={"error": {"message": "Too many requests"}})),
        )
        with self.assertRaises(LLMRateLimitError):
            always_429.generate(LLMGenerationRequest(prompt="Rate limit"))

    def test_quota_credit_exhaustion_mapped_cleanly(self) -> None:
        calls = {"n": 0}

        def quota_handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            return httpx.Response(
                429,
                json={"error": {"status": "RESOURCE_EXHAUSTED", "message": "Quota exceeded for billing credits."}},
            )

        provider = GeminiLLMProvider(
            api_key="test-key",
            model="gemini-2.5-flash",
            max_retries=2,
            backoff_base_seconds=0.0,
            transport=_mock_transport(quota_handler),
        )
        with self.assertRaises(LLMQuotaExceededError):
            provider.generate(LLMGenerationRequest(prompt="Quota test"))
        self.assertEqual(calls["n"], 1)

    def test_timeout_unavailable_and_malformed_responses(self) -> None:
        def timeout_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timed out reading from upstream")

        timeout_provider = GeminiLLMProvider(
            api_key="test-key",
            model="gemini-2.5-flash",
            max_retries=1,
            backoff_base_seconds=0.0,
            transport=_mock_transport(timeout_handler),
        )
        with self.assertRaises(LLMTimeoutError):
            timeout_provider.generate(LLMGenerationRequest(prompt="Timeout"))

        unavail_provider = GeminiLLMProvider(
            api_key="test-key",
            model="gemini-2.5-flash",
            max_retries=1,
            backoff_base_seconds=0.0,
            transport=_mock_transport(lambda r: httpx.Response(503, json={"error": {"message": "Backend unavailable"}})),
        )
        with self.assertRaises(LLMProviderUnavailableError):
            unavail_provider.generate(LLMGenerationRequest(prompt="Unavailable"))

        bad_json_provider = GeminiLLMProvider(
            api_key="test-key",
            model="gemini-2.5-flash",
            max_retries=0,
            transport=_mock_transport(lambda r: httpx.Response(200, json=_gemini_success_payload("not valid json {"))),
        )
        with self.assertRaises(LLMResponseError):
            bad_json_provider.generate(LLMGenerationRequest(prompt="Bad JSON", expect_json=True))

        empty_cand_provider = GeminiLLMProvider(
            api_key="test-key",
            model="gemini-2.5-flash",
            max_retries=0,
            transport=_mock_transport(lambda r: httpx.Response(200, json={"candidates": []})),
        )
        with self.assertRaises(LLMResponseError):
            empty_cand_provider.generate(LLMGenerationRequest(prompt="Empty"))

        missing_model_provider = GeminiLLMProvider(
            api_key="test-key",
            model="deprecated-model",
            max_retries=0,
            transport=_mock_transport(lambda r: httpx.Response(404, json={"error": {"message": "Model not found"}})),
        )
        with self.assertRaises(LLMConfigurationError):
            missing_model_provider.generate(LLMGenerationRequest(prompt="Missing model"))


class LLMServiceIntegrationTestCase(unittest.TestCase):
    """Integration tests with Flask Config, create_app(), safe status helper, and error redaction."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.secret = "AIzaSuperSecretIntegrationKey777"
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": self.root / "database" / "test_examcraft.db",
                "STORAGE_DIR": self.root / "storage",
                "VECTOR_STORE_DIR": self.root / "vector_store",
                "LLM_PROVIDER": "gemini",
                "LLM_API_KEY": self.secret,
                "LLM_MODEL": "gemini-2.5-flash",
                "LLM_TIMEOUT_SECONDS": 25,
                "LLM_MAX_RETRIES": 1,
                "LLM_MAX_OUTPUT_TOKENS": 2048,
                "LLM_MAX_INPUT_CHARS": 12000,
                "LLM_TEMPERATURE": 0.2,
            }
        )

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_status_and_provider_from_app_config_never_expose_api_key(self) -> None:
        status = get_llm_provider_status(self.app.config)
        self.assertTrue(status["configured"])
        self.assertEqual(status["provider"], "gemini")
        self.assertEqual(status["model"], "gemini-2.5-flash")
        self.assertNotIn("api_key", status)
        self.assertNotIn(self.secret, json.dumps(status))

        provider = get_llm_provider_from_config(self.app.config)
        self.assertEqual(provider.provider_name, "gemini")
        self.assertEqual(provider.model, "gemini-2.5-flash")

        # When API key is missing in config, status safely reports unconfigured and factory raises LLMConfigurationError
        unconfigured = dict(self.app.config)
        unconfigured["LLM_API_KEY"] = ""
        unconfigured_status = get_llm_provider_status(unconfigured)
        self.assertFalse(unconfigured_status["configured"])
        with self.assertRaises(LLMConfigurationError):
            get_llm_provider_from_config(unconfigured)


if __name__ == "__main__":
    unittest.main()
