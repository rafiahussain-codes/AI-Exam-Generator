"""Phase 8.3 TDD unit and integration tests for Universal and Subject-Specific Paper Validation."""

from __future__ import annotations

import copy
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
from app.services.blueprint_service import ExaminationBlueprint, build_examination_blueprint
from app.services.exceptions import LLMProviderUnavailableError
from app.services.llm_service import BaseLLMProvider, LLMGenerationRequest, LLMGenerationResponse, LLMUsage
from app.services.paper_validation_service import (
    acknowledge_paper_warnings,
    evaluate_paper_content,
    get_saved_validation_report,
    run_universal_validation,
    validate_paper_revision,
)
from app.services.subject_config_service import DEFAULT_SUBJECT_DEFINITIONS


def _sample_blueprint_input() -> dict:
    return {
        "class_name": "Class 9",
        "subject_name": "Mathematics",
        "curriculum": "PCTB",
        "examination_pattern": "School",
        "examination_title": "Class 9 Mathematics Term Exam",
        "total_marks": 20,
        "duration_minutes": 60,
        "difficulty_level": "Mixed",
        "chapters_or_topics": ["Matrices", "Determinants"],
        "sections": [
            {
                "section_id": "SEC-A",
                "section_title": "Objective MCQs",
                "instructions": "Attempt all MCQs.",
                "question_types": ["mcq"],
                "total_questions": 4,
                "questions_to_attempt": 4,
                "marks_per_question": 1,
                "is_compulsory": True,
            },
            {
                "section_id": "SEC-B",
                "section_title": "Short Questions (Attempt any 4 out of 6)",
                "instructions": "Attempt any four (4) short questions.",
                "question_types": ["short"],
                "total_questions": 6,
                "questions_to_attempt": 4,
                "marks_per_question": 4,
                "is_compulsory": False,
            },
        ],
    }


def _sample_student_paper_and_key() -> tuple[dict, list[dict]]:
    paper = {
        "class_name": "Class 9",
        "subject_name": "Mathematics",
        "curriculum": "PCTB",
        "examination_pattern": "School",
        "examination_title": "Class 9 Mathematics Term Exam",
        "total_marks": 20,
        "time_allowed_minutes": 60,
        "selected_chapters": ["Matrices", "Determinants"],
        "sections": [
            {
                "section_id": "SEC-A",
                "section_title": "Objective MCQs",
                "instructions": "Attempt all MCQs.",
                "question_type": "mcq",
                "section_marks": 4,
            },
            {
                "section_id": "SEC-B",
                "section_title": "Short Questions (Attempt any 4 out of 6)",
                "instructions": "Attempt any four (4) short questions.",
                "question_type": "short",
                "section_marks": 16,
            },
        ],
        "questions": [],
        "warnings": [],
    }
    answer_key: list[dict] = []

    mcq_prompts = [
        ("How many rows are present inside an order 2 by 3 rectangular matrix?", "Matrices", "Order of Matrix", ["3", "2", "5", "6"], "2"),
        ("Which type of square matrix contains ones along its main diagonal and zeros elsewhere?", "Matrices", "Identity Matrix", ["Scalar", "Identity", "Null", "Skew"], "Identity"),
        ("When is a square matrix called a singular matrix under determinant rules?", "Determinants", "Singular Matrix", ["Det = 1", "Det = 0", "Det > 0", "Det < 0"], "Det = 0"),
        ("What happens to determinant sign when two adjacent rows are swapped?", "Determinants", "Row Operations", ["Doubles", "Negates", "Zeroes", "Squares"], "Negates"),
    ]
    for i, (prompt, chap, topic, opts, ans) in enumerate(mcq_prompts, start=1):
        qid = f"Q{i}"
        paper["questions"].append(
            {
                "question_id": qid,
                "question_number": i,
                "section_id": "SEC-A",
                "question_type": "mcq",
                "question_text": prompt,
                "marks": 1,
                "difficulty_level": "Easy" if i <= 2 else "Medium",
                "options": opts,
                "source_document_id": 1,
                "source_chunk_id": f"chunk_{i}",
                "source_reference": f"Chapter 1 {chap}",
                "chapter": chap,
                "topic": topic,
            }
        )
        answer_key.append(
            {
                "question_id": qid,
                "question_number": i,
                "section_id": "SEC-A",
                "question_type": "mcq",
                "marks": 1,
                "correct_answer": ans,
                "subquestion_answers": [],
            }
        )

    short_topics = [
        ("Matrices", "Transpose of Matrix", "Find the transpose of [[1, 2], [3, 4]] in standard form."),
        ("Matrices", "Symmetric Matrix", "Define a symmetric matrix and give one 2x2 numeric example."),
        ("Determinants", "Singular Matrix", "Find k if [[2, k], [4, 6]] is a singular matrix."),
        ("Determinants", "Multiplicative Inverse", "Calculate the determinant of matrix [[3, 1], [5, 2]]."),
        ("Matrices", "Row Matrix", "Explain the difference between a row matrix and a column matrix."),
        ("Determinants", "Adjoint of Matrix", "Write the adjoint of [[2, -1], [3, 5]] clearly."),
    ]
    for idx, (chap, topic, qtext) in enumerate(short_topics, start=5):
        qid = f"Q{idx}"
        paper["questions"].append(
            {
                "question_id": qid,
                "question_number": idx,
                "section_id": "SEC-B",
                "question_type": "short",
                "question_text": qtext,
                "marks": 4,
                "difficulty_level": "Medium" if idx <= 8 else "Hard",
                "source_document_id": 1,
                "source_chunk_id": f"chunk_{idx}",
                "source_reference": f"Chapter {chap}",
                "chapter": chap,
                "topic": topic,
            }
        )
        answer_key.append(
            {
                "question_id": qid,
                "question_number": idx,
                "section_id": "SEC-B",
                "question_type": "short",
                "marks": 4,
                "correct_answer": f"Model solution for {topic}.",
                "subquestion_answers": [],
            }
        )

    return paper, answer_key


class Phase83UniversalValidationUnitTestCase(unittest.TestCase):
    """TDD tests for Universal Validation rules, optional marks, duplicates, and severity."""

    def setUp(self) -> None:
        self.blueprint = build_examination_blueprint(_sample_blueprint_input())

    def test_valid_paper_with_optional_questions_passes_with_zero_errors(self) -> None:
        paper, answer_key = _sample_student_paper_and_key()
        bp_dict = {
            "total_marks": self.blueprint.total_marks,
            "total_printed_marks": self.blueprint.total_printed_marks,
            "duration_minutes": self.blueprint.duration_minutes,
            "selected_chapters": ["Matrices", "Determinants"],
            "sections": [s.to_prompt_dict() for s in self.blueprint.sections],
        }
        issues = run_universal_validation(paper, answer_key, blueprint=bp_dict)
        blocking = [i for i in issues if i["severity"] == "error"]
        self.assertEqual(blocking, [], f"Expected 0 errors on optional-choice blueprint paper, got: {blocking}")

    def test_structural_and_marks_mismatch_produce_blocking_errors(self) -> None:
        paper, answer_key = _sample_student_paper_and_key()
        # Break total marks, duplicate question_id & question_number, empty text, invalid MCQ options
        paper["total_marks"] = 99
        paper["questions"][1]["question_id"] = paper["questions"][0]["question_id"]
        paper["questions"][1]["question_number"] = paper["questions"][0]["question_number"]
        paper["questions"][2]["question_text"] = "  "
        paper["questions"][3]["options"] = ["Same", "Same", "OnlyThree"]
        answer_key[3]["correct_answer"] = ""

        issues = run_universal_validation(paper, answer_key)
        error_codes = {i["rule_code"] for i in issues if i["severity"] == "error"}
        self.assertIn("TOTAL_MARKS_MISMATCH", error_codes)
        self.assertIn("DUPLICATE_QUESTION_ID", error_codes)
        self.assertIn("DUPLICATE_QUESTION_NUMBER", error_codes)
        self.assertIn("EMPTY_QUESTION_TEXT", error_codes)
        self.assertIn("MCQ_OPTIONS_INVALID", error_codes)
        self.assertIn("MCQ_ANSWER_KEY_MISSING", error_codes)

    def test_duplicate_and_near_duplicate_detection(self) -> None:
        paper, answer_key = _sample_student_paper_and_key()
        # Exact normalized duplicate
        paper["questions"][5]["question_text"] = paper["questions"][4]["question_text"].upper()
        # High similarity near-duplicate
        paper["questions"][7]["question_text"] = (
            "Explain the key difference between row matrix and column matrix in detail."
        )

        issues = run_universal_validation(paper, answer_key)
        by_code = {i["rule_code"]: i for i in issues}
        self.assertIn("DUPLICATE_QUESTION_TEXT", by_code)
        self.assertEqual(by_code["DUPLICATE_QUESTION_TEXT"]["severity"], "error")
        self.assertIn("POTENTIAL_DUPLICATE_QUESTION", by_code)
        self.assertEqual(by_code["POTENTIAL_DUPLICATE_QUESTION"]["severity"], "warning")

    def test_missing_source_metadata_and_out_of_syllabus_are_warnings_not_blocking_errors(self) -> None:
        paper, answer_key = _sample_student_paper_and_key()
        # Strip source metadata on Q1 -> warning, NOT blocking error
        paper["questions"][0]["source_document_id"] = None
        paper["questions"][0]["source_chunk_id"] = None
        paper["questions"][0]["source_reference"] = None
        # Put Q2 clearly outside selected chapters (Matrices, Determinants)
        paper["questions"][1]["chapter"] = "Trigonometry"
        paper["questions"][1]["topic"] = "Sine Ratios"

        bp_dict = {"selected_chapters": ["Matrices", "Determinants"], "chapters_or_topics": ["Matrices", "Determinants"]}
        issues = run_universal_validation(paper, answer_key, blueprint=bp_dict)
        warnings = [i for i in issues if i["severity"] == "warning"]
        errors = [i for i in issues if i["severity"] == "error"]
        warn_codes = {w["rule_code"] for w in warnings}
        self.assertIn("SOURCE_REFERENCE_MISSING", warn_codes)
        self.assertIn("OUT_OF_SYLLABUS_TOPIC", warn_codes)
        self.assertEqual(errors, [])

    def test_issue_structure_has_all_required_fields(self) -> None:
        paper, answer_key = _sample_student_paper_and_key()
        paper["questions"][0]["source_document_id"] = None
        paper["questions"][0]["source_chunk_id"] = None
        paper["questions"][0]["source_reference"] = None
        issues = run_universal_validation(paper, answer_key)
        self.assertGreater(len(issues), 0)
        for issue in issues:
            for key in (
                "issue_id",
                "severity",
                "rule_code",
                "message",
                "affected_question_ids",
                "affected_section_id",
                "recommended_action",
                "evidence",
            ):
                self.assertIn(key, issue)
            self.assertIn(issue["severity"], {"error", "warning", "suggestion"})


def _subject_cfg(code: str) -> dict:
    for item in DEFAULT_SUBJECT_DEFINITIONS:
        if item["code"] == code:
            return copy.deepcopy(item)
    raise AssertionError(f"Missing subject code {code}")


class Phase83SubjectValidatorsUnitTestCase(unittest.TestCase):
    """TDD unit tests verifying modular validators for all 9 registered subjects."""

    def _base_paper(self, subject_name: str, qtype: str, qtext: str, answer: str | None = "Answer") -> tuple[dict, list[dict]]:
        paper = {
            "class_name": "Class 6",
            "subject_name": subject_name,
            "curriculum": "PCTB",
            "examination_pattern": "School",
            "examination_title": f"{subject_name} Test",
            "total_marks": 5,
            "time_allowed_minutes": 30,
            "selected_chapters": ["Unit 1"],
            "sections": [
                {
                    "section_id": "SEC-1",
                    "section_title": "Section 1",
                    "instructions": "Attempt the question.",
                    "question_type": qtype,
                    "section_marks": 5,
                }
            ],
            "questions": [
                {
                    "question_id": "Q1",
                    "question_number": 1,
                    "section_id": "SEC-1",
                    "question_type": qtype,
                    "question_text": qtext,
                    "marks": 5,
                    "difficulty_level": "Medium",
                    "source_document_id": 1,
                    "source_chunk_id": "c1",
                    "source_reference": "Unit 1",
                    "chapter": "Unit 1",
                    "topic": "Core Topic",
                }
            ],
            "warnings": [],
        }
        ak = (
            [
                {
                    "question_id": "Q1",
                    "question_number": 1,
                    "section_id": "SEC-1",
                    "question_type": qtype,
                    "marks": 5,
                    "correct_answer": answer,
                    "subquestion_answers": [],
                }
            ]
            if answer is not None
            else []
        )
        return paper, ak

    def test_mathematics_validator_checks_expressions_units_and_arithmetic(self) -> None:
        paper, ak = self._base_paper("Mathematics", "numerical", "Calculate ((12 + 8 and find result.", "99")
        report, _ = evaluate_paper_content(paper, ak, subject_config=_subject_cfg("MATH"))
        codes = {i["rule_code"] for i in report["issues"]}
        self.assertIn("MATH_UNBALANCED_EXPRESSION", codes)

        paper2, ak2 = self._base_paper("Mathematics", "numerical", "Evaluate 12 + 8.", "25")
        report2, _ = evaluate_paper_content(paper2, ak2, subject_config=_subject_cfg("MATH"))
        codes2 = {i["rule_code"]: i["severity"] for i in report2["issues"]}
        self.assertEqual(codes2.get("MATH_ARITHMETIC_ANSWER_MISMATCH"), "error")

        paper3, ak3 = self._base_paper(
            "Mathematics",
            "numerical",
            "Find the area of a rectangle of length 5 cm and width 4 cm.",
            "20",
        )
        report3, _ = evaluate_paper_content(paper3, ak3, subject_config=_subject_cfg("MATH"))
        self.assertIn("MATH_MISSING_UNITS", {i["rule_code"] for i in report3["issues"]})

    def test_english_validator_checks_comprehension_and_blanks(self) -> None:
        paper, ak = self._base_paper(
            "English",
            "short",
            "Read the passage and answer the comprehension questions briefly.",
            "Sample answer.",
        )
        report, _ = evaluate_paper_content(paper, ak, subject_config=_subject_cfg("ENG"))
        self.assertIn("ENG_COMPREHENSION_PASSAGE_MISSING", {i["rule_code"] for i in report["issues"]})

        paper2, ak2 = self._base_paper(
            "English",
            "fill_in_blank",
            "Ali goes to school every morning.",
            "daily",
        )
        report2, _ = evaluate_paper_content(paper2, ak2, subject_config=_subject_cfg("ENG"))
        self.assertIn("ENG_BLANK_PLACEHOLDER_MISSING", {i["rule_code"] for i in report2["issues"]})

    def test_urdu_validator_preserves_mixed_text_and_detects_corruption_and_tashreeh(self) -> None:
        # Valid mixed Urdu + English must pass with 0 errors
        paper_ok, ak_ok = self._base_paper(
            "Urdu",
            "short",
            "اردو زبان اور grammar کے بنیادی اصول مختصراً بیان کریں۔",
            "جواب: بنیادی اصول درج ذیل ہیں۔",
        )
        report_ok, _ = evaluate_paper_content(paper_ok, ak_ok, subject_config=_subject_cfg("URD"))
        self.assertEqual([i for i in report_ok["issues"] if i["severity"] == "error"], [])

        # Replacement char / corrupted encoding -> error; tashreeh without verse -> warning
        paper_bad, ak_bad = self._base_paper(
            "Urdu",
            "long",
            "مندرجہ ذیل شعر کی تشریح کریں \ufffd",
            "تشریح",
        )
        report_bad, _ = evaluate_paper_content(paper_bad, ak_bad, subject_config=_subject_cfg("URD"))
        codes = {i["rule_code"]: i["severity"] for i in report_bad["issues"]}
        self.assertEqual(codes.get("TEXT_ENCODING_CORRUPTED"), "error")
        self.assertEqual(codes.get("URD_REFERENCE_EXCERPT_MISSING"), "warning")

    def test_islamiat_and_waqfiyat_and_sst_flag_source_review_as_warnings(self) -> None:
        for code, name, prompt, expected_rule in (
            ("ISL", "Islamiat", "Translate the given Quranic ayah and explain its theme.", "ISL_SOURCE_REFERENCE_REVIEW"),
            ("WQA", "Waqfiyat-e-Aamma", "Identify the national flower of Pakistan and describe it.", "WQA_FACTUAL_SOURCE_MISSING"),
            ("SST", "Social Studies", "Explain the Lahore Resolution of 1940 and its key city.", "SST_FACTUAL_DATE_LOCATION_REVIEW"),
        ):
            paper, ak = self._base_paper(name, "short", prompt, "Model answer.")
            paper["questions"][0]["source_document_id"] = None
            paper["questions"][0]["source_chunk_id"] = None
            paper["questions"][0]["source_reference"] = None
            report, _ = evaluate_paper_content(paper, ak, subject_config=_subject_cfg(code))
            codes = {i["rule_code"]: i["severity"] for i in report["issues"]}
            self.assertEqual(codes.get(expected_rule), "warning", f"Missing {expected_rule} for {code}")
            self.assertEqual([i for i in report["issues"] if i["severity"] == "error"], [])

    def test_science_cs_and_other_validators(self) -> None:
        # Science numerical missing units / diagram check
        sci_paper, sci_ak = self._base_paper(
            "Science",
            "short",
            "Observe the given diagram of a plant cell and label any three organelles.",
            "Nucleus, vacuole, cell wall",
        )
        sci_report, _ = evaluate_paper_content(sci_paper, sci_ak, subject_config=_subject_cfg("SCI"))
        self.assertIn("SCI_DIAGRAM_REFERENCE_CHECK", {i["rule_code"] for i in sci_report["issues"]})

        # Computer Science output question missing code block/snippet
        cs_paper, cs_ak = self._base_paper(
            "Computer Science",
            "short",
            "Trace the program and write what output will be displayed on screen.",
            None,
        )
        cs_report, _ = evaluate_paper_content(cs_paper, cs_ak, subject_config=_subject_cfg("CS"))
        cs_codes = {i["rule_code"] for i in cs_report["issues"]}
        self.assertIn("CS_CODE_INPUT_MISSING", cs_codes)
        self.assertIn("CS_ANSWER_KEY_REVIEW", cs_codes)

        # Other subject honors configurable validation_rules
        other_cfg = _subject_cfg("OTHER")
        other_cfg["validation_rules"]["require_answer_key_for_all_types"] = True
        other_paper, other_ak = self._base_paper("Other", "short", "Summarize Chapter 1 notes.", None)
        other_report, _ = evaluate_paper_content(other_paper, other_ak, subject_config=other_cfg)
        self.assertIn("CONFIGURED_ANSWER_KEY_MISSING", {i["rule_code"] for i in other_report["issues"]})


class _StubReviewLLM(BaseLLMProvider):
    provider_name = "stub-review"

    def __init__(self, response_text: str | None = None, *, error: Exception | None = None) -> None:
        super().__init__(api_key="test-key", model="stub-review-v1")
        self._text = response_text or '{"findings": []}'
        self._error = error

    def generate(self, req: LLMGenerationRequest) -> LLMGenerationResponse:
        if self._error is not None:
            raise self._error
        parsed = json.loads(self._text) if self._text.strip().startswith("{") else None
        return LLMGenerationResponse(
            text=self._text,
            provider=self.provider_name,
            model=self.model,
            attempts=1,
            parsed_json=parsed,
            finish_reason="STOP",
            usage=LLMUsage(prompt_tokens=40, completion_tokens=30, total_tokens=70),
        )


class Phase83ValidationApiIntegrationTestCase(unittest.TestCase):
    """Integration tests for /validate, /validation, /acknowledge, readiness, and all 9 subjects."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(self.temp_dir.name)
        self.db_path = base / "database" / "test_phase8_3.db"
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": self.db_path,
                "STORAGE_DIR": base / "storage",
                "VECTOR_STORE_DIR": base / "vector_store",
                "CHROMA_ANONYMIZED_TELEMETRY": False,
                "AUTO_INDEX_ON_UPLOAD": False,
            }
        )
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _create_persisted_paper(self, *, subject_code: str = "MATH", clean_sources: bool = False) -> int:
        from app.database import db_session
        from app.services.paper_history_service import create_generated_paper_record

        subs = self.client.get("/api/subjects").get_json()["data"]
        subj = next(s for s in subs if s["code"] == subject_code)
        classes = self.client.get("/api/classes").get_json()["data"]
        c9 = next(c for c in classes if c["grade_level"] == 9)

        paper, ak = _sample_student_paper_and_key()
        paper["subject_name"] = subj["name"]
        paper["examination_title"] = f"Class 9 {subj['name']} Paper"
        if not clean_sources:
            paper["questions"][0]["source_document_id"] = None
            paper["questions"][0]["source_chunk_id"] = None
            paper["questions"][0]["source_reference"] = None

        with db_session(self.db_path) as conn:
            created = create_generated_paper_record(
                conn,
                title=paper["examination_title"],
                total_marks=paper["total_marks"],
                time_allowed=paper["time_allowed_minutes"],
                student_paper=paper,
                answer_key=ak,
                class_id=c9["id"],
                subject_id=subj["id"],
                blueprint={
                    "total_marks": 20,
                    "total_printed_marks": 28,
                    "duration_minutes": 60,
                    "selected_chapters": ["Matrices", "Determinants"],
                    "sections": [
                        {
                            "section_id": "SEC-A",
                            "section_title": "Objective MCQs",
                            "instructions": "Attempt all MCQs.",
                            "section_total_marks": 4,
                            "section_printed_marks": 4,
                        },
                        {
                            "section_id": "SEC-B",
                            "section_title": "Short Questions (Attempt any 4 out of 6)",
                            "instructions": "Attempt any four (4) short questions.",
                            "section_total_marks": 16,
                            "section_printed_marks": 24,
                        },
                    ],
                },
            )
            return int(created["id"])

    def test_validate_endpoint_saves_report_enforces_readiness_and_acknowledges_warnings(self) -> None:
        paper_id = self._create_persisted_paper(subject_code="MATH", clean_sources=False)

        # POST /api/papers/<id>/validate
        val_resp = self.client.post(f"/api/papers/{paper_id}/validate", json={})
        self.assertEqual(val_resp.status_code, 200)
        report = val_resp.get_json()["data"]
        self.assertEqual(report["paper_id"], paper_id)
        self.assertEqual(report["revision_number"], 1)
        self.assertEqual(report["summary"]["errors"], 0)
        self.assertGreater(report["summary"]["warnings"], 0)
        self.assertFalse(report["export_ready"])
        self.assertEqual(report["ai_review"]["status"], "skipped")

        # GET /api/papers/<id>/validation retrieves persisted report
        get_resp = self.client.get(f"/api/papers/{paper_id}/validation")
        self.assertEqual(get_resp.status_code, 200)
        get_data = get_resp.get_json()["data"]
        self.assertEqual(get_data["validation_report"]["validation_id"], report["validation_id"])
        self.assertFalse(get_data["is_export_ready"])
        self.assertEqual(get_data["paper_status"], "draft_review")

        # Acknowledge all warnings -> backend flips paper to ready_for_export cleanly without deleting issues
        warn_ids = [i["issue_id"] for i in report["issues"] if i["severity"] == "warning"]
        ack_resp = self.client.post(
            f"/api/papers/{paper_id}/validation/acknowledge",
            json={"issue_ids": warn_ids},
        )
        self.assertEqual(ack_resp.status_code, 200)
        ack_report = ack_resp.get_json()["data"]
        self.assertTrue(ack_report["export_ready"])
        self.assertEqual(ack_report["summary"]["unacknowledged_warnings"], 0)
        self.assertEqual(ack_report["summary"]["warnings"], len(warn_ids))

        paper_now = self.client.get(f"/api/papers/{paper_id}").get_json()["data"]
        self.assertEqual(paper_now["status"], "ready_for_export")
        self.assertTrue(paper_now["is_export_ready"])

    def test_client_cannot_force_export_ready_and_older_revision_validation_isolated(self) -> None:
        paper_id = self._create_persisted_paper(subject_code="MATH", clean_sources=True)
        rev1_before = self.client.get(f"/api/papers/{paper_id}/revisions/1").get_json()["data"]

        # Create Revision 2 with broken marks AND spoofed is_export_ready=True + status='ready_for_export'
        bad_paper = copy.deepcopy(rev1_before["paper"])
        bad_paper["total_marks"] = 999
        rev2_resp = self.client.post(
            f"/api/papers/{paper_id}/revisions",
            json={
                "paper": bad_paper,
                "answer_key": rev1_before["answer_key"],
                "change_source": "manual_edit",
                "change_note": "Client tries to force export ready with broken marks",
                "status": "ready_for_export",
                "is_export_ready": True,
            },
        )
        self.assertEqual(rev2_resp.status_code, 201)
        rev2 = rev2_resp.get_json()["data"]
        self.assertEqual(rev2["current_revision_number"], 2)
        self.assertFalse(rev2["is_export_ready"])
        self.assertEqual(rev2["status"], "needs_fixes")
        self.assertGreater(rev2["validation_report"]["summary"]["errors"], 0)

        # Validating older revision 1 must NOT overwrite Revision 2's report or generated_papers status!
        old_val_resp = self.client.post(
            f"/api/papers/{paper_id}/validate",
            json={"revision_number": 1},
        )
        self.assertEqual(old_val_resp.status_code, 200)
        self.assertEqual(old_val_resp.get_json()["data"]["revision_number"], 1)
        self.assertTrue(old_val_resp.get_json()["data"]["export_ready"])

        current_paper = self.client.get(f"/api/papers/{paper_id}").get_json()["data"]
        self.assertEqual(current_paper["current_revision_number"], 2)
        self.assertEqual(current_paper["status"], "needs_fixes")
        self.assertFalse(current_paper["is_export_ready"])

        # Revision 1 paper & answer_key remain untouched
        rev1_after = self.client.get(f"/api/papers/{paper_id}/revisions/1").get_json()["data"]
        self.assertEqual(rev1_after["paper"], rev1_before["paper"])
        self.assertEqual(rev1_after["answer_key"], rev1_before["answer_key"])

        # Missing paper / missing revision return 404
        self.assertEqual(self.client.post("/api/papers/99999/validate", json={}).status_code, 404)
        self.assertEqual(self.client.get(f"/api/papers/{paper_id}/revisions/99/validation").status_code, 404)

    def test_optional_ai_review_graceful_unavailable_and_severity_cap(self) -> None:
        paper_id = self._create_persisted_paper(subject_code="ENG", clean_sources=True)

        with patch(
            "app.services.paper_validation_service.get_llm_provider_from_config",
            side_effect=LLMProviderUnavailableError("LLM not configured"),
        ):
            r_unavail = self.client.post(
                f"/api/papers/{paper_id}/validate",
                json={"include_ai_review": True},
            )
        self.assertEqual(r_unavail.status_code, 200)
        d_unavail = r_unavail.get_json()["data"]
        self.assertEqual(d_unavail["ai_review"]["status"], "unavailable")
        self.assertEqual(d_unavail["summary"]["errors"], 0)

        # Even if AI tries to output severity="error", backend caps AI findings to warning/suggestion
        stub_ai = _StubReviewLLM(
            json.dumps(
                {
                    "findings": [
                        {
                            "severity": "error",
                            "rule_code": "CLARITY_CHECK",
                            "message": "Q5 wording could be clearer.",
                            "affected_question_ids": ["Q5"],
                            "recommended_action": "Rephrase slightly.",
                        }
                    ]
                }
            )
        )
        with patch(
            "app.services.paper_validation_service.get_llm_provider_from_config",
            return_value=stub_ai,
        ):
            r_ai = self.client.post(
                f"/api/papers/{paper_id}/validate",
                json={"include_ai_review": True},
            )
        self.assertEqual(r_ai.status_code, 200)
        d_ai = r_ai.get_json()["data"]
        self.assertEqual(d_ai["ai_review"]["status"], "completed")
        self.assertEqual(d_ai["summary"]["errors"], 0)
        ai_issues = [i for i in d_ai["issues"] if i["rule_code"] == "AI_CLARITY_CHECK"]
        self.assertEqual(len(ai_issues), 1)
        self.assertEqual(ai_issues[0]["severity"], "warning")

    def test_all_nine_registered_subjects_validate_end_to_end_via_api(self) -> None:
        for code in ("MATH", "ENG", "URD", "ISL", "WQA", "SCI", "SST", "CS", "OTHER"):
            paper_id = self._create_persisted_paper(subject_code=code, clean_sources=True)
            resp = self.client.post(f"/api/papers/{paper_id}/validate", json={})
            self.assertEqual(resp.status_code, 200, f"Validation failed for subject {code}")
            data = resp.get_json()["data"]
            self.assertEqual(data["revision_number"], 1)
            self.assertEqual(data["summary"]["errors"], 0, f"Unexpected errors for {code}: {data['issues']}")

