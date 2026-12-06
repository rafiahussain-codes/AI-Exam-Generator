"""Phase 6.4 TDD unit and integration tests for structured exam output validation."""

from __future__ import annotations

import copy
import io
import json
import sqlite3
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
from app.services.exam_generation_service import (
    ValidatedExamGenerationResult,
    generate_validated_exam,
)
from app.services.exam_output_validator import (
    SUPPORTED_QUESTION_TYPES,
    validate_exam_output,
)
from app.services.exceptions import LLMResponseError
from app.services.llm_service import (
    BaseLLMProvider,
    LLMGenerationRequest,
    LLMGenerationResponse,
    LLMUsage,
    register_llm_provider,
)
from app.services.vector_store_service import clear_client_cache
from tests.test_phase6_3_syllabus_retrieval import _DeterministicAxisEncoder


def _valid_exam_payload() -> dict:
    return {
        "class_name": "Class 9",
        "subject_name": "Mathematics",
        "curriculum": "Punjab Curriculum and Textbook Board (PCTB)",
        "examination_pattern": "School Examination",
        "examination_title": "Class 9 Mathematics Term Exam",
        "total_marks": 20,
        "time_allowed_minutes": 45,
        "selected_chapters": ["Unit 1: Real Numbers"],
        "sections": [
            {
                "section_id": "SEC-A",
                "section_title": "Section A — Multiple Choice Questions",
                "instructions": "Choose the correct option.",
                "question_type": "mcq",
                "section_marks": 2,
            },
            {
                "section_id": "SEC-B",
                "section_title": "Section B — Short & Numerical Questions",
                "instructions": "Answer all questions concisely.",
                "question_type": "short",
                "section_marks": 18,
            },
        ],
        "questions": [
            {
                "question_id": "Q1",
                "question_number": 1,
                "section_id": "SEC-A",
                "question_type": "mcq",
                "question_text": "Which of the following represents a rational number?",
                "marks": 1,
                "difficulty_level": "Easy",
                "options": ["sqrt(2)", "pi", "3/4", "e"],
                "correct_answer": "3/4",
                "subquestions": None,
                "source_document_id": 1,
                "source_chunk_id": "doc_1_chunk_0",
                "source_reference": "math9_pctb_textbook_u1.txt",
                "chapter": "Unit 1",
                "topic": "Real Numbers",
            },
            {
                "question_id": "Q2",
                "question_number": 2,
                "section_id": "SEC-A",
                "question_type": "fill_in_blank",
                "question_text": "A rational number is written as p/q where q is not ___.",
                "marks": 1,
                "difficulty_level": "Easy",
                "options": None,
                "correct_answer": "zero",
                "subquestions": None,
                "source_document_id": 1,
                "source_chunk_id": "doc_1_chunk_0",
                "source_reference": "math9_pctb_textbook_u1.txt",
                "chapter": "Unit 1",
                "topic": "Real Numbers",
            },
            {
                "question_id": "Q3",
                "question_number": 3,
                "section_id": "SEC-B",
                "question_type": "definition",
                "question_text": "Define an irrational number with an example.",
                "marks": 2,
                "difficulty_level": "Easy",
                "options": None,
                "correct_answer": "Cannot be written as p/q.",
                "subquestions": None,
                "source_document_id": None,
                "source_chunk_id": None,
                "source_reference": None,
                "chapter": "Unit 1",
                "topic": "Real Numbers",
            },
            {
                "question_id": "Q4",
                "question_number": 4,
                "section_id": "SEC-B",
                "question_type": "short",
                "question_text": "Classify terminating vs recurring decimals.",
                "marks": 2,
                "difficulty_level": "Medium",
                "options": None,
                "correct_answer": "Terminating ends after finite digits.",
                "subquestions": None,
                "source_document_id": None,
                "source_chunk_id": None,
                "source_reference": None,
                "chapter": "Unit 1",
                "topic": "Real Numbers",
            },
            {
                "question_id": "Q5",
                "question_number": 5,
                "section_id": "SEC-B",
                "question_type": "numerical",
                "question_text": "Express 0.25 and 0.333... as fractions p/q.",
                "marks": 4,
                "difficulty_level": "Medium",
                "options": None,
                "correct_answer": "1/4 and 1/3",
                "subquestions": None,
                "source_document_id": None,
                "source_chunk_id": None,
                "source_reference": None,
                "chapter": "Unit 1",
                "topic": "Real Numbers",
            },
            {
                "question_id": "Q6",
                "question_number": 6,
                "section_id": "SEC-B",
                "question_type": "long",
                "question_text": "Solve the two parts on real number properties:",
                "marks": 10,
                "difficulty_level": "Hard",
                "options": None,
                "correct_answer": "Complete proofs for parts (a) and (b).",
                "subquestions": [
                    {"label": "a", "question_text": "Show that 0 is a rational number.", "marks": 5, "correct_answer": "0 = 0/1"},
                    {"label": "b", "question_text": "Distinguish between surds and non-surd radicals.", "marks": 5, "correct_answer": "Rational radicand vs irrational radicand"},
                ],
                "source_document_id": None,
                "source_chunk_id": None,
                "source_reference": None,
                "chapter": "Unit 1",
                "topic": "Real Numbers",
            },
        ],
        "warnings": [],
    }


class ExamOutputValidatorUnitTestCase(unittest.TestCase):
    """Unit tests covering JSON parsing, strict schema validation, extra fields, and semantic rules."""

    def test_valid_exam_payload_with_all_supported_question_types_passes(self) -> None:
        self.assertEqual(
            set(SUPPORTED_QUESTION_TYPES),
            {"mcq", "short", "long", "numerical", "definition", "fill_in_blank"},
        )
        raw = json.dumps(_valid_exam_payload())
        res = validate_exam_output(raw)
        self.assertTrue(res.is_valid)
        self.assertEqual(res.validation_status, "valid")
        self.assertEqual(res.errors, [])
        self.assertEqual(len(res.validated_data["questions"]), 6)

    def test_invalid_json_empty_response_and_non_object_root_fail_cleanly(self) -> None:
        for bad_raw in ("", "   ", "not json {", "[1, 2, 3]"):
            res = validate_exam_output(bad_raw)
            self.assertFalse(res.is_valid)
            self.assertEqual(res.validation_status, "failed")
            self.assertIsNone(res.validated_data)
            self.assertEqual(res.errors[0]["stage"], "json_parsing")

    def test_missing_fields_wrong_types_and_extra_fields_rejected(self) -> None:
        # Missing required top-level field
        p1 = _valid_exam_payload()
        del p1["examination_title"]
        r1 = validate_exam_output(p1)
        self.assertFalse(r1.is_valid)
        self.assertEqual(r1.errors[0]["stage"], "schema_validation")

        # Incorrect type (boolean marks!)
        p2 = _valid_exam_payload()
        p2["total_marks"] = True
        r2 = validate_exam_output(p2)
        self.assertFalse(r2.is_valid)

        # Unexpected extra field at top-level and inside question
        p3 = _valid_exam_payload()
        p3["unexpected_admin_secret"] = "leak"
        p3["questions"][0]["rogue_field"] = 123
        r3 = validate_exam_output(p3)
        self.assertFalse(r3.is_valid)
        self.assertTrue(any("unexpected" in e["message"].lower() or "extra" in e["code"].lower() for e in r3.errors))

        # Empty questions list rejected
        p4 = _valid_exam_payload()
        p4["questions"] = []
        r4 = validate_exam_output(p4)
        self.assertFalse(r4.is_valid)

    def test_invalid_question_types_mcq_options_marks_and_nested_subquestions(self) -> None:
        # Unsupported question type
        p1 = _valid_exam_payload()
        p1["questions"][0]["question_type"] = "essay_unsupported"
        self.assertFalse(validate_exam_output(p1).is_valid)

        # Invalid MCQ: < 4 options, duplicate options, or missing/unmatched correct_answer
        p2 = _valid_exam_payload()
        p2["questions"][0]["options"] = ["A", "A"]
        r2 = validate_exam_output(p2)
        self.assertFalse(r2.is_valid)

        p3 = _valid_exam_payload()
        p3["questions"][0]["correct_answer"] = ""
        r3 = validate_exam_output(p3)
        self.assertFalse(r3.is_valid)

        p4 = _valid_exam_payload()
        p4["questions"][0]["correct_answer"] = "nonexistent_option"
        r4 = validate_exam_output(p4)
        self.assertFalse(r4.is_valid)

        # Invalid marks (0 or negative)
        p5 = _valid_exam_payload()
        p5["questions"][2]["marks"] = 0
        self.assertFalse(validate_exam_output(p5).is_valid)

        # Invalid nested subquestion (empty text + negative marks -> caught at schema_validation)
        p6 = _valid_exam_payload()
        p6["questions"][5]["subquestions"][0]["question_text"] = "   "
        p6["questions"][5]["subquestions"][1]["marks"] = -1
        r6 = validate_exam_output(p6)
        self.assertFalse(r6.is_valid)
        self.assertTrue(any(e["stage"] == "schema_validation" for e in r6.errors))

        # Semantically mismatched subquestion marks sum (3 + 3 != parent 10) -> caught at semantic_validation
        p6_sem = _valid_exam_payload()
        p6_sem["questions"][5]["subquestions"][0]["marks"] = 3
        p6_sem["questions"][5]["subquestions"][1]["marks"] = 3
        r6_sem = validate_exam_output(p6_sem)
        self.assertFalse(r6_sem.is_valid)
        self.assertTrue(any(e["stage"] == "semantic_validation" for e in r6_sem.errors))

        # Duplicate question text / question_number / question_id caught cleanly
        p7 = _valid_exam_payload()
        dup_q = copy.deepcopy(p7["questions"][3])
        dup_q["question_id"] = "Q4_DUP"
        dup_q["question_number"] = 99
        p7["questions"].append(dup_q)
        r7 = validate_exam_output(p7)
        self.assertFalse(r7.is_valid)
        self.assertTrue(any(e["stage"] == "semantic_validation" for e in r7.errors))


class ValidatedExamGenerationIntegrationTestCase(unittest.TestCase):
    """Integration tests connecting Phase 6.3 retrieval, LLM provider, bounded repair retries, and Phase 6.4 validator."""

    def setUp(self) -> None:
        clear_model_cache()
        clear_client_cache()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.secret = "AIzaSecretPhase64DoNotLeak99"
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": self.root / "database" / "test_examcraft.db",
                "STORAGE_DIR": self.root / "storage",
                "VECTOR_STORE_DIR": self.root / "vector_store",
                "CHROMA_COLLECTION_NAME": "test_p64_chunks",
                "CHUNK_SIZE": 400,
                "CHUNK_OVERLAP": 30,
                "LLM_PROVIDER": "mock_p64",
                "LLM_API_KEY": self.secret,
                "LLM_MODEL": "mock-gemini",
                "LLM_MAX_INPUT_CHARS": 24000,
            }
        )
        self.client = self.app.test_client()
        self.refs = self._seed_docs()

    def tearDown(self) -> None:
        clear_model_cache()
        clear_client_cache()
        self.temp_dir.cleanup()

    def _seed_docs(self) -> dict[str, int]:
        classes = self.client.get("/api/classes").get_json()["data"]
        class_9 = next(c for c in classes if c["grade_level"] == 9)
        pctb_id = self.client.get("/api/curricula").get_json()["data"][0]["id"]
        conn = sqlite3.connect(self.db_path) if hasattr(self, "db_path") else sqlite3.connect(self.root / "database" / "test_examcraft.db")
        math_id = conn.execute("SELECT id FROM subjects WHERE code = 'MATH';").fetchone()[0]
        conn.close()

        def upload_index(fname: str, text: str, doc_type: str) -> int:
            r = self.client.post(
                "/api/documents",
                data={
                    "class_id": str(class_9["id"]),
                    "subject_id": str(math_id),
                    "curriculum_id": str(pctb_id),
                    "document_type": doc_type,
                    "file": (io.BytesIO(text.encode("utf-8")), fname),
                },
                content_type="multipart/form-data",
            )
            self.assertEqual(r.status_code, 201)
            did = r.get_json()["data"]["id"]
            with patch(
                "app.services.embedding_service._default_model_loader",
                return_value=_DeterministicAxisEncoder(dimension=384),
            ):
                self.assertEqual(self.client.post(f"/api/documents/{did}/index", json={}).status_code, 200)
            return did

        syl_id = upload_index("syl.txt", "Syllabus Unit 1: Rational numbers and real numbers.", "Syllabus")
        tb_id = upload_index("tb.txt", "Textbook Unit 1: Rational numbers can be written as p/q.", "Textbook")
        return {"class_9_id": class_9["id"], "math_id": math_id, "pctb_id": pctb_id, "syl_id": syl_id, "tb_id": tb_id}

    def _input(self) -> dict:
        return {
            "class_id": self.refs["class_9_id"],
            "class_name": "Class 9",
            "subject_id": self.refs["math_id"],
            "subject_name": "Mathematics",
            "curriculum_id": self.refs["pctb_id"],
            "curriculum": "Punjab Curriculum and Textbook Board (PCTB)",
            "examination_pattern": "School Examination",
            "examination_title": "Class 9 Mathematics Term Exam",
            "total_marks": 20,
            "duration_minutes": 45,
            "difficulty_level": "Mixed",
            "mcq_count": 1,
            "short_question_count": 2,
            "long_question_count": 1,
            "numerical_count": 1,
            "chapters_or_topics": ["Rational numbers"],
        }

    def test_repair_retry_succeeds_after_initial_invalid_output_with_phase6_3_retrieval(self) -> None:
        calls = {"n": 0}
        seen_prompts: list[str] = []

        class _RepairingProvider(BaseLLMProvider):
            provider_name = "mock_repair"

            def generate(self, req: LLMGenerationRequest) -> LLMGenerationResponse:
                calls["n"] += 1
                seen_prompts.append(req.prompt)
                if calls["n"] == 1:
                    bad = _valid_exam_payload()
                    bad["questions"][0]["options"] = ["OnlyOne"]  # invalid MCQ options
                    bad_text = json.dumps(bad)
                    return LLMGenerationResponse(
                        text=bad_text,
                        parsed_json=bad,
                        provider=self.provider_name,
                        model=self.model,
                        attempts=1,
                        usage=LLMUsage(prompt_tokens=10, completion_tokens=10, total_tokens=20),
                    )
                good = _valid_exam_payload()
                return LLMGenerationResponse(
                    text=json.dumps(good),
                    parsed_json=good,
                    provider=self.provider_name,
                    model=self.model,
                    attempts=1,
                    usage=LLMUsage(prompt_tokens=12, completion_tokens=15, total_tokens=27),
                )

        register_llm_provider("mock_repair", _RepairingProvider)
        cfg = dict(self.app.config)
        cfg["LLM_PROVIDER"] = "mock_repair"

        with self.app.app_context(), patch(
            "app.services.embedding_service._default_model_loader",
            return_value=_DeterministicAxisEncoder(dimension=384),
        ):
            from app.database import get_db

            res = generate_validated_exam(
                self._input(),
                conn=get_db(),
                use_syllabus_retrieval=True,
                app_config=cfg,
                max_validation_retries=1,
            )

        self.assertIsInstance(res, ValidatedExamGenerationResult)
        self.assertTrue(res.is_valid)
        self.assertEqual(res.validation_status, "valid")
        self.assertEqual(res.retry_count, 1)
        self.assertEqual(calls["n"], 2)
        self.assertIn("options", seen_prompts[1].lower())
        self.assertEqual(res.syllabus_status, "syllabus_verified")
        self.assertGreaterEqual(len(res.source_attribution), 2)
        self.assertEqual(res.usage.total_tokens, 47)

    def test_bounded_retry_exhaustion_returns_structured_failure_never_converts_invalid_and_no_secret_leak(self) -> None:
        calls = {"n": 0}

        class _AlwaysInvalidProvider(BaseLLMProvider):
            provider_name = "mock_always_bad"

            def generate(self, req: LLMGenerationRequest) -> LLMGenerationResponse:
                calls["n"] += 1
                bad = _valid_exam_payload()
                bad["questions"][0]["marks"] = 0  # invalid marks
                return LLMGenerationResponse(
                    text=json.dumps(bad),
                    parsed_json=bad,
                    provider=self.provider_name,
                    model=self.model,
                    attempts=1,
                )

        register_llm_provider("mock_always_bad", _AlwaysInvalidProvider)
        cfg = dict(self.app.config)
        cfg["LLM_PROVIDER"] = "mock_always_bad"

        res = generate_validated_exam(
            {**self._input(), "reference_context": []},
            use_syllabus_retrieval=False,
            app_config=cfg,
            max_validation_retries=1,
        )
        self.assertFalse(res.is_valid)
        self.assertEqual(res.validation_status, "failed")
        self.assertIsNone(res.validated_data)
        self.assertEqual(res.retry_count, 1)
        self.assertEqual(calls["n"], 2)  # initial attempt + 1 repair retry (strictly bounded)
        self.assertTrue(any("marks" in e["path"] for e in res.errors))
        self.assertNotIn(self.secret, json.dumps(res.errors))

        # Optional raise_on_invalid=True raises LLMResponseError cleanly without leaking key
        with self.assertRaises(LLMResponseError) as err_ctx:
            generate_validated_exam(
                {**self._input(), "reference_context": []},
                use_syllabus_retrieval=False,
                app_config=cfg,
                max_validation_retries=0,
                raise_on_invalid=True,
            )
        self.assertNotIn(self.secret, err_ctx.exception.message)
        self.assertNotIn(self.secret, json.dumps(err_ctx.exception.details))


if __name__ == "__main__":
    unittest.main()
