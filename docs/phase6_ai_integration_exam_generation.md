# ExamCraft AI — Phase 6: AI Integration & Exam Generation

**Organization:** Alams Schooling Pakistan  
**Status:** In Progress — **Phase 6.1 Complete & Verified** (Phases 6.2–6.7 Pending)

---

## Phase 6.1 — Provider-Independent LLM Integration

### 1. Architecture & Provider Choice
- **Initial Provider:** Google Gemini (`gemini`) REST API (`https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent`) via `httpx` (already installed in `backend/.venv`, adding zero new pip dependencies).
- **Model Selected:** `gemini-3.5-flash-lite` (verified live against Gemini API after real-API verification identified `gemini-2.5-flash` returning HTTP `404` as deprecated for new users).
- **Provider Independence:** Implemented [`BaseLLMProvider`](../backend/app/services/llm_service.py) abstract contract, `LLMGenerationRequest` / `LLMGenerationResponse` / `LLMUsage` dataclasses, provider registry (`register_llm_provider`, `list_supported_providers`), and config-driven factory (`create_llm_provider`, `get_llm_provider_from_config`) so future providers can be plugged in without changing callers.

### 2. Files Created & Modified (Phase 6.1)
- **Created:** [`backend/app/services/llm_service.py`](../backend/app/services/llm_service.py)
- **Created:** [`tests/test_phase6_llm_service.py`](../tests/test_phase6_llm_service.py)
- **Modified:** [`backend/app/services/exceptions.py`](../backend/app/services/exceptions.py) (`LLMError`, `LLMConfigurationError`, `LLMAuthenticationError`, `LLMRateLimitError`, `LLMQuotaExceededError`, `LLMTimeoutError`, `LLMProviderUnavailableError`, `LLMResponseError`)
- **Modified:** [`backend/app/config.py`](../backend/app/config.py) (`LLM_*` configuration settings)
- **Modified:** [`backend/.env`](../backend/.env) & [`backend/.env.example`](../backend/.env.example)

### 3. Environment Variables (No Secrets Stored in Docs)
- `LLM_PROVIDER` (`gemini`)
- `LLM_API_KEY` (secret, loaded from `.env`, passed via `x-goog-api-key` HTTP header rather than URL query params)
- `LLM_MODEL` (`gemini-3.5-flash-lite`)
- `LLM_TIMEOUT_SECONDS` (`45`)
- `LLM_MAX_RETRIES` (`2`)
- `LLM_MAX_OUTPUT_TOKENS` (`4096`)
- `LLM_MAX_INPUT_CHARS` (`24000`)
- `LLM_TEMPERATURE` (`0.2`)

### 4. Security, Limits & Error Handling
- **Secret Redaction:** `redact_secrets()` strips any configured API key from upstream error bodies, exception strings, and logger records before logging or returning JSON responses; `get_llm_provider_status()` never returns `api_key`.
- **Token & Input Limits:** Enforces `max_input_chars` before sending requests and sets `generationConfig.maxOutputTokens` and `temperature` on upstream calls.
- **Controlled Retries:** Retries with exponential backoff only on transient rate limits (`429` without quota/billing exhaustion), server unavailability (`500`, `502`, `503`, `504`), timeouts, and transport errors. Authentication (`401`/`403`), quota/billing exhaustion (`402` or quota `429`), deprecated/missing model (`404`), and malformed responses fail immediately.

### 5. Phase 6.1 Verification Results
- **Unit & Config Integration Suite (`tests/test_phase6_llm_service.py` with `httpx.MockTransport`):** `8` passed, `0` failed (`LLMServiceUnitTestCase`: 7, `LLMServiceIntegrationTestCase`: 1) covering custom provider swapping, invalid config rejection, `x-goog-api-key` headers, `max_input_chars`, code-fence JSON parsing, non-retried `401` + secret redaction in logs/exceptions, transient `429` retry recovery, exhausted `429` rate limit vs `RESOURCE_EXHAUSTED` quota/billing credits, timeouts, `503` unavailability, `404` deprecated/missing model, malformed JSON/empty candidates, and secret-free `get_llm_provider_status()`.
- **Full Regression Suite (`python -m unittest discover -s tests -v`):** Executed across all 9 test modules; verified `53` passed, `0` failed.
- **Real Gemini API Verification (Non-Mocked):** Executed live call through `get_llm_provider_from_config(app.config)` to `generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent` -> `HTTP 200 OK`, `attempts=1`, `finishReason="STOP"`, `usage={prompt_tokens: 37, completion_tokens: 48, total_tokens: 85}`, valid `parsed_json`, zero key exposure.
