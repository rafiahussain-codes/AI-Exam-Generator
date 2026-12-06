"""Tests for structured JSON extraction, truncation detection, bounded repair, diagnostics, and blueprint compliance."""

from __future__ import annotations

import copy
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
from app.services.embedding_service import clear_model_cache
from app.services.exam_generation_service import generate_blueprint_validated_exam
from app.services.exam_output_validator import (
    EXAM_OUTPUT_GEMINI_SCHEMA,
    parse_llm_json_output,
    validate_exam_output,
)
from app.services.exceptions import LLMResponseError
from app.services.llm_service import (
    BaseLLMProvider,
    GeminiLLMProvider,
    LLMGenerationRequest,
    LLMGenerationResponse,
    LLMUsage,
    register_llm_provider,
)
from app.services.vector_store_service import clear_client_cache
from tests.test_phase6_6_paper_generation_api import _FakeSentenceTransformer, _StubCollection


def _valid_blueprint_exam_payload() -> dict:
    return {
        "class_name": "Class 9",
        "subject_name": "Mathematics",
        "curriculum": "Punjab Curriculum and Textbook Board (PCTB)",
        "examination_pattern": "School Examination",
        "examination_title": "Class 9 Mathematics Term Test",
        "total_marks": 14,
        "time_allowed_minutes": 45,
        "selected_chapters": ["Unit 1: Real Numbers"],
        "sections": [
            {
                "section_id": "SEC-A",
                "section_title": "Section A — Multiple Choice Questions",
                "instructions": "Attempt all MCQs.",
                "question_type": "mcq",
                "section_marks": 4,
            },
            {
                "section_id": "SEC-B",
                "section_title": "Section B — Short Questions",
                "instructions": "Attempt all short questions.",
                "question_type": "short",
                "section_marks": 10,
            },
        ],
        "questions": [
            {
                "question_id": "Q1",
                "question_number": 1,
                "section_id": "SEC-A",
                "question_type": "mcq",
                "question_text": "Which number is rational?",
                "marks": 2,
                "difficulty_level": "Easy",
                "options": ["sqrt(2)", "pi", "3/4", "e"],
                "correct_answer": "3/4",
                "subquestions": None,
                "source_document_id": 1,
                "source_chunk_id": "doc_1_chunk_1",
                "source_reference": "PCTB Syllabus Unit 1",
                "chapter": "Unit 1: Real Numbers",
                "topic": "Rational Numbers",
            },
            {
                "question_id": "Q2",
                "question_number": 2,
                "section_id": "SEC-A",
                "question_type": "mcq",
                "question_text": "Every integer is a rational number with denominator:",
                "marks": 2,
                "difficulty_level": "Medium",
                "options": ["0", "1", "-1", "2"],
                "correct_answer": "1",
                "subquestions": None,
                "source_document_id": 1,
                "source_chunk_id": "doc_1_chunk_1",
                "source_reference": "PCTB Syllabus Unit 1",
                "chapter": "Unit 1: Real Numbers",
                "topic": "Rational Numbers",
            },
            {
                "question_id": "Q3",
                "question_number": 3,
                "section_id": "SEC-B",
                "question_type": "short",
                "question_text": "Define rational and irrational numbers with one example each.",
                "marks": 5,
                "difficulty_level": "Easy",
                "options": None,
                "correct_answer": "Rational: p/q with integers p, q != 0 (e.g., 1/2). Irrational: non-terminating non-repeating (e.g., sqrt(2)).",
                "subquestions": None,
                "source_document_id": 1,
                "source_chunk_id": "doc_1_chunk_1",
                "source_reference": "PCTB Syllabus Unit 1",
                "chapter": "Unit 1: Real Numbers",
                "topic": "Real Numbers",
            },
            {
                "question_id": "Q4",
                "question_number": 4,
                "section_id": "SEC-B",
                "question_type": "short",
                "question_text": "Express 0.25 as a rational number in lowest form.",
                "marks": 5,
                "difficulty_level": "Hard",
                "options": None,
                "correct_answer": "1/4",
                "subquestions": None,
                "source_document_id": 1,
                "source_chunk_id": "doc_1_chunk_1",
                "source_reference": "PCTB Syllabus Unit 1",
                "chapter": "Unit 1: Real Numbers",
                "topic": "Real Numbers",
            },
        ],
        "warnings": [],
    }


def _gemini_http_envelope(
    parts: list[dict],
    *,
    finish_reason: str = "STOP",
    prompt_tokens: int = 120,
    completion_tokens: int = 240,
) -> dict:
    return {
        "candidates": [
            {
                "finishReason": finish_reason,
                "content": {"role": "model", "parts": parts},
            }
        ],
        "usageMetadata": {
            "promptTokenCount": prompt_tokens,
            "candidatesTokenCount": completion_tokens,
            "totalTokenCount": prompt_tokens + completion_tokens,
        },
    }


class StructuredJsonParsingUnitTestCase(unittest.TestCase):
    """Covers test cases 1-7 at the JSON extraction, provider, and validator layers."""

    def test_1_valid_json_response(self) -> None:
        raw = json.dumps(_valid_blueprint_exam_payload())
        res = validate_exam_output(raw, finish_reason="STOP")
        self.assertTrue(res.is_valid, res.errors)
        self.assertEqual(len(res.validated_data["questions"]), 4)

    def test_2_json_surrounded_by_markdown_fences(self) -> None:
        body = json.dumps(_valid_blueprint_exam_payload())
        fenced_only = f"```json\n{body}\n```"
        fenced_with_prose = f"Here is the generated exam:\n```json\n{body}\n```\nPlease verify."
        for sample in (fenced_only, fenced_with_prose):
            res = validate_exam_output(sample, finish_reason="STOP")
            self.assertTrue(res.is_valid, res.errors)

    def test_3_extra_explanatory_text_around_bare_json(self) -> None:
        body = json.dumps(_valid_blueprint_exam_payload())
        wrapped = f"Sure! Below is your structured examination JSON.\n{body}\nLet me know if changes are needed."
        res = validate_exam_output(wrapped, finish_reason="STOP")
        self.assertTrue(res.is_valid, res.errors)

        # Extra JSON-like trailing structure must still fail cleanly rather than being ignored
        bad_multi = f"{body} {{\"extra\": 1}}"
        bad_res = validate_exam_output(bad_multi, finish_reason="STOP")
        self.assertFalse(bad_res.is_valid)
        self.assertEqual(bad_res.errors[0]["stage"], "json_parsing")

    def test_4_invalid_json_syntax_detected(self) -> None:
        bad = '{"class_name": "Class 9", "questions": [not_valid_token}'
        res = validate_exam_output(bad, finish_reason="STOP")
        self.assertFalse(res.is_valid)
        self.assertEqual(res.errors[0]["stage"], "json_parsing")
        self.assertEqual(res.errors[0]["code"], "invalid_json")

    def test_5_truncated_json_and_max_tokens_never_silently_accepted(self) -> None:
        truncated_str = '{"class_name": "Class 9", "questions": [{"question_id": "Q1", "question_text": "What is'
        res = validate_exam_output(truncated_str, finish_reason="MAX_TOKENS")
        self.assertFalse(res.is_valid)
        self.assertEqual(res.errors[0]["stage"], "json_parsing")
        self.assertEqual(res.errors[0]["code"], "truncated_json")

        # Even if braces closed accidentally on MAX_TOKENS, reject truncated finishReason
        valid_txt = json.dumps(_valid_blueprint_exam_payload())
        res_max_tok = validate_exam_output(valid_txt, finish_reason="MAX_TOKENS")
        self.assertFalse(res_max_tok.is_valid)
        self.assertEqual(res_max_tok.errors[0]["code"], "truncated_json")

        # Provider level also rejects MAX_TOKENS with rich diagnostics
        provider = GeminiLLMProvider(
            api_key="AIzaDummySecretKeyTest999",
            model="gemini-3.5-flash-lite",
            max_retries=0,
            transport=httpx.MockTransport(
                lambda r: httpx.Response(
                    200,
                    json=_gemini_http_envelope([{"text": truncated_str}], finish_reason="MAX_TOKENS"),
                )
            ),
        )
        with self.assertRaises(LLMResponseError) as ctx:
            provider.generate(
                LLMGenerationRequest(
                    prompt="Generate exam.",
                    expect_json=True,
                    response_schema=EXAM_OUTPUT_GEMINI_SCHEMA,
                )
            )
        self.assertEqual(ctx.exception.details["finish_reason"], "MAX_TOKENS")
        self.assertTrue(ctx.exception.details["is_truncated"])
        self.assertEqual(ctx.exception.details["error_code"], "truncated_json")
        self.assertEqual(ctx.exception.details["raw_text"], truncated_str)

    def test_6_empty_model_response_and_thought_only_parts_rejected(self) -> None:
        for sample in ("", "   \n  ", None):
            parsed, errs = parse_llm_json_output(sample)
            self.assertIsNone(parsed)
            self.assertEqual(errs[0]["code"], "empty_response")

        # Thought-only parts must be filtered out and rejected as empty content
        thought_only_provider = GeminiLLMProvider(
            api_key="AIzaDummySecretKeyTest999",
            model="gemini-3.5-flash-lite",
            max_retries=0,
            transport=httpx.MockTransport(
                lambda r: httpx.Response(
                    200,
                    json=_gemini_http_envelope(
                        [{"text": "internal chain of thought", "thought": True}],
                        finish_reason="STOP",
                    ),
                )
            ),
        )
        with self.assertRaises(LLMResponseError) as ctx:
            thought_only_provider.generate(LLMGenerationRequest(prompt="Test", expect_json=True))
        self.assertEqual(ctx.exception.details["error_code"], "empty_response")

    def test_7_incorrect_schema_and_duplicate_question_numbers_rejected(self) -> None:
        wrong_schema = _valid_blueprint_exam_payload()
        wrong_schema.pop("warnings")
        wrong_schema["unexpected_key"] = True
        wrong_schema["questions"][0]["correct_answer"] = None  # MCQ must have correct_answer
        wrong_schema["questions"][2]["question_number"] = 1  # duplicate across sections
        res = validate_exam_output(json.dumps(wrong_schema), finish_reason="STOP")
        self.assertFalse(res.is_valid)
        self.assertEqual(res.errors[0]["stage"], "schema_validation")

        # Valid schema keys but duplicate question_number + missing MCQ answer -> semantic_validation
        sem_bad = _valid_blueprint_exam_payload()
        sem_bad["questions"][2]["question_number"] = 1
        sem_bad["questions"][0]["correct_answer"] = ""
        res_sem = validate_exam_output(json.dumps(sem_bad), finish_reason="STOP")
        self.assertFalse(res_sem.is_valid)
        self.assertEqual(res_sem.errors[0]["stage"], "semantic_validation")


class RepairWorkflowDiagnosticsAndBlueprintApiTestCase(unittest.TestCase):
    """Covers test cases 8-10 and logging diagnostics through the full API & pipeline."""

    SECRET_MARKER = "AIzaRepairSuiteSecretDoNotLeak123"
    SENSITIVE_DOC_TEXT = "SENSITIVE_SYLLABUS_TEXT_UNIT_1_RATIONAL_NUMBERS_CONFIDENTIAL"

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        root = Path(self.temp_dir.name)
        clear_model_cache()
        clear_client_cache()
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": root / "database" / "test_examcraft.db",
                "STORAGE_DIR": root / "storage",
                "VECTOR_STORE_DIR": root / "vector_store",
                "LLM_PROVIDER": "gemini",
                "LLM_API_KEY": self.SECRET_MARKER,
                "LLM_MODEL": "gemini-3.5-flash-lite",
                "LLM_MAX_OUTPUT_TOKENS": 8192,
                "PREWARM_EMBEDDING_MODEL": False,
            }
        )
        self.client = self.app.test_client()
        cfg_resp = self.client.post(
            "/api/paper-configurations",
            json={
                "title": "Class 9 Math Reliability Test",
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
        self.assertEqual(cfg_resp.status_code, 201)
        self.config_id = cfg_resp.get_json()["data"]["id"]

    def tearDown(self) -> None:
        clear_model_cache()
        clear_client_cache()
        self.temp_dir.cleanup()

    def _stub_collection(self) -> _StubCollection:
        return _StubCollection(
            [
                {
                    "id": "doc_1_chunk_1",
                    "document": self.SENSITIVE_DOC_TEXT,
                    "metadata": {
                        "document_id": 1,
                        "chunk_id": "doc_1_chunk_1",
                        "chunk_index": 0,
                        "document_role": "syllabus_source",
                        "document_type": "Syllabus",
                        "original_filename": "math_syllabus.pdf",
                        "class_id": 9,
                        "class_name": "Class 9",
                        "subject_id": 1,
                        "subject_name": "Mathematics",
                        "curriculum_id": 1,
                        "curriculum_code": "PCTB",
                        "chapter": "Unit 1: Real Numbers",
                        "topic": "Rational Numbers",
                    },
                    "distance": 0.12,
                }
            ]
        )

    def test_8_repair_succeeds_preserving_config_context_and_logging_safely(self) -> None:
        valid_json = json.dumps(_valid_blueprint_exam_payload())
        truncated_json = '{"class_name": "Class 9", "questions": [{"question_id": "Q1", "question_text": "Cut off mid'

        captured_requests: list[dict] = []
        call_idx = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            call_idx["n"] += 1
            body = json.loads(request.content.decode("utf-8"))
            captured_requests.append(body)
            if call_idx["n"] == 1:
                return httpx.Response(
                    200,
                    json=_gemini_http_envelope([{"text": truncated_json}], finish_reason="MAX_TOKENS", completion_tokens=4096),
                )
            return httpx.Response(
                200,
                json=_gemini_http_envelope([{"text": valid_json}], finish_reason="STOP", completion_tokens=900),
            )

        provider = GeminiLLMProvider(
            api_key=self.SECRET_MARKER,
            model="gemini-3.5-flash-lite",
            max_retries=0,
            max_output_tokens=8192,
            transport=httpx.MockTransport(handler),
        )

        with (
            patch("app.services.paper_generation_api_service.get_llm_provider_from_config", return_value=provider),
            patch("app.services.retrieval_service.get_chroma_client", return_value=object()),
            patch("app.services.retrieval_service.get_or_create_collection", return_value=self._stub_collection()),
            patch("app.services.embedding_service._default_model_loader", return_value=_FakeSentenceTransformer()),
            self.assertLogs("app.services", level=logging.INFO) as log_cm,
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
        body = resp.get_json()
        self.assertEqual(body["status"], "success")
        self.assertEqual(body["data"]["generation_meta"]["retry_count"], 1)
        self.assertEqual(body["data"]["generation_meta"]["attempts"], 2)
        self.assertEqual(body["data"]["generation_meta"]["usage"]["completion_tokens"], 4996)

        # Verify request sent responseMimeType + responseSchema
        self.assertEqual(captured_requests[0]["generationConfig"]["responseMimeType"], "application/json")
        self.assertIn("responseSchema", captured_requests[0]["generationConfig"])

        # Verify repair prompt preserved config, retrieved syllabus context, error info, and original malformed response
        repair_prompt = captured_requests[1]["contents"][0]["parts"][0]["text"]
        self.assertIn("Class 9 Math Reliability Test", repair_prompt)
        self.assertIn(self.SENSITIVE_DOC_TEXT, repair_prompt)
        self.assertIn("truncated_json", repair_prompt)
        self.assertIn("Cut off mid", repair_prompt)

        # Verify safe diagnostics logging without leaking API key or raw document content
        joined_logs = "\n".join(log_cm.output)
        self.assertIn("finish_reason=MAX_TOKENS", joined_logs)
        self.assertIn("provider=gemini", joined_logs)
        self.assertIn("model=gemini-3.5-flash-lite", joined_logs)
        self.assertIn("raw_length=", joined_logs)
        self.assertIn("attempt=1/1", joined_logs)
        self.assertNotIn(self.SECRET_MARKER, joined_logs)
        self.assertNotIn(self.SENSITIVE_DOC_TEXT, joined_logs)

    def test_9_repair_attempts_exhausted_returns_clear_error_no_fabrication(self) -> None:
        bad_responses = [
            '{"class_name": "Class 9", "questions": [broken_1',
            '{"class_name": "Class 9", "questions": [broken_2',
            '{"class_name": "Class 9", "questions": [broken_3',
        ]
        calls = {"n": 0}

        def always_bad(request: httpx.Request) -> httpx.Response:
            idx = min(calls["n"], len(bad_responses) - 1)
            calls["n"] += 1
            return httpx.Response(
                200,
                json=_gemini_http_envelope([{"text": bad_responses[idx]}], finish_reason="STOP"),
            )

        provider = GeminiLLMProvider(
            api_key=self.SECRET_MARKER,
            model="gemini-3.5-flash-lite",
            max_retries=0,
            max_output_tokens=8192,
            transport=httpx.MockTransport(always_bad),
        )

        with (
            patch("app.services.paper_generation_api_service.get_llm_provider_from_config", return_value=provider),
            patch("app.services.retrieval_service.get_chroma_client", return_value=object()),
            patch("app.services.retrieval_service.get_or_create_collection", return_value=self._stub_collection()),
            patch("app.services.embedding_service._default_model_loader", return_value=_FakeSentenceTransformer()),
        ):
            resp = self.client.post(
                "/api/exams/generate",
                json={
                    "config_id": self.config_id,
                    "max_validation_retries": 2,
                    "overrides": {"section_marks": {"mcq_marks": 2, "short_marks": 5}},
                },
            )

        self.assertEqual(resp.status_code, 422)
        err = resp.get_json()
        self.assertEqual(err["error"], "Exam Output Validation Error")
        self.assertEqual(err["details"]["retry_count"], 2)
        self.assertEqual(err["details"]["attempts"], 3)
        self.assertEqual(calls["n"], 3)
        self.assertEqual(err["details"]["errors"][0]["stage"], "json_parsing")
        self.assertNotIn("raw_text", err["details"])
        self.assertNotIn(self.SECRET_MARKER, json.dumps(err))

    def test_10_valid_json_failing_blueprint_compliance_and_blueprint_repair_preserves_context(self) -> None:
        wrong_bp = _valid_blueprint_exam_payload()
        wrong_bp["questions"].pop()  # 3 questions instead of blueprint's 4 -> violates blueprint!
        wrong_bp_json = json.dumps(wrong_bp)
        fixed_bp_json = json.dumps(_valid_blueprint_exam_payload())

        seen_prompts: list[str] = []

        class _BlueprintRepairProvider(BaseLLMProvider):
            provider_name = "mock_bp_repair"

            def __init__(self, responses: list[str], **kwargs) -> None:
                super().__init__(**kwargs)
                self._responses = list(responses)
                self._idx = 0

            def generate(self, req: LLMGenerationRequest) -> LLMGenerationResponse:
                seen_prompts.append(req.prompt)
                txt = self._responses[min(self._idx, len(self._responses) - 1)]
                self._idx += 1
                return LLMGenerationResponse(
                    text=txt,
                    parsed_json=json.loads(txt),
                    provider=self.provider_name,
                    model=self.model,
                    attempts=1,
                    finish_reason="STOP",
                    usage=LLMUsage(prompt_tokens=100, completion_tokens=150, total_tokens=250),
                )

        # Case A: Blueprint fails cleanly with 0 retries
        p_fail = _BlueprintRepairProvider([wrong_bp_json], api_key=self.SECRET_MARKER, model="stub-v1")
        with (
            patch("app.services.paper_generation_api_service.get_llm_provider_from_config", return_value=p_fail),
            patch("app.services.retrieval_service.get_chroma_client", return_value=object()),
            patch("app.services.retrieval_service.get_or_create_collection", return_value=self._stub_collection()),
            patch("app.services.embedding_service._default_model_loader", return_value=_FakeSentenceTransformer()),
        ):
            r_fail = self.client.post(
                "/api/exams/generate",
                json={
                    "config_id": self.config_id,
                    "max_validation_retries": 0,
                    "overrides": {"section_marks": {"mcq_marks": 2, "short_marks": 5}},
                },
            )
        self.assertEqual(r_fail.status_code, 422)
        self.assertEqual(r_fail.get_json()["error"], "Exam Output Validation Error")

        # Case B: Bounded blueprint repair retains retrieved syllabus context and fixes output
        seen_prompts.clear()
        p_fix = _BlueprintRepairProvider([wrong_bp_json, fixed_bp_json], api_key=self.SECRET_MARKER, model="stub-v1")
        with self.app.app_context():
            from app.database import get_db

            with (
                patch("app.services.retrieval_service.get_chroma_client", return_value=object()),
                patch("app.services.retrieval_service.get_or_create_collection", return_value=self._stub_collection()),
                patch("app.services.embedding_service._default_model_loader", return_value=_FakeSentenceTransformer()),
            ):
                bp_res = generate_blueprint_validated_exam(
                    get_db(),
                    config_id=self.config_id,
                    overrides={"section_marks": {"mcq_marks": 2, "short_marks": 5}},
                    use_syllabus_retrieval=True,
                    provider=p_fix,
                    max_validation_retries=1,
                    app_config=self.app.config,
                )
        self.assertTrue(bp_res.is_valid, bp_res.errors)
        self.assertEqual(bp_res.retry_count, 1)
        self.assertEqual(len(seen_prompts), 2)
        self.assertIn(self.SENSITIVE_DOC_TEXT, seen_prompts[1])


if __name__ == "__main__":
    unittest.main()
