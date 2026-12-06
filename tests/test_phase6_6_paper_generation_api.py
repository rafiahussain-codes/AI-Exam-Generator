"""Phase 6.6 Paper Generation REST API TDD tests."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app
from app.services.embedding_service import clear_model_cache
from app.services.exceptions import (
    LLMAuthenticationError,
    LLMProviderUnavailableError,
    LLMQuotaExceededError,
    LLMRateLimitError,
    LLMResponseError,
    LLMTimeoutError,
)
from app.services.llm_service import BaseLLMProvider, LLMGenerationRequest, LLMGenerationResponse, LLMUsage
from app.services.vector_store_service import clear_client_cache
from tests.test_phase5_embeddings import _FakeSentenceTransformer
from tests.test_phase5_retrieval import _StubCollection


class _StubExamLLMProvider(BaseLLMProvider):
    """Deterministic test double implementing BaseLLMProvider."""

    provider_name = "stub-llm"

    def __init__(self, responses: list[str] | None = None, *, error_to_raise: Exception | None = None) -> None:
        super().__init__(api_key="test-secret-key-9999", model="stub-model-v1")
        self._responses = list(responses or [])
        self._error_to_raise = error_to_raise
        self.calls: list[LLMGenerationRequest] = []

    def generate(self, req: LLMGenerationRequest) -> LLMGenerationResponse:
        self.calls.append(req)
        if self._error_to_raise is not None:
            raise self._error_to_raise
        text = self._responses.pop(0) if self._responses else "{}"
        parsed = json.loads(text) if text.strip().startswith("{") else None
        return LLMGenerationResponse(
            text=text,
            provider=self.provider_name,
            model=self.model,
            attempts=1,
            parsed_json=parsed,
            finish_reason="STOP",
            usage=LLMUsage(prompt_tokens=150, completion_tokens=220, total_tokens=370),
        )


def _valid_exam_payload_json(
    *,
    total_marks: int = 50,
    mcq_marks: int = 4,
    short_marks: int = 5,
    mcq_count: int = 5,
    short_count: int = 6,
    difficulty_level: str = "Mixed",
    include_short_answer: bool = True,
) -> str:
    sections = []
    questions = []
    qnum = 1

    if mcq_count > 0:
        sections.append(
            {
                "section_id": "SEC-A",
                "section_title": "Section A — Objective (MCQs)",
                "instructions": "Attempt all MCQs.",
                "question_type": "mcq",
                "section_marks": mcq_count * mcq_marks,
            }
        )
        for i in range(1, mcq_count + 1):
            questions.append(
                {
                    "question_id": f"Q{qnum}",
                    "question_number": qnum,
                    "section_id": "SEC-A",
                    "question_type": "mcq",
                    "question_text": f"What is the determinant result for matrix case {i}?",
                    "marks": mcq_marks,
                    "difficulty_level": "Easy" if difficulty_level == "Mixed" and i <= 2 else ("Medium" if difficulty_level == "Mixed" else difficulty_level),
                    "options": [f"Value {i}A", f"Value {i}B", f"Value {i}C", f"Value {i}D"],
                    "correct_answer": f"Value {i}A",
                    "source_document_id": 1,
                    "source_chunk_id": "doc1_chunk_0",
                    "source_reference": "Unit 1 Matrices",
                    "chapter": "Chapter 1",
                    "topic": "Matrices",
                }
            )
            qnum += 1

    if short_count > 0:
        sections.append(
            {
                "section_id": "SEC-B",
                "section_title": "Section B — Short Questions",
                "instructions": "Attempt all short questions.",
                "question_type": "short",
                "section_marks": short_count * short_marks,
            }
        )
        for i in range(1, short_count + 1):
            item = {
                "question_id": f"Q{qnum}",
                "question_number": qnum,
                "section_id": "SEC-B",
                "question_type": "short",
                "question_text": f"Define and illustrate algebraic matrix property {i}.",
                "marks": short_marks,
                "difficulty_level": "Medium" if difficulty_level == "Mixed" else difficulty_level,
                "chapter": "Chapter 1",
                "topic": "Determinants",
            }
            if include_short_answer:
                item["correct_answer"] = f"Sample short marking key {i}."
            questions.append(item)
            qnum += 1

    payload = {
        "class_name": "Class 9",
        "subject_name": "Mathematics",
        "curriculum": "PCTB",
        "examination_pattern": "School",
        "examination_title": "Class 9 Mathematics Mid-Term",
        "total_marks": total_marks,
        "time_allowed_minutes": 90,
        "selected_chapters": ["Chapter 1"],
        "sections": sections,
        "questions": questions,
        "warnings": [],
    }
    return json.dumps(payload)


class Phase66PaperGenerationApiTestCase(unittest.TestCase):
    """Verify Phase 6.6 Flask endpoints, schema validation, missing syllabus, and failure mapping."""

    SECRET_MARKER = "AIzaSyTestSecretShouldNeverAppearInHttpResponses123"

    def setUp(self) -> None:
        clear_model_cache()
        clear_client_cache()
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        root = Path(self.temp_dir.name)
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": root / "database" / "test_examcraft.db",
                "STORAGE_DIR": root / "storage",
                "VECTOR_STORE_DIR": root / "vector_store",
                "LLM_PROVIDER": "gemini",
                "LLM_API_KEY": self.SECRET_MARKER,
                "LLM_MODEL": "gemini-3.5-flash-lite",
                "EMBEDDING_QUERY_PREFIX": "query: ",
            }
        )
        self.client = self.app.test_client()
        self.ids = self._seed_reference_and_config()

    def tearDown(self) -> None:
        clear_model_cache()
        clear_client_cache()
        self.temp_dir.cleanup()

    def _seed_reference_and_config(self) -> dict[str, int]:
        classes = self.client.get("/api/classes").get_json()["data"]
        class_9 = next(c for c in classes if c["grade_level"] == 9)
        subjects = self.client.get(f"/api/classes/{class_9['id']}/subjects").get_json()["data"]
        math = next(s for s in subjects if s["code"] == "MATH")
        curricula = self.client.get("/api/curricula").get_json()["data"]
        pctb = next(cur for cur in curricula if cur["short_code"] == "PCTB")
        patterns = self.client.get("/api/examination-patterns").get_json()["data"]
        school = next(p for p in patterns if p["code"] == "SCHOOL")

        cfg_resp = self.client.post(
            "/api/paper-configurations",
            json={
                "title": "Class 9 Mathematics Mid-Term",
                "academic_session": "2026-2027",
                "class_id": class_9["id"],
                "subject_id": math["id"],
                "curriculum_id": pctb["id"],
                "pattern_id": school["id"],
                "total_marks": 50,
                "time_allowed_minutes": 90,
                "difficulty_level": "Mixed",
                "mcq_count": 5,
                "short_question_count": 6,
                "long_question_count": 0,
                "instructions": "Attempt all questions carefully.",
            },
        )
        self.assertEqual(cfg_resp.status_code, 201)
        config_id = cfg_resp.get_json()["data"]["id"]

        return {
            "class_id": class_9["id"],
            "subject_id": math["id"],
            "curriculum_id": pctb["id"],
            "pattern_id": school["id"],
            "config_id": config_id,
        }

    def _stub_collection(self, *, include_syllabus: bool = True) -> _StubCollection:
        records = []
        if include_syllabus:
            records.append(
                {
                    "id": "doc1_chunk_0",
                    "document": "Unit 1 Matrices and Determinants: order, transpose, determinant, inverse.",
                    "metadata": {
                        "document_id": 1,
                        "chunk_id": "doc1_chunk_0",
                        "chunk_index": 0,
                        "document_role": "syllabus_source",
                        "document_type": "Official Syllabus",
                        "original_filename": "pctb_math_9_syllabus.pdf",
                        "class_id": self.ids["class_id"],
                        "class_name": "Class 9",
                        "subject_id": self.ids["subject_id"],
                        "subject_name": "Mathematics",
                        "curriculum_id": self.ids["curriculum_id"],
                        "curriculum_code": "PCTB",
                        "chapter": "Chapter 1",
                        "topic": "Matrices",
                    },
                    "distance": 0.12,
                }
            )
            records.append(
                {
                    "id": "doc2_chunk_0",
                    "document": "A matrix of order m-by-n has m rows and n columns. The determinant of a 2x2 matrix is ad - bc.",
                    "metadata": {
                        "document_id": 2,
                        "chunk_id": "doc2_chunk_0",
                        "chunk_index": 0,
                        "document_role": "content_source",
                        "document_type": "Textbook",
                        "original_filename": "pctb_math_9_textbook.pdf",
                        "class_id": self.ids["class_id"],
                        "class_name": "Class 9",
                        "subject_id": self.ids["subject_id"],
                        "subject_name": "Mathematics",
                        "curriculum_id": self.ids["curriculum_id"],
                        "curriculum_code": "PCTB",
                        "chapter": "Chapter 1",
                        "topic": "Matrices",
                    },
                    "distance": 0.18,
                }
            )
        else:
            records.append(
                {
                    "id": "doc3_chunk_0",
                    "document": "Supplementary definitions of matrices and determinants.",
                    "metadata": {
                        "document_id": 3,
                        "chunk_id": "doc3_chunk_0",
                        "chunk_index": 0,
                        "document_role": "supplementary",
                        "document_type": "Reference Notes",
                        "original_filename": "Class_9_Mathematics_Definitions.pdf",
                        "class_id": self.ids["class_id"],
                        "class_name": "Class 9",
                        "subject_id": self.ids["subject_id"],
                        "subject_name": "Mathematics",
                        "curriculum_id": self.ids["curriculum_id"],
                        "curriculum_code": "PCTB",
                        "chapter": "Chapter 1",
                        "topic": "Matrices",
                    },
                    "distance": 0.20,
                }
            )
        return _StubCollection(records)

    def test_provider_status_endpoint_and_no_secret_exposure(self) -> None:
        resp = self.client.get("/api/exams/provider-status")
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertEqual(body["status"], "success")
        self.assertTrue(body["data"]["configured"])
        self.assertEqual(body["data"]["provider"], "gemini")
        self.assertEqual(body["data"]["model"], "gemini-3.5-flash-lite")
        self.assertNotIn(self.SECRET_MARKER, resp.get_data(as_text=True))

        unconfigured_app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": Path(self.temp_dir.name) / "database" / "unconfigured.db",
                "LLM_PROVIDER": "gemini",
                "LLM_API_KEY": "",
                "LLM_MODEL": "gemini-3.5-flash-lite",
            }
        )
        unconf_resp = unconfigured_app.test_client().get("/api/exams/provider-status")
        self.assertEqual(unconf_resp.status_code, 200)
        self.assertFalse(unconf_resp.get_json()["data"]["configured"])

    def test_generate_rejects_malformed_unsupported_and_missing_config(self) -> None:
        bad_ct = self.client.post("/api/exams/generate", data="not json", content_type="text/plain")
        self.assertEqual(bad_ct.status_code, 400)

        empty_body = self.client.post("/api/exams/generate", json={})
        self.assertEqual(empty_body.status_code, 400)

        both_modes = self.client.post(
            "/api/exams/generate",
            json={"config_id": self.ids["config_id"], "blueprint": {"total_marks": 50}},
        )
        self.assertEqual(both_modes.status_code, 400)

        unsupported = self.client.post(
            "/api/exams/generate",
            json={
                "config_id": self.ids["config_id"],
                "unexpected_param": True,
            },
        )
        self.assertEqual(unsupported.status_code, 400)
        self.assertIn("unsupported_fields", unsupported.get_json().get("details", {}))

        bad_bool = self.client.post(
            "/api/exams/generate",
            json={"config_id": self.ids["config_id"], "allow_supplementary_only": "yes"},
        )
        self.assertEqual(bad_bool.status_code, 400)

        bad_retries = self.client.post(
            "/api/exams/generate",
            json={"config_id": self.ids["config_id"], "max_validation_retries": 5},
        )
        self.assertEqual(bad_retries.status_code, 400)

        not_found = self.client.post("/api/exams/generate", json={"config_id": 999999})
        self.assertEqual(not_found.status_code, 404)

    def test_generate_rejects_invalid_blueprint_marks_before_llm_or_retrieval(self) -> None:
        stub_llm = _StubExamLLMProvider([_valid_exam_payload_json()])
        with (
            patch("app.services.paper_generation_api_service.get_llm_provider_from_config", return_value=stub_llm),
            patch("app.services.syllabus_retrieval_service.retrieve_syllabus_aware_context") as mock_ret,
        ):
            # Config has 5*1 + 6*2 = 17 marks vs total_marks = 50 -> must fail blueprint validation cleanly
            resp = self.client.post("/api/exams/generate", json={"config_id": self.ids["config_id"]})
            self.assertEqual(resp.status_code, 422)
            body = resp.get_json()
            self.assertEqual(body["status"], "error")
            self.assertEqual(body["error"], "Blueprint Validation Error")
            self.assertEqual(len(stub_llm.calls), 0)
            mock_ret.assert_not_called()

    def test_generate_missing_syllabus_blocked_and_supplementary_only_opt_in(self) -> None:
        stub_llm = _StubExamLLMProvider([_valid_exam_payload_json()])
        stub_col = self._stub_collection(include_syllabus=False)
        fake_emb = _FakeSentenceTransformer()

        with (
            patch("app.services.paper_generation_api_service.get_llm_provider_from_config", return_value=stub_llm),
            patch("app.services.retrieval_service.get_chroma_client", return_value=object()),
            patch("app.services.retrieval_service.get_or_create_collection", return_value=stub_col),
            patch("app.services.embedding_service._default_model_loader", return_value=fake_emb),
        ):
            blocked_resp = self.client.post(
                "/api/exams/generate",
                json={
                    "config_id": self.ids["config_id"],
                    "overrides": {"section_marks": {"mcq_marks": 4, "short_marks": 5}},
                },
            )
            self.assertEqual(blocked_resp.status_code, 422)
            blocked_body = blocked_resp.get_json()
            self.assertEqual(blocked_body["status"], "error")
            self.assertEqual(blocked_body["error"], "Missing Official Syllabus")
            self.assertEqual(
                blocked_body["details"].get("syllabus_status"),
                "missing_syllabus_blocked",
            )
            self.assertEqual(len(stub_llm.calls), 0)

            allowed_resp = self.client.post(
                "/api/exams/generate",
                json={
                    "config_id": self.ids["config_id"],
                    "allow_supplementary_only": True,
                    "overrides": {"section_marks": {"mcq_marks": 4, "short_marks": 5}},
                },
            )
            self.assertEqual(allowed_resp.status_code, 200)
            ok_body = allowed_resp.get_json()
            self.assertEqual(ok_body["status"], "success")
            self.assertTrue(ok_body["success"])
            data = ok_body["data"]
            self.assertEqual(data["syllabus_status"], "missing_syllabus_supplementary_only")
            self.assertTrue(any("UNVERIFIED SYLLABUS COMPLIANCE" in w for w in data["warnings"]))
            self.assertEqual(len(stub_llm.calls), 1)

    def test_generate_success_from_saved_config_separates_paper_and_answer_key(self) -> None:
        stub_llm = _StubExamLLMProvider([_valid_exam_payload_json(include_short_answer=False)])
        stub_col = self._stub_collection(include_syllabus=True)
        fake_emb = _FakeSentenceTransformer()

        with (
            patch("app.services.paper_generation_api_service.get_llm_provider_from_config", return_value=stub_llm),
            patch("app.services.retrieval_service.get_chroma_client", return_value=object()),
            patch("app.services.retrieval_service.get_or_create_collection", return_value=stub_col),
            patch("app.services.embedding_service._default_model_loader", return_value=fake_emb),
        ):
            resp = self.client.post(
                "/api/exams/generate",
                headers={"Origin": "http://127.0.0.1:5500"},
                json={
                    "config_id": self.ids["config_id"],
                    "overrides": {
                        "section_marks": {"mcq_marks": 4, "short_marks": 5},
                        "chapters_or_topics": ["Chapter 1"],
                    },
                    "max_distance": 0.6,
                },
            )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("Access-Control-Allow-Origin"), "http://127.0.0.1:5500")
        body = resp.get_json()
        self.assertEqual(body["status"], "success")
        self.assertTrue(body["success"])

        data = body["data"]
        self.assertEqual(data["syllabus_status"], "syllabus_verified")
        self.assertEqual(data["blueprint"]["source_mode"], "saved_configuration_with_overrides")
        self.assertEqual(data["blueprint"]["total_marks"], 50)
        self.assertGreaterEqual(len(data["source_attribution"]), 1)
        self.assertEqual(data["generation_meta"]["provider"], "stub-llm")
        self.assertEqual(data["generation_meta"]["validation_status"], "valid")

        # Strict separation: student-facing paper questions must not contain correct_answer
        for q in data["paper"]["questions"]:
            self.assertNotIn("correct_answer", q)

        # Only MCQs had answers returned by LLM; short questions had None -> answer_key contains 5 MCQs only
        self.assertEqual(len(data["answer_key"]), 5)
        self.assertTrue(all(item["question_type"] == "mcq" and item["correct_answer"] for item in data["answer_key"]))

    def test_generate_custom_blueprint_with_subquestions_and_optional_section(self) -> None:
        custom_exam_json = json.dumps(
            {
                "class_name": "Class 9",
                "subject_name": "Mathematics",
                "curriculum": "PCTB",
                "examination_pattern": "School",
                "examination_title": "Class 9 Custom Section Test",
                "total_marks": 12,
                "time_allowed_minutes": 40,
                "selected_chapters": ["Chapter 1"],
                "sections": [
                    {
                        "section_id": "SEC-A",
                        "section_title": "Section A — Short",
                        "instructions": "Attempt 2 out of 3.",
                        "question_type": "short",
                        "section_marks": 4,
                    },
                    {
                        "section_id": "SEC-B",
                        "section_title": "Section B — Long",
                        "instructions": "Attempt all long questions.",
                        "question_type": "long",
                        "section_marks": 8,
                    },
                ],
                "questions": [
                    {
                        "question_id": "Q1",
                        "question_number": 1,
                        "section_id": "SEC-A",
                        "question_type": "short",
                        "question_text": "Define scalar matrix.",
                        "marks": 2,
                        "difficulty_level": "Easy",
                        "correct_answer": "Diagonal matrix with equal non-zero entries.",
                    },
                    {
                        "question_id": "Q2",
                        "question_number": 2,
                        "section_id": "SEC-A",
                        "question_type": "short",
                        "question_text": "Define identity matrix.",
                        "marks": 2,
                        "difficulty_level": "Medium",
                    },
                    {
                        "question_id": "Q3",
                        "question_number": 3,
                        "section_id": "SEC-A",
                        "question_type": "short",
                        "question_text": "Define zero matrix.",
                        "marks": 2,
                        "difficulty_level": "Easy",
                    },
                    {
                        "question_id": "Q4",
                        "question_number": 4,
                        "section_id": "SEC-B",
                        "question_type": "long",
                        "question_text": "Solve the linear system using Cramer's rule.",
                        "marks": 8,
                        "difficulty_level": "Hard",
                        "subquestions": [
                            {
                                "label": "(a)",
                                "question_text": "Compute determinant |A|.",
                                "marks": 4,
                                "correct_answer": "|A| = 5",
                            },
                            {
                                "label": "(b)",
                                "question_text": "Verify solution in original equations.",
                                "marks": 4,
                            },
                        ],
                    },
                ],
                "warnings": [],
            }
        )

        stub_llm = _StubExamLLMProvider([custom_exam_json])
        stub_col = self._stub_collection(include_syllabus=True)
        fake_emb = _FakeSentenceTransformer()

        with (
            patch("app.services.paper_generation_api_service.get_llm_provider_from_config", return_value=stub_llm),
            patch("app.services.retrieval_service.get_chroma_client", return_value=object()),
            patch("app.services.retrieval_service.get_or_create_collection", return_value=stub_col),
            patch("app.services.embedding_service._default_model_loader", return_value=fake_emb),
        ):
            resp = self.client.post(
                "/api/exams/generate",
                json={
                    "blueprint": {
                        "class_id": self.ids["class_id"],
                        "subject_id": self.ids["subject_id"],
                        "curriculum_id": self.ids["curriculum_id"],
                        "class_name": "Class 9",
                        "subject_name": "Mathematics",
                        "curriculum": "PCTB",
                        "examination_pattern": "School",
                        "examination_title": "Class 9 Custom Section Test",
                        "total_marks": 12,
                        "duration_minutes": 40,
                        "difficulty_level": "Mixed",
                        "sections": [
                            {
                                "section_id": "SEC-A",
                                "section_title": "Section A — Short",
                                "instructions": "Attempt 2 out of 3.",
                                "question_type": "short",
                                "total_questions": 3,
                                "questions_to_attempt": 2,
                                "is_compulsory": False,
                                "marks_per_question": 2,
                            },
                            {
                                "section_id": "SEC-B",
                                "section_title": "Section B — Long",
                                "instructions": "Attempt all long questions.",
                                "question_type": "long",
                                "total_questions": 1,
                                "questions_to_attempt": 1,
                                "is_compulsory": True,
                                "marks_per_question": 8,
                            },
                        ],
                    }
                },
            )

        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()["data"]
        self.assertEqual(data["blueprint"]["source_mode"], "custom_blueprint")
        for q in data["paper"]["questions"]:
            self.assertNotIn("correct_answer", q)
            if q.get("subquestions"):
                for sub in q["subquestions"]:
                    self.assertNotIn("correct_answer", sub)

        # Q1 has parent correct_answer; Q4 has subquestion (a) correct_answer; Q2/Q3 have none -> 2 answer_key entries
        self.assertEqual(len(data["answer_key"]), 2)
        self.assertEqual(data["answer_key"][0]["question_id"], "Q1")
        self.assertEqual(data["answer_key"][1]["question_id"], "Q4")
        self.assertEqual(len(data["answer_key"][1]["subquestion_answers"]), 1)

    def test_generate_maps_provider_failures_and_invalid_output_to_http_errors(self) -> None:
        stub_col = self._stub_collection(include_syllabus=True)
        fake_emb = _FakeSentenceTransformer()
        valid_req = {
            "config_id": self.ids["config_id"],
            "overrides": {"section_marks": {"mcq_marks": 4, "short_marks": 5}},
        }

        cases = [
            (LLMRateLimitError("Rate limited by upstream."), 429),
            (LLMQuotaExceededError("Quota exceeded."), 402),
            (LLMTimeoutError("Provider request timed out."), 504),
            (LLMProviderUnavailableError("Provider unreachable."), 503),
            (LLMAuthenticationError("Invalid upstream key."), 502),
            # LLMResponseError triggers Phase 6.4 bounded JSON-parse repair and yields 422 on exhaustion
            (LLMResponseError("Upstream blocked response."), 422),
        ]

        for err, expected_status in cases:
            stub_llm = _StubExamLLMProvider(error_to_raise=err)
            with (
                patch("app.services.paper_generation_api_service.get_llm_provider_from_config", return_value=stub_llm),
                patch("app.services.retrieval_service.get_chroma_client", return_value=object()),
                patch("app.services.retrieval_service.get_or_create_collection", return_value=stub_col),
                patch("app.services.embedding_service._default_model_loader", return_value=fake_emb),
            ):
                resp = self.client.post("/api/exams/generate", json=valid_req)
                self.assertEqual(resp.status_code, expected_status)
                self.assertEqual(resp.get_json()["status"], "error")
                self.assertNotIn(self.SECRET_MARKER, resp.get_data(as_text=True))

        # Unconfigured LLM -> 503
        unconfigured_app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": Path(self.temp_dir.name) / "database" / "test_examcraft.db",
                "STORAGE_DIR": Path(self.temp_dir.name) / "storage",
                "VECTOR_STORE_DIR": Path(self.temp_dir.name) / "vector_store",
                "LLM_PROVIDER": "",
                "LLM_API_KEY": "",
            }
        )
        unconf_resp = unconfigured_app.test_client().post("/api/exams/generate", json=valid_req)
        self.assertEqual(unconf_resp.status_code, 503)

        # Invalid structured LLM output after retries -> 422
        bad_llm = _StubExamLLMProvider(["not valid json", "still not valid json"])
        with (
            patch("app.services.paper_generation_api_service.get_llm_provider_from_config", return_value=bad_llm),
            patch("app.services.retrieval_service.get_chroma_client", return_value=object()),
            patch("app.services.retrieval_service.get_or_create_collection", return_value=stub_col),
            patch("app.services.embedding_service._default_model_loader", return_value=fake_emb),
        ):
            bad_out_resp = self.client.post("/api/exams/generate", json={**valid_req, "max_validation_retries": 1})
            self.assertEqual(bad_out_resp.status_code, 422)
            body = bad_out_resp.get_json()
            self.assertEqual(body["error"], "Exam Output Validation Error")
            self.assertEqual(body["details"]["validation_status"], "failed")


if __name__ == "__main__":
    unittest.main()
