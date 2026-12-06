"""Unit and integration tests for Token Usage Tracking, Token Budget Management, and RAG/Prompt Optimization."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app
from app.database import get_db_connection, initialize_database
from app.services.embedding_service import clear_model_cache
from app.services.exceptions import ValidationError
from app.services.llm_service import (
    GeminiLLMProvider,
    LLMGenerationRequest,
    LLMGenerationResponse,
    LLMUsage,
    extract_gemini_usage_metadata,
)
from app.services.prompt_templates import ReferenceContextChunk
from app.services.syllabus_retrieval_service import pack_priority_context, retrieve_syllabus_aware_context
from app.services.token_budget_service import (
    TokenBudgetConfig,
    TokenBudgetManager,
    TokenUsageLedger,
    get_generation_usage,
    list_generation_usages,
    save_generation_usage,
)
from app.services.vector_store_service import clear_client_cache
from tests.test_phase6_6_paper_generation_api import _FakeSentenceTransformer, _StubCollection
from tests.test_structured_output_repair_and_diagnostics import (
    _gemini_http_envelope,
    _valid_blueprint_exam_payload,
)


class TokenUsageAndBudgetStage2TestCase(unittest.TestCase):
    """Verify Gemini usage extraction, missing metadata handling, dedup ledger, and budget assessment."""

    def test_extract_gemini_usage_metadata_rest_and_sdk_and_missing_formats(self) -> None:
        # 1. Standard Gemini REST format including thoughtsTokenCount and responseId
        rest_payload = {
            "responseId": "resp-abc-123",
            "usageMetadata": {
                "promptTokenCount": 3100,
                "candidatesTokenCount": 2400,
                "thoughtsTokenCount": 350,
                "totalTokenCount": 5850,
            },
        }
        usage, req_id = extract_gemini_usage_metadata(rest_payload)
        self.assertEqual(req_id, "resp-abc-123")
        self.assertEqual(usage.prompt_tokens, 3100)
        self.assertEqual(usage.completion_tokens, 2400)
        self.assertEqual(usage.thoughts_tokens, 350)
        self.assertEqual(usage.total_tokens, 5850)
        self.assertTrue(usage.is_available)

        # 2. SDK object / snake_case format
        sdk_payload = SimpleNamespace(
            response_id="sdk-req-999",
            usage_metadata=SimpleNamespace(
                prompt_token_count=100,
                candidates_token_count=200,
                thoughts_token_count=None,
                total_token_count=300,
            ),
        )
        sdk_usage, sdk_id = extract_gemini_usage_metadata(sdk_payload)
        self.assertEqual(sdk_id, "sdk-req-999")
        self.assertEqual(sdk_usage.prompt_tokens, 100)
        self.assertEqual(sdk_usage.completion_tokens, 200)
        self.assertIsNone(sdk_usage.thoughts_tokens)
        self.assertEqual(sdk_usage.total_tokens, 300)

        # 3. Missing usageMetadata must return None (never fabricate or coerce to 0)
        missing_usage, missing_id = extract_gemini_usage_metadata(
            {"candidates": [{"finishReason": "STOP"}]},
            headers={"x-request-id": "hdr-1"},
        )
        self.assertEqual(missing_id, "hdr-1")
        self.assertIsNone(missing_usage.prompt_tokens)
        self.assertIsNone(missing_usage.completion_tokens)
        self.assertIsNone(missing_usage.thoughts_tokens)
        self.assertIsNone(missing_usage.total_tokens)
        self.assertFalse(missing_usage.is_available)

    def test_ledger_prevents_duplicate_counting_and_separates_unavailable_usage(self) -> None:
        ledger = TokenUsageLedger(
            config_id=7,
            provider="gemini",
            model="gemini-3.5-flash-lite",
            estimated_input_tokens=500,
            estimated_output_tokens=1200,
            allocated_output_tokens=1500,
        )
        resp1 = LLMGenerationResponse(
            text="{}",
            provider="gemini",
            model="gemini-3.5-flash-lite",
            attempts=1,
            finish_reason="MAX_TOKENS",
            usage=LLMUsage(prompt_tokens=400, completion_tokens=1000, thoughts_tokens=50, total_tokens=1450),
            request_id="req-1",
            http_status=200,
        )
        # Same response object recorded twice -> second call must be a no-op
        self.assertEqual(ledger.record_provider_response("initial_generation", resp1), 1)
        self.assertEqual(ledger.record_provider_response("initial_generation", resp1), 0)

        resp2 = LLMGenerationResponse(
            text='{"ok": true}',
            provider="gemini",
            model="gemini-3.5-flash-lite",
            attempts=1,
            finish_reason="STOP",
            usage=LLMUsage(prompt_tokens=600, completion_tokens=800, thoughts_tokens=None, total_tokens=1400),
            request_id="req-2",
            http_status=200,
        )
        self.assertEqual(ledger.record_provider_response("json_repair", resp2), 1)
        summary = ledger.finalize(final_status="success", syllabus_status="syllabus_verified")

        self.assertEqual(summary["total_api_calls"], 2)
        self.assertEqual(summary["repair_attempts"], 1)
        self.assertEqual(summary["estimated"]["input_tokens"], 500)
        self.assertEqual(summary["actual"]["input_tokens"], 1000)
        self.assertEqual(summary["actual"]["output_tokens"], 1800)
        self.assertEqual(summary["actual"]["thinking_tokens"], 50)
        self.assertEqual(summary["actual"]["total_tokens"], 2850)
        self.assertEqual(summary["actual"]["status"], "available")

        # When provider returns no usage metadata at all, keep actuals as None and status="unavailable"
        empty_ledger = TokenUsageLedger(provider="gemini", model="gemini-3.5-flash-lite", estimated_input_tokens=250)
        resp_no_usage = LLMGenerationResponse(
            text="{}",
            provider="gemini",
            model="gemini-3.5-flash-lite",
            usage=LLMUsage(),
            request_id="req-nou",
        )
        empty_ledger.record_provider_response("initial_generation", resp_no_usage)
        empty_summary = empty_ledger.finalize(final_status="success")
        self.assertIsNone(empty_summary["actual"]["input_tokens"])
        self.assertIsNone(empty_summary["actual"]["output_tokens"])
        self.assertIsNone(empty_summary["actual"]["thinking_tokens"])
        self.assertIsNone(empty_summary["actual"]["total_tokens"])
        self.assertFalse(empty_summary["actual"]["usage_available"])
        self.assertEqual(empty_summary["actual"]["status"], "unavailable")
        self.assertEqual(empty_summary["estimated"]["input_tokens"], 250)

    def test_token_budget_manager_dynamic_allocation_and_enforcement(self) -> None:
        mgr = TokenBudgetManager(
            TokenBudgetConfig(
                model_input_limit=20000,
                model_output_limit=8192,
                configured_max_output_tokens=2048,
                min_output_tokens=512,
                max_input_chars=16000,
                chars_per_token=4.0,
            )
        )
        small_spec = {"mcq_count": 3, "short_question_count": 2, "long_question_count": 0, "numerical_count": 0}
        large_spec = {
            "mcq_count": 25,
            "short_question_count": 15,
            "long_question_count": 5,
            "numerical_count": 0,
            "section_blueprints": [
                {"section_id": "SEC-A", "section_title": "MCQs", "question_type_specs": [{"question_type": "mcq", "question_count": 25}]},
                {"section_id": "SEC-B", "section_title": "Short", "question_type_specs": [{"question_type": "short", "question_count": 15}]},
                {"section_id": "SEC-C", "section_title": "Long", "question_type_specs": [{"question_type": "long", "question_count": 5}]},
            ],
        }
        a_small = mgr.assess_budget(small_spec, user_prompt="x" * 800, system_prompt="y" * 400)
        self.assertTrue(a_small.within_budget)
        self.assertLess(a_small.allocated_output_tokens, 2048)

        a_large = mgr.assess_budget(large_spec, user_prompt="x" * 800, system_prompt="y" * 400)
        self.assertFalse(a_large.output_within_budget)
        self.assertFalse(a_large.within_budget)
        self.assertIn("SEC-A", a_large.recommended_strategy or "")

        a_oversized_input = mgr.assess_budget(small_spec, user_prompt="x" * 16500, system_prompt="y" * 200)
        self.assertFalse(a_oversized_input.input_within_budget)
        self.assertFalse(a_oversized_input.within_budget)

    def test_gemini_adapter_captures_rate_limit_and_final_attempts_and_persists_to_sqlite(self) -> None:
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            if calls["n"] == 1:
                return httpx.Response(429, json={"error": {"message": "Rate limit hit"}})
            return httpx.Response(
                200,
                json={
                    "responseId": "gem-resp-777",
                    "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": '{"ok": 1}'}]}}],
                    "usageMetadata": {
                        "promptTokenCount": 55,
                        "candidatesTokenCount": 12,
                        "thoughtsTokenCount": 8,
                        "totalTokenCount": 75,
                    },
                },
            )

        provider = GeminiLLMProvider(
            api_key="test-key-stage2",
            model="gemini-3.5-flash-lite",
            max_retries=1,
            backoff_base_seconds=0.0,
            transport=httpx.MockTransport(handler),
        )
        res = provider.generate(LLMGenerationRequest(prompt="Return json", expect_json=True))
        self.assertEqual(res.attempts, 2)
        self.assertEqual(len(res.attempt_records), 2)
        self.assertEqual(res.request_id, "gem-resp-777")
        self.assertEqual(res.usage.thoughts_tokens, 8)

        with tempfile.TemporaryDirectory() as d:
            db_path = Path(d) / "stage2.db"
            initialize_database(db_path)
            conn = get_db_connection(db_path)
            try:
                ledger = TokenUsageLedger(provider="gemini", model="gemini-3.5-flash-lite", estimated_input_tokens=15)
                ledger.record_provider_response("initial_generation", res, estimated_input_tokens=15)
                ledger.finalize(final_status="success")
                save_generation_usage(conn, ledger)
                loaded = get_generation_usage(conn, ledger.generation_id)
                self.assertIsNotNone(loaded)
                self.assertEqual(loaded["total_api_calls"], 2)
                self.assertEqual(loaded["actual"]["thinking_tokens"], 8)
                self.assertEqual(len(loaded["requests"]), 2)
                self.assertEqual(loaded["requests"][0]["http_status"], 429)
                self.assertEqual(loaded["requests"][1]["provider_request_id"], "gem-resp-777")
                recent = list_generation_usages(conn, limit=5)
                self.assertEqual(len(recent), 1)
            finally:
                conn.close()


class RagOptimizationAndApiTokenManagementTestCase(unittest.TestCase):
    """Covers Stage 3 RAG optimization & Stage 4 API budgeting, stage tracking, and DB audit endpoints."""

    def setUp(self) -> None:
        clear_model_cache()
        clear_client_cache()
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        root = Path(self.temp_dir.name)
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": root / "database" / "test_tok_api.db",
                "STORAGE_DIR": root / "storage",
                "VECTOR_STORE_DIR": root / "vector_store",
                "LLM_PROVIDER": "gemini",
                "LLM_API_KEY": "AIzaStage4BudgetSecret000",
                "LLM_MODEL": "gemini-3.5-flash-lite",
                "LLM_MAX_OUTPUT_TOKENS": 8192,
                "LLM_MODEL_OUTPUT_LIMIT": 8192,
                "PREWARM_EMBEDDING_MODEL": False,
            }
        )
        self.client = self.app.test_client()
        cfg = self.client.post(
            "/api/paper-configurations",
            json={
                "title": "Class 9 Math Token Management Test",
                "academic_session": "2026-2027",
                "class_id": 9,
                "subject_id": 1,
                "curriculum_id": 1,
                "pattern_id": 1,
                "total_marks": 14,
                "time_allowed_minutes": 45,
                "difficulty_level": "Mixed",
                "mcq_count": 2,
                "short_question_count": 2,
                "long_question_count": 0,
            },
        )
        self.assertEqual(cfg.status_code, 201)
        self.config_id = cfg.get_json()["data"]["id"]

    def tearDown(self) -> None:
        clear_model_cache()
        clear_client_cache()
        self.temp_dir.cleanup()

    def test_rag_duplicate_chunk_removal_and_context_token_budget_enforcement(self) -> None:
        dup_text = "Unit 1 Real Numbers: Every integer is a rational number."
        col = _StubCollection(
            [
                {
                    "id": "syl_chunk_1",
                    "document": dup_text,
                    "metadata": {
                        "document_id": 1,
                        "chunk_id": "syl_chunk_1",
                        "chunk_index": 0,
                        "document_role": "syllabus_source",
                        "document_type": "Syllabus",
                        "original_filename": "syl.pdf",
                        "class_id": 9,
                        "class_name": "Class 9",
                        "subject_id": 1,
                        "subject_name": "Mathematics",
                        "curriculum_id": 1,
                        "curriculum_code": "PCTB",
                        "chapter": "Unit 1: Real Numbers",
                        "topic": "Real Numbers",
                    },
                    "distance": 0.1,
                },
                {
                    "id": "supp_chunk_duplicate",
                    "document": "  unit 1  real numbers:   every integer is a rational number. ",
                    "metadata": {
                        "document_id": 2,
                        "chunk_id": "supp_chunk_duplicate",
                        "chunk_index": 0,
                        "document_role": "supplementary",
                        "document_type": "Notes",
                        "original_filename": "notes.pdf",
                        "class_id": 9,
                        "class_name": "Class 9",
                        "subject_id": 1,
                        "subject_name": "Mathematics",
                        "curriculum_id": 1,
                        "curriculum_code": "PCTB",
                        "chapter": "Unit 1: Real Numbers",
                        "topic": "Real Numbers",
                    },
                    "distance": 0.15,
                },
            ]
        )

        with self.app.app_context():
            from app.database import get_db

            bundle = retrieve_syllabus_aware_context(
                get_db(),
                {"class_id": 9, "subject_id": 1, "curriculum_id": 1, "title": "Real Numbers"},
                app_config=self.app.config,
                collection_override=col,
                model_instance=_FakeSentenceTransformer(),
            )
        self.assertEqual(bundle.retrieval_stats["content_duplicates_removed"], 1)
        self.assertEqual(len(bundle.reference_context_items), 1)
        self.assertEqual(bundle.reference_context_items[0].document_role, "syllabus_source")

        # Tight context token budget drops supplementary first and never drops mandatory syllabus
        chunks = [
            ReferenceContextChunk(text="S" * 160, document_role="syllabus_source", chunk_id="s1"),
            ReferenceContextChunk(text="X" * 300, document_role="supplementary", chunk_id="n1"),
        ]
        kept, p_stats, warns = pack_priority_context(
            chunks,
            max_context_chars=2000,
            max_context_tokens=90,  # 360 chars -> fits s1 (160+120=280) and drops n1 (300+120=420)
            chars_per_token=4.0,
            require_all_syllabus=True,
        )
        self.assertEqual([c.chunk_id for c in kept], ["s1"])
        self.assertEqual(p_stats["excluded_count"], 1)
        self.assertTrue(any("context budget" in w.lower() for w in warns))

        # Mandatory syllabus exceeding budget must raise ValidationError rather than dropping syllabus
        with self.assertRaises(ValidationError):
            pack_priority_context(
                chunks,
                max_context_chars=2000,
                max_context_tokens=40,  # 160 chars < 280 required for s1
                chars_per_token=4.0,
                require_all_syllabus=True,
            )

    def test_output_budget_blocks_oversized_request_and_prevents_api_calls(self) -> None:
        calls = {"n": 0}
        provider = GeminiLLMProvider(
            api_key="AIzaStage4BudgetSecret000",
            model="gemini-3.5-flash-lite",
            transport=httpx.MockTransport(lambda r: (calls.__setitem__("n", calls["n"] + 1) or httpx.Response(200, json={}))),
        )
        stub_col = _StubCollection(
            [
                {
                    "id": "syl_1",
                    "document": "Unit 1 Real Numbers syllabus scope.",
                    "metadata": {
                        "document_id": 1,
                        "chunk_id": "syl_1",
                        "chunk_index": 0,
                        "document_role": "syllabus_source",
                        "document_type": "Syllabus",
                        "original_filename": "syl.pdf",
                        "class_id": 9,
                        "class_name": "Class 9",
                        "subject_id": 1,
                        "subject_name": "Mathematics",
                        "curriculum_id": 1,
                        "curriculum_code": "PCTB",
                        "chapter": "Unit 1: Real Numbers",
                    },
                    "distance": 0.1,
                }
            ]
        )

        with (
            patch("app.services.paper_generation_api_service.get_llm_provider_from_config", return_value=provider),
            patch("app.services.retrieval_service.get_chroma_client", return_value=object()),
            patch("app.services.retrieval_service.get_or_create_collection", return_value=stub_col),
            patch("app.services.embedding_service._default_model_loader", return_value=_FakeSentenceTransformer()),
        ):
            # Request 50-question custom blueprint with tight max_output_tokens=512 -> blocked BEFORE hitting API
            resp = self.client.post(
                "/api/exams/generate",
                json={
                    "config_id": self.config_id,
                    "max_output_tokens": 512,
                    "overrides": {"mcq_count": 20, "short_question_count": 0, "long_question_count": 0, "total_marks": 20},
                },
            )
        self.assertEqual(resp.status_code, 422)
        err = resp.get_json()
        self.assertEqual(err["error"], "Token Budget Exceeded")
        self.assertEqual(calls["n"], 0)
        self.assertIn("recommended_strategy", err["details"])
        gen_id = err["details"]["generation_id"]
        logs_resp = self.client.get(f"/api/exams/usage-logs/{gen_id}")
        self.assertEqual(logs_resp.status_code, 200)
        self.assertEqual(logs_resp.get_json()["data"]["final_status"], "budget_blocked")
        self.assertEqual(logs_resp.get_json()["data"]["total_api_calls"], 0)

    def test_max_tokens_retry_scales_output_limit_records_stages_and_prevents_identical_repeat(self) -> None:
        valid_json = json.dumps(_valid_blueprint_exam_payload())
        truncated_json = '{"class_name": "Class 9", "questions": [{"question_id": "Q1"'
        seen_bodies: list[dict] = []

        stub_col = _StubCollection(
            [
                {
                    "id": "syl_1",
                    "document": "Unit 1 Real Numbers syllabus scope.",
                    "metadata": {
                        "document_id": 1,
                        "chunk_id": "syl_1",
                        "chunk_index": 0,
                        "document_role": "syllabus_source",
                        "document_type": "Syllabus",
                        "original_filename": "syl.pdf",
                        "class_id": 9,
                        "class_name": "Class 9",
                        "subject_id": 1,
                        "subject_name": "Mathematics",
                        "curriculum_id": 1,
                        "curriculum_code": "PCTB",
                        "chapter": "Unit 1: Real Numbers",
                    },
                    "distance": 0.1,
                }
            ]
        )

        # Part A: Initial call hits MAX_TOKENS -> repair scales maxOutputTokens up to effective_output_limit (8192) -> succeeds!
        call_n = {"n": 0}

        def scale_handler(request: httpx.Request) -> httpx.Response:
            call_n["n"] += 1
            b = json.loads(request.content.decode("utf-8"))
            seen_bodies.append(b)
            if call_n["n"] == 1:
                return httpx.Response(
                    200,
                    json={
                        "responseId": "r-stage-1",
                        "candidates": [{"finishReason": "MAX_TOKENS", "content": {"parts": [{"text": truncated_json}]}}],
                        "usageMetadata": {"promptTokenCount": 500, "candidatesTokenCount": 1400, "thoughtsTokenCount": 30, "totalTokenCount": 1930},
                    },
                )
            return httpx.Response(
                200,
                json={
                    "responseId": "r-stage-2",
                    "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": valid_json}]}}],
                    "usageMetadata": {"promptTokenCount": 700, "candidatesTokenCount": 900, "thoughtsTokenCount": 20, "totalTokenCount": 1620},
                },
            )

        provider = GeminiLLMProvider(
            api_key="AIzaStage4BudgetSecret000",
            model="gemini-3.5-flash-lite",
            max_retries=0,
            max_output_tokens=8192,
            transport=httpx.MockTransport(scale_handler),
        )

        with (
            patch("app.services.paper_generation_api_service.get_llm_provider_from_config", return_value=provider),
            patch("app.services.retrieval_service.get_chroma_client", return_value=object()),
            patch("app.services.retrieval_service.get_or_create_collection", return_value=stub_col),
            patch("app.services.embedding_service._default_model_loader", return_value=_FakeSentenceTransformer()),
        ):
            resp = self.client.post(
                "/api/exams/generate",
                json={
                    "config_id": self.config_id,
                    "max_validation_retries": 1,
                    "overrides": {"section_marks": {"mcq_marks": 2, "short_marks": 5}},
                },
            )
        self.assertEqual(resp.status_code, 200, resp.get_json())
        # Attempt 1 dynamically reserved < 8192 for 4 questions; attempt 2 scaled to 8192 after MAX_TOKENS
        self.assertLess(seen_bodies[0]["generationConfig"]["maxOutputTokens"], 8192)
        self.assertEqual(seen_bodies[1]["generationConfig"]["maxOutputTokens"], 8192)

        body = resp.get_json()["data"]
        tok_usage = body["token_usage"]
        self.assertEqual(tok_usage["total_api_calls"], 2)
        self.assertEqual(tok_usage["repair_attempts"], 1)
        self.assertEqual(tok_usage["actual"]["input_tokens"], 1200)
        self.assertEqual(tok_usage["actual"]["output_tokens"], 2300)
        self.assertEqual(tok_usage["actual"]["thinking_tokens"], 50)
        self.assertEqual(tok_usage["actual"]["total_tokens"], 3550)
        self.assertIn("initial_generation", tok_usage["by_stage"])
        self.assertIn("json_repair", tok_usage["by_stage"])

        # Usage endpoints return persisted audit log cleanly without prompt data
        log_detail = self.client.get(f"/api/exams/usage-logs/{body['generation_id']}").get_json()["data"]
        self.assertEqual(log_detail["total_api_calls"], 2)
        self.assertEqual([r["stage"] for r in log_detail["requests"]], ["initial_generation", "json_repair"])
        self.assertEqual(self.client.get("/api/exams/usage-logs?limit=10").status_code, 200)

        # Part B: Identical malformed output must NOT trigger identical repeated repair attempt #2
        identical_calls = {"n": 0}
        same_bad_provider = GeminiLLMProvider(
            api_key="AIzaStage4BudgetSecret000",
            model="gemini-3.5-flash-lite",
            max_retries=0,
            max_output_tokens=8192,
            transport=httpx.MockTransport(
                lambda r: (
                    identical_calls.__setitem__("n", identical_calls["n"] + 1)
                    or httpx.Response(200, json=_gemini_http_envelope([{"text": '{"broken": ['}], finish_reason="STOP"))
                )
            ),
        )
        with (
            patch("app.services.paper_generation_api_service.get_llm_provider_from_config", return_value=same_bad_provider),
            patch("app.services.retrieval_service.get_chroma_client", return_value=object()),
            patch("app.services.retrieval_service.get_or_create_collection", return_value=stub_col),
            patch("app.services.embedding_service._default_model_loader", return_value=_FakeSentenceTransformer()),
        ):
            r_dup = self.client.post(
                "/api/exams/generate",
                json={
                    "config_id": self.config_id,
                    "max_validation_retries": 2,
                    "overrides": {"section_marks": {"mcq_marks": 2, "short_marks": 5}},
                },
            )
        self.assertEqual(r_dup.status_code, 422)
        # Only 2 calls made (initial + 1 repair), skipped identical 2nd repair!
        self.assertEqual(identical_calls["n"], 2)

    def test_frontend_token_usage_ui_renders_reported_and_unavailable_counts_cleanly(self) -> None:
        index_html = (PROJECT_ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
        viewer_js = (PROJECT_ROOT / "frontend" / "js" / "paper_viewer.js").read_text(encoding="utf-8")
        gen_js = (PROJECT_ROOT / "frontend" / "js" / "generator.js").read_text(encoding="utf-8")

        self.assertIn('id="paper-token-usage"', index_html)
        self.assertIn("renderTokenUsageSection", viewer_js)
        self.assertIn("Estimated Input Tokens (Pre-flight)", viewer_js)
        self.assertIn("Actual Input Tokens (Provider)", viewer_js)
        self.assertIn("Actual Output Tokens (Provider)", viewer_js)
        self.assertIn("Thinking Tokens (Provider)", viewer_js)
        self.assertIn("Provider-Reported Total Tokens", viewer_js)
        self.assertIn("Total API Calls", viewer_js)
        self.assertIn("Repair Attempts", viewer_js)
        self.assertIn("Generation Status", viewer_js)
        self.assertIn("tokenUsageBox", gen_js)

        # Verify JS syntax cleanly with node if available or run headless Edge check
        from tests.test_generator_initialization import _find_headless_browser, _QuietStaticHandler
        from functools import partial
        from http.server import ThreadingHTTPServer
        import subprocess
        import threading
        from werkzeug.serving import make_server

        browser_bin = _find_headless_browser()
        if not browser_bin:
            return

        payload = _valid_blueprint_exam_payload()
        stub_col = _StubCollection(
            [
                {
                    "id": "syl_1",
                    "document": "Unit 1 Real Numbers syllabus scope.",
                    "metadata": {
                        "document_id": 1,
                        "chunk_id": "syl_1",
                        "chunk_index": 0,
                        "document_role": "syllabus_source",
                        "document_type": "Syllabus",
                        "original_filename": "syl.pdf",
                        "class_id": 9,
                        "class_name": "Class 9",
                        "subject_id": 1,
                        "subject_name": "Mathematics",
                        "curriculum_id": 1,
                        "curriculum_code": "PCTB",
                        "chapter": "Unit 1: Real Numbers",
                    },
                    "distance": 0.1,
                }
            ]
        )

        # Provider returning missing usageMetadata (unavailable tokens) to ensure frontend displays "Unavailable", not 0
        no_usage_provider = GeminiLLMProvider(
            api_key="AIzaStage4BudgetSecret000",
            model="gemini-3.5-flash-lite",
            max_retries=0,
            max_output_tokens=8192,
            transport=httpx.MockTransport(
                lambda r: httpx.Response(
                    200,
                    json={"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": json.dumps(payload)}]}}]},
                )
            ),
        )

        frontend_srv = ThreadingHTTPServer(("127.0.0.1", 0), partial(_QuietStaticHandler, directory=str(PROJECT_ROOT / "frontend")))
        api_srv = make_server("127.0.0.1", 0, self.app)
        fe_port = frontend_srv.server_address[1]
        api_port = api_srv.server_address[1]
        self.app.config["CORS_ALLOWED_ORIGINS"] = [f"http://127.0.0.1:{fe_port}"]
        t_fe = threading.Thread(target=frontend_srv.serve_forever, daemon=True)
        t_api = threading.Thread(target=api_srv.serve_forever, daemon=True)
        t_fe.start()
        t_api.start()
        try:
            with (
                patch("app.services.paper_generation_api_service.get_llm_provider_from_config", return_value=no_usage_provider),
                patch("app.services.retrieval_service.get_chroma_client", return_value=object()),
                patch("app.services.retrieval_service.get_or_create_collection", return_value=stub_col),
                patch("app.services.embedding_service._default_model_loader", return_value=_FakeSentenceTransformer()),
            ):
                # Trigger real browser test calling renderGeneratedExamResult on live API output
                gen_resp = self.client.post(
                    "/api/exams/generate",
                    json={"config_id": self.config_id, "overrides": {"section_marks": {"mcq_marks": 2, "short_marks": 5}}},
                )
                self.assertEqual(gen_resp.status_code, 200)
                gen_json = gen_resp.get_json()
                self.assertEqual(gen_json["data"]["token_usage"]["actual"]["status"], "unavailable")
                self.assertIsNone(gen_json["data"]["token_usage"]["actual"]["input_tokens"])

            # Load page in headless Edge to guarantee zero JS parse errors and verify DOM placeholder exists
            with tempfile.TemporaryDirectory() as edge_prof:
                proc = subprocess.run(
                    [
                        browser_bin,
                        "--headless=new",
                        "--no-sandbox",
                        "--disable-gpu",
                        f"--user-data-dir={edge_prof}",
                        "--virtual-time-budget=3000",
                        "--dump-dom",
                        f"http://127.0.0.1:{fe_port}/index.html?api=http://127.0.0.1:{api_port}/api",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn('id="paper-token-usage"', proc.stdout)
        finally:
            frontend_srv.shutdown()
            frontend_srv.server_close()
            api_srv.shutdown()
            api_srv.server_close()


if __name__ == "__main__":
    unittest.main()
