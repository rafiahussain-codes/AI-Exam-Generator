"""Phase 6.5 TDD unit and integration tests for Examination Blueprint & Business Rules."""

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
from app.services.blueprint_service import (
    ExaminationBlueprint,
    build_examination_blueprint,
    validate_exam_against_blueprint,
    validate_examination_blueprint,
)
from app.services.configuration_service import create_paper_configuration
from app.services.embedding_service import clear_model_cache
from app.services.exam_generation_service import (
    BlueprintExamGenerationResult,
    generate_blueprint_validated_exam,
)
from app.services.exceptions import ValidationError
from app.services.llm_service import (
    BaseLLMProvider,
    LLMGenerationRequest,
    LLMGenerationResponse,
    LLMUsage,
    register_llm_provider,
)
from app.services.vector_store_service import clear_client_cache, get_chroma_client, get_or_create_collection
from tests.test_phase6_3_syllabus_retrieval import _DeterministicAxisEncoder


def _illustrative_school_blueprint_dict(**overrides) -> dict:
    """50-mark blueprint: Section A (10 MCQs x 1 = 10), Section B (Attempt 8 of 12 short x 3 = 24), Section C (mixed compulsory: 2 long x 5 + 1 numerical x 6 = 16)."""
    base = {
        "class_id": 9,
        "class_name": "Class 9",
        "subject_id": 1,
        "subject_name": "Mathematics",
        "curriculum_id": 1,
        "curriculum": "Punjab Curriculum and Textbook Board (PCTB)",
        "examination_pattern": "School Examination",
        "examination_title": "Class 9 Mathematics School Examination",
        "total_marks": 50,
        "duration_minutes": 120,
        "difficulty_level": "Mixed",
        "difficulty_distribution": {"Easy": 40, "Medium": 40, "Hard": 20},  # % of 25 printed questions -> 10, 10, 5
        "chapters_or_topics": ["Unit 1: Real Numbers"],
        "sections": [
            {
                "section_id": "SEC-A",
                "section_title": "Section A — Objective (MCQs)",
                "instructions": "Attempt all 10 MCQs.",
                "is_compulsory": True,
                "questions_to_attempt": 10,
                "question_type_specs": [
                    {"question_type": "mcq", "question_count": 10, "marks_per_question": 1}
                ],
            },
            {
                "section_id": "SEC-B",
                "section_title": "Section B — Short Questions (Optional Choice)",
                "instructions": "Attempt any 8 out of 12 short questions.",
                "is_compulsory": False,
                "questions_to_attempt": 8,
                "question_type_specs": [
                    {"question_type": "short", "question_count": 12, "marks_per_question": 3}
                ],
            },
            {
                "section_id": "SEC-C",
                "section_title": "Section C — Mixed Long & Numerical",
                "instructions": "Attempt all questions in Section C.",
                "is_compulsory": True,
                "questions_to_attempt": 3,
                "question_type_specs": [
                    {"question_type": "long", "question_count": 2, "marks_per_question": 5},
                    {"question_type": "numerical", "question_count": 1, "marks_per_question": 6},
                ],
            },
        ],
    }
    base.update(overrides)
    return base


def _build_matching_exam_json(bp: ExaminationBlueprint) -> dict:
    """Construct a valid Phase 6.4 JSON payload that satisfies the given ExaminationBlueprint."""
    diff_pool: list[str] = []
    for d_name in ("Easy", "Medium", "Hard"):
        diff_pool.extend([d_name] * bp.difficulty_targets[d_name])

    sections_out = []
    questions_out = []
    q_num = 1
    diff_idx = 0

    for sec in bp.sections:
        sec_q_type = sec.question_types[0] if len(sec.question_types) == 1 else "mixed"
        sections_out.append(
            {
                "section_id": sec.section_id,
                "section_title": sec.section_title,
                "instructions": sec.instructions,
                "question_type": sec_q_type,
                "section_marks": sec.section_total_marks,
            }
        )
        for spec in sec.question_type_specs:
            for j in range(spec.question_count):
                diff = diff_pool[diff_idx] if diff_idx < len(diff_pool) else "Medium"
                diff_idx += 1
                qtype = spec.question_type
                q_item = {
                    "question_id": f"Q{q_num}",
                    "question_number": q_num,
                    "section_id": sec.section_id,
                    "question_type": qtype,
                    "question_text": f"Unique {qtype} question #{q_num} on rational and real numbers in Unit 1.",
                    "marks": spec.marks_per_question,
                    "difficulty_level": diff,
                    "options": ["Option A", "Option B", "Option C", "Option D"] if qtype == "mcq" else None,
                    "correct_answer": "Option A" if qtype == "mcq" else ("zero" if qtype == "fill_in_blank" else "Solution steps"),
                    "subquestions": None,
                    "source_document_id": 1,
                    "source_chunk_id": "doc_1_chunk_0",
                    "source_reference": "math9_syllabus.txt",
                    "chapter": "Unit 1",
                    "topic": "Real Numbers",
                }
                questions_out.append(q_item)
                q_num += 1

    return {
        "class_name": bp.class_name,
        "subject_name": bp.subject_name,
        "curriculum": bp.curriculum,
        "examination_pattern": bp.examination_pattern,
        "examination_title": bp.examination_title,
        "total_marks": bp.total_marks,
        "time_allowed_minutes": bp.duration_minutes,
        "selected_chapters": list(bp.chapters_or_topics),
        "sections": sections_out,
        "questions": questions_out,
        "warnings": [],
    }


class BlueprintUnitTestCase(unittest.TestCase):
    """Unit tests covering blueprint rules, optional choices, mixed types, difficulty math, and rejections."""

    def test_valid_mixed_and_optional_blueprint_calculates_attempted_vs_printed_marks(self) -> None:
        bp = build_examination_blueprint(_illustrative_school_blueprint_dict())
        validate_examination_blueprint(bp)

        self.assertEqual(bp.total_marks, 50)  # attempted: 10 + 24 + 16
        self.assertEqual(bp.total_printed_marks, 10 + 36 + 16)  # 62 printed marks
        self.assertEqual(bp.total_printed_questions, 25)  # 10 + 12 + 3
        self.assertEqual(bp.total_questions_to_attempt, 21)  # 10 + 8 + 3
        self.assertEqual(bp.difficulty_targets, {"Easy": 10, "Medium": 10, "Hard": 5})

    def test_percentage_rounding_uses_deterministic_largest_remainder_on_optional_pool(self) -> None:
        # 25 printed questions with 33% / 34% / 33%: exact = 8.25, 8.50, 8.25 -> 8, 9, 8 (sum=25)
        bp = build_examination_blueprint(
            _illustrative_school_blueprint_dict(
                difficulty_distribution={"Easy": 33, "Medium": 34, "Hard": 33}
            )
        )
        self.assertEqual(sum(bp.difficulty_targets.values()), 25)
        self.assertEqual(bp.difficulty_targets, {"Easy": 8, "Medium": 9, "Hard": 8})

    def test_invalid_totals_counts_marks_optional_and_mixed_unequal_optional_rejected(self) -> None:
        # Total marks mismatch (says 40 instead of 50)
        with self.assertRaises(ValidationError):
            build_examination_blueprint(_illustrative_school_blueprint_dict(total_marks=40))

        # Section total_marks mismatch explicit override
        bad_sec = _illustrative_school_blueprint_dict()
        bad_sec["sections"][0]["section_total_marks"] = 99
        with self.assertRaises(ValidationError):
            build_examination_blueprint(bad_sec)

        # Invalid questions_to_attempt > total_questions
        bad_attempt = _illustrative_school_blueprint_dict()
        bad_attempt["sections"][1]["questions_to_attempt"] = 15
        with self.assertRaises(ValidationError):
            build_examination_blueprint(bad_attempt)

        # Compulsory section with questions_to_attempt < total_questions -> contradictory
        bad_comp = _illustrative_school_blueprint_dict()
        bad_comp["sections"][0]["is_compulsory"] = True
        bad_comp["sections"][0]["questions_to_attempt"] = 5
        with self.assertRaises(ValidationError):
            build_examination_blueprint(bad_comp)

        # Optional section with DIFFERENT marks per question type -> ambiguous marks total -> rejected
        bad_opt_mixed = _illustrative_school_blueprint_dict()
        bad_opt_mixed["sections"][2]["is_compulsory"] = False
        bad_opt_mixed["sections"][2]["questions_to_attempt"] = 2
        with self.assertRaises(ValidationError):
            build_examination_blueprint(bad_opt_mixed)

        # Unsupported question type & 0 marks
        bad_qtype = _illustrative_school_blueprint_dict()
        bad_qtype["sections"][0]["question_type_specs"][0]["question_type"] = "essay_invalid"
        with self.assertRaises(ValidationError):
            build_examination_blueprint(bad_qtype)

        bad_qmarks = _illustrative_school_blueprint_dict()
        bad_qmarks["sections"][0]["question_type_specs"][0]["marks_per_question"] = 0
        with self.assertRaises(ValidationError):
            build_examination_blueprint(bad_qmarks)

    def test_invalid_or_contradictory_difficulty_distribution_rejected(self) -> None:
        # Count sum != 25 printed questions
        with self.assertRaises(ValidationError):
            build_examination_blueprint(
                _illustrative_school_blueprint_dict(
                    difficulty_distribution={"Easy": 5, "Medium": 5, "Hard": 5}
                )
            )
        # Difficulty level 'Easy' contradicts Hard: 5
        with self.assertRaises(ValidationError):
            build_examination_blueprint(
                _illustrative_school_blueprint_dict(
                    difficulty_level="Easy",
                    difficulty_distribution={"Easy": 20, "Medium": 0, "Hard": 5},
                )
            )


class BlueprintIntegrationTestCase(unittest.TestCase):
    """Integration tests with saved SQLite paper_configurations, Phase 6.3 retrieval, Phase 6.4 validation & bounded repair."""

    def setUp(self) -> None:
        clear_model_cache()
        clear_client_cache()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.db_path = self.root / "database" / "test_examcraft.db"
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": self.db_path,
                "STORAGE_DIR": self.root / "storage",
                "VECTOR_STORE_DIR": self.root / "vector_store",
                "CHROMA_COLLECTION_NAME": "test_p65_chunks",
                "CHUNK_SIZE": 400,
                "CHUNK_OVERLAP": 30,
                "LLM_PROVIDER": "mock_p65",
                "LLM_API_KEY": "AIzaMockP65Secret",
                "LLM_MODEL": "mock-gemini",
                "LLM_MAX_INPUT_CHARS": 24000,
            }
        )
        self.client = self.app.test_client()
        self.refs = self._seed_sqlite_and_vectors()

    def tearDown(self) -> None:
        clear_model_cache()
        clear_client_cache()
        self.temp_dir.cleanup()

    def _seed_sqlite_and_vectors(self) -> dict[str, int]:
        classes = self.client.get("/api/classes").get_json()["data"]
        class_9 = next(c for c in classes if c["grade_level"] == 9)
        class_8 = next(c for c in classes if c["grade_level"] == 8)
        pctb_id = self.client.get("/api/curricula").get_json()["data"][0]["id"]
        pattern_id = self.client.get("/api/examination-patterns").get_json()["data"][0]["id"]

        conn = sqlite3.connect(self.db_path)
        math_id = conn.execute("SELECT id FROM subjects WHERE code = 'MATH';").fetchone()[0]
        conn.execute("INSERT OR IGNORE INTO class_subjects (class_id, subject_id) VALUES (?, ?);", (class_8["id"], math_id))
        conn.commit()
        conn.close()

        def upload_index(cls_id: int, fname: str, text: str, doc_type: str, chapter: str | None = None) -> int:
            r = self.client.post(
                "/api/documents",
                data={
                    "class_id": str(cls_id),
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
            if chapter:
                col = get_or_create_collection(get_chroma_client(self.root / "vector_store"), "test_p65_chunks")
                rec = col.get(where={"document_id": did}, include=["metadatas", "documents", "embeddings"])
                updated = [{**m, "chapter": chapter} for m in rec["metadatas"]]
                col.upsert(ids=rec["ids"], embeddings=rec["embeddings"], documents=rec["documents"], metadatas=updated)
            return did

        syl_id = upload_index(class_9["id"], "math9_syl.txt", "Syllabus Unit 1: Rational numbers and real numbers.", "Syllabus", chapter="Unit 1")
        tb_id = upload_index(class_9["id"], "math9_tb.txt", "Textbook Unit 1: Rational numbers definition p/q.", "Textbook", chapter="Unit 1")
        # Class 8 owns "Unit 88: Grade 8 Exclusive" so cross-class chapter verification catches mismatch cleanly
        upload_index(class_8["id"], "math8_tb.txt", "Class 8 only chapter.", "Textbook", chapter="Unit 88")

        with self.app.app_context():
            from app.database import get_db

            db = get_db()
            # Impossible default marks config: 5x1 + 6x2 = 17 != 50
            bad_cfg = create_paper_configuration(
                db,
                {
                    "title": "Impossible Config 50 vs 17",
                    "academic_session": "2026-2027",
                    "class_id": class_9["id"],
                    "subject_id": math_id,
                    "curriculum_id": pctb_id,
                    "pattern_id": pattern_id,
                    "total_marks": 50,
                    "time_allowed_minutes": 90,
                    "difficulty_level": "Mixed",
                    "mcq_count": 5,
                    "short_question_count": 6,
                    "long_question_count": 0,
                },
            )
            # Valid exact default marks config: 10x1 + 10x2 + 4x5 = 50
            good_cfg = create_paper_configuration(
                db,
                {
                    "title": "Valid Class 9 Math 50 Marks",
                    "academic_session": "2026-2027",
                    "class_id": class_9["id"],
                    "subject_id": math_id,
                    "curriculum_id": pctb_id,
                    "pattern_id": pattern_id,
                    "total_marks": 50,
                    "time_allowed_minutes": 120,
                    "difficulty_level": "Mixed",
                    "mcq_count": 10,
                    "short_question_count": 10,
                    "long_question_count": 4,
                },
            )

        return {
            "class_9_id": class_9["id"],
            "math_id": math_id,
            "pctb_id": pctb_id,
            "syl_id": syl_id,
            "tb_id": tb_id,
            "bad_cfg_id": bad_cfg["id"],
            "good_cfg_id": good_cfg["id"],
        }

    def test_saved_config_impossible_marks_blocked_before_llm_or_retrieval(self) -> None:
        called = {"llm": 0}

        class _ShouldNotRunProvider(BaseLLMProvider):
            provider_name = "mock_never"

            def generate(self, req: LLMGenerationRequest) -> LLMGenerationResponse:
                called["llm"] += 1
                raise AssertionError("LLM must not be called for invalid blueprint.")

        register_llm_provider("mock_never", _ShouldNotRunProvider)
        cfg = dict(self.app.config)
        cfg["LLM_PROVIDER"] = "mock_never"

        with self.app.app_context():
            from app.database import get_db

            with self.assertRaises(ValidationError) as ctx:
                generate_blueprint_validated_exam(
                    get_db(),
                    config_id=self.refs["bad_cfg_id"],
                    app_config=cfg,
                )
        self.assertIn("50", ctx.exception.message)
        self.assertIn("17", ctx.exception.message)
        self.assertEqual(called["llm"], 0)

        # Same saved config with explicit custom section_marks (5x4 + 6x5 = 50) succeeds and marks source_mode cleanly
        with self.app.app_context():
            from app.database import get_db

            custom_bp = build_examination_blueprint(
                conn=get_db(),
                config_id=self.refs["bad_cfg_id"],
                overrides={"section_marks": {"mcq_marks": 4, "short_marks": 5}},
                app_config=self.app.config,
            )
            self.assertEqual(custom_bp.source_mode, "saved_configuration_with_overrides")
            self.assertEqual(custom_bp.total_marks, 50)
            self.assertEqual(custom_bp.sections[0].question_type_specs[0].marks_per_question, 4)
            self.assertEqual(custom_bp.sections[1].question_type_specs[0].marks_per_question, 5)

    def test_chapter_cross_class_mismatch_flagged_or_rejected(self) -> None:
        with self.app.app_context():
            from app.database import get_db

            with self.assertRaises(ValidationError):
                build_examination_blueprint(
                    _illustrative_school_blueprint_dict(
                        class_id=self.refs["class_9_id"],
                        subject_id=self.refs["math_id"],
                        curriculum_id=self.refs["pctb_id"],
                        chapters_or_topics=["Unit 88"],
                    ),
                    conn=get_db(),
                    app_config=self.app.config,
                )

    def test_blueprint_e2e_optional_mixed_and_bounded_repair_success_vs_failure(self) -> None:
        bp_dict = _illustrative_school_blueprint_dict(
            class_id=self.refs["class_9_id"],
            subject_id=self.refs["math_id"],
            curriculum_id=self.refs["pctb_id"],
        )
        bp = build_examination_blueprint(bp_dict)
        valid_payload = _build_matching_exam_json(bp)
        calls = {"n": 0}
        seen_prompts: list[str] = []

        class _BlueprintRepairProvider(BaseLLMProvider):
            provider_name = "mock_p65_repair"

            def generate(self, req: LLMGenerationRequest) -> LLMGenerationResponse:
                calls["n"] += 1
                seen_prompts.append(req.prompt)
                if calls["n"] == 1:
                    # Violate blueprint: drop 1 short question in SEC-B (11 instead of 12) + wrong marks on Q1
                    bad = copy.deepcopy(valid_payload)
                    bad["questions"] = [q for q in bad["questions"] if q["question_number"] != 12]
                    bad["questions"][0]["marks"] = 2
                    return LLMGenerationResponse(
                        text=json.dumps(bad),
                        parsed_json=bad,
                        provider=self.provider_name,
                        model=self.model,
                        attempts=1,
                        usage=LLMUsage(prompt_tokens=20, completion_tokens=20, total_tokens=40),
                    )
                return LLMGenerationResponse(
                    text=json.dumps(valid_payload),
                    parsed_json=valid_payload,
                    provider=self.provider_name,
                    model=self.model,
                    attempts=1,
                    usage=LLMUsage(prompt_tokens=25, completion_tokens=25, total_tokens=50),
                )

        register_llm_provider("mock_p65_repair", _BlueprintRepairProvider)
        cfg = dict(self.app.config)
        cfg["LLM_PROVIDER"] = "mock_p65_repair"

        with self.app.app_context(), patch(
            "app.services.embedding_service._default_model_loader",
            return_value=_DeterministicAxisEncoder(dimension=384),
        ):
            from app.database import get_db

            res = generate_blueprint_validated_exam(
                get_db(),
                blueprint_input=bp_dict,
                use_syllabus_retrieval=True,
                app_config=cfg,
                max_validation_retries=1,
            )

        self.assertIsInstance(res, BlueprintExamGenerationResult)
        self.assertTrue(res.is_valid)
        self.assertEqual(res.validation_status, "valid")
        self.assertEqual(res.retry_count, 1)
        self.assertEqual(calls["n"], 2)
        self.assertIn("sec-b", seen_prompts[1].lower())
        self.assertEqual(res.usage.total_tokens, 90)
        self.assertEqual(res.blueprint.source_mode, "custom_blueprint")

        # Also verify saved SQLite config_id works + fails safely if LLM stays non-compliant
        class _AlwaysBlueprintMismatchProvider(BaseLLMProvider):
            provider_name = "mock_p65_fail"

            def generate(self, req: LLMGenerationRequest) -> LLMGenerationResponse:
                # Wrong total_marks & wrong question count for saved 50-mark config
                bad = copy.deepcopy(valid_payload)
                return LLMGenerationResponse(
                    text=json.dumps(bad),
                    parsed_json=bad,
                    provider=self.provider_name,
                    model=self.model,
                    attempts=1,
                )

        register_llm_provider("mock_p65_fail", _AlwaysBlueprintMismatchProvider)
        cfg2 = dict(self.app.config)
        cfg2["LLM_PROVIDER"] = "mock_p65_fail"

        with self.app.app_context(), patch(
            "app.services.embedding_service._default_model_loader",
            return_value=_DeterministicAxisEncoder(dimension=384),
        ):
            from app.database import get_db

            fail_res = generate_blueprint_validated_exam(
                get_db(),
                config_id=self.refs["good_cfg_id"],
                use_syllabus_retrieval=True,
                app_config=cfg2,
                max_validation_retries=1,
            )

        self.assertFalse(fail_res.is_valid)
        self.assertEqual(fail_res.validation_status, "failed")
        self.assertIsNone(fail_res.validated_data)
        self.assertEqual(fail_res.blueprint.source_mode, "saved_configuration")
        self.assertTrue(any(e["stage"] == "blueprint_validation" for e in fail_res.errors))


if __name__ == "__main__":
    unittest.main()
