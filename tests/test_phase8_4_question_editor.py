"""Phase 8.4 TDD tests for question editing, add/delete, targeted AI regeneration, and Paper Editor."""

from __future__ import annotations

import copy
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from werkzeug.serving import make_server

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app
from app.database import db_session, get_db_connection, initialize_database
from app.models.schemas import _ensure_migrations_table, _migration_001_phase3_initial_schema, _migration_002_phase4_document_management, _migration_003_phase5_text_chunking, _migration_004_phase7_templates_and_branding, _migration_005_document_reusability_and_chapters, _migration_006_token_usage_management, _migration_007_phase8_subject_configuration, _migration_008_phase8_paper_persistence_and_revisions, get_schema_version, seed_reference_data
from app.services.exceptions import ApiError, LLMProviderUnavailableError, NotFoundError, ValidationError
from app.services.llm_service import BaseLLMProvider, LLMGenerationRequest, LLMGenerationResponse, LLMUsage
from app.services.paper_history_service import create_generated_paper_record, get_paper, get_paper_revision, list_paper_revisions
from app.services.paper_validation_service import acknowledge_paper_warnings, validate_paper_revision
from app.services.question_editor_service import (
    accept_question_proposal,
    add_paper_question,
    delete_paper_question,
    edit_paper_question,
    propose_question_regeneration,
    reject_question_proposal,
)


def _sample_editor_paper_and_key() -> tuple[dict, list[dict]]:
    paper = {
        "class_name": "Class 9",
        "subject_name": "Science",
        "curriculum": "PCTB",
        "examination_pattern": "School",
        "examination_title": "Class 9 General Science Mid-Term",
        "total_marks": 10,
        "time_allowed_minutes": 45,
        "selected_chapters": ["Cell Biology", "Photosynthesis"],
        "sections": [
            {
                "section_id": "SEC-A",
                "section_title": "Objective MCQs",
                "instructions": "Attempt all MCQs.",
                "question_type": "mcq",
                "section_marks": 2,
            },
            {
                "section_id": "SEC-B",
                "section_title": "Short Questions",
                "instructions": "Attempt all short questions.",
                "question_type": "short",
                "section_marks": 8,
            },
        ],
        "questions": [
            {
                "question_id": "Q1",
                "question_number": 1,
                "section_id": "SEC-A",
                "question_type": "mcq",
                "question_text": "Which organelle performs cellular respiration?",
                "marks": 1,
                "difficulty_level": "Easy",
                "options": ["Mitochondria", "Ribosome", "Golgi body", "Lysosome"],
                "source_document_id": 1,
                "source_chunk_id": "c1",
                "source_reference": "Chapter Cell Biology",
                "chapter": "Cell Biology",
                "topic": "Organelles",
            },
            {
                "question_id": "Q2",
                "question_number": 2,
                "section_id": "SEC-A",
                "question_type": "mcq",
                "question_text": "Which gas is absorbed by plants during photosynthesis?",
                "marks": 1,
                "difficulty_level": "Easy",
                "options": ["Carbon dioxide", "Nitrogen", "Argon", "Neon"],
                "source_document_id": 1,
                "source_chunk_id": "c2",
                "source_reference": "Chapter Photosynthesis",
                "chapter": "Photosynthesis",
                "topic": "Photosynthesis Inputs",
            },
            {
                "question_id": "Q3",
                "question_number": 3,
                "section_id": "SEC-B",
                "question_type": "short",
                "question_text": "Define photosynthesis in clear scientific terms.",
                "marks": 4,
                "difficulty_level": "Easy",
                "source_document_id": 1,
                "source_chunk_id": "c3",
                "source_reference": "Chapter Photosynthesis",
                "chapter": "Photosynthesis",
                "topic": "Photosynthesis",
            },
            {
                "question_id": "Q4",
                "question_number": 4,
                "section_id": "SEC-B",
                "question_type": "short",
                "question_text": "Compare prokaryotic and eukaryotic cells with two differences.",
                "marks": 4,
                "difficulty_level": "Medium",
                "source_document_id": None,
                "source_chunk_id": None,
                "source_reference": None,
                "chapter": "Cell Biology",
                "topic": "Cell Types",
            },
        ],
        "warnings": [],
    }
    answer_key = [
        {
            "question_id": "Q1",
            "question_number": 1,
            "section_id": "SEC-A",
            "question_type": "mcq",
            "marks": 1,
            "correct_answer": "Mitochondria",
            "subquestion_answers": [],
        },
        {
            "question_id": "Q2",
            "question_number": 2,
            "section_id": "SEC-A",
            "question_type": "mcq",
            "marks": 1,
            "correct_answer": "Carbon dioxide",
            "subquestion_answers": [],
        },
        {
            "question_id": "Q3",
            "question_number": 3,
            "section_id": "SEC-B",
            "question_type": "short",
            "marks": 4,
            "correct_answer": "Photosynthesis converts light energy, water, and CO2 into glucose and oxygen.",
            "subquestion_answers": [],
        },
        {
            "question_id": "Q4",
            "question_number": 4,
            "section_id": "SEC-B",
            "question_type": "short",
            "marks": 4,
            "correct_answer": "Eukaryotes have a membrane-bound nucleus; prokaryotes lack a true nucleus.",
            "subquestion_answers": [],
        },
    ]
    return paper, answer_key


class _StubQuestionRegenProvider(BaseLLMProvider):
    provider_name = "stub-regen-llm"

    def __init__(self, responses: list[str] | None = None, *, error: Exception | None = None) -> None:
        super().__init__(api_key="test-secret-key", model="stub-regen-v1")
        self._responses = list(responses or [])
        self._error = error
        self.calls: list[LLMGenerationRequest] = []

    def generate(self, req: LLMGenerationRequest) -> LLMGenerationResponse:
        self.calls.append(req)
        if self._error is not None:
            raise self._error
        text = self._responses.pop(0) if self._responses else "{}"
        parsed = json.loads(text) if text.strip().startswith("{") else None
        return LLMGenerationResponse(
            text=text,
            provider=self.provider_name,
            model=self.model,
            attempts=1,
            parsed_json=parsed,
            finish_reason="STOP",
            usage=LLMUsage(prompt_tokens=90, completion_tokens=65, total_tokens=155),
        )


class Phase84Migration009UnitTestCase(unittest.TestCase):
    """Verify Migration 009 preserves pre-existing v8 revisions cleanly with 0 FK errors."""

    def test_migration_009_upgrades_v8_db_preserving_rows_ids_and_fk_integrity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "v8_to_v9.db"
            conn = get_db_connection(db_path)
            _ensure_migrations_table(conn)
            for ver, name, fn in (
                (1, "phase3_initial_schema", _migration_001_phase3_initial_schema),
                (2, "phase4_document_management", _migration_002_phase4_document_management),
                (3, "phase5_text_chunking", _migration_003_phase5_text_chunking),
                (4, "phase7_templates_and_branding", _migration_004_phase7_templates_and_branding),
                (5, "document_reusability_and_chapters", _migration_005_document_reusability_and_chapters),
                (6, "token_usage_management", _migration_006_token_usage_management),
                (7, "phase8_subject_configuration", _migration_007_phase8_subject_configuration),
                (8, "phase8_paper_persistence_and_revisions", _migration_008_phase8_paper_persistence_and_revisions),
            ):
                fn(conn)
                conn.execute("INSERT INTO schema_migrations (version, name) VALUES (?, ?);", (ver, name))
            seed_reference_data(conn)
            paper, ak = _sample_editor_paper_and_key()
            created = create_generated_paper_record(
                conn,
                title=paper["examination_title"],
                total_marks=paper["total_marks"],
                time_allowed=paper["time_allowed_minutes"],
                student_paper=paper,
                answer_key=ak,
            )
            conn.commit()
            conn.close()

            # Now run initialize_database twice -> upgrades v8 -> v9 idempotently
            initialize_database(db_path)
            initialize_database(db_path)

            with db_session(db_path) as v9_conn:
                self.assertGreaterEqual(get_schema_version(v9_conn), 9)
                self.assertEqual(v9_conn.execute("PRAGMA foreign_key_check;").fetchall(), [])
                rev_row = v9_conn.execute(
                    "SELECT * FROM paper_revisions WHERE paper_id = ?;", (created["id"],)
                ).fetchone()
                self.assertIsNotNone(rev_row)
                self.assertEqual(rev_row["change_source"], "ai_generation")
                self.assertEqual(json.loads(rev_row["paper_json"])["questions"][0]["question_id"], "Q1")


class Phase84QuestionEditorServiceUnitTestCase(unittest.TestCase):
    """TDD unit tests for manual edits, add/delete, stale revision lock, and AI regeneration."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(self.temp_dir.name)
        self.db_path = base / "database" / "test_phase8_4.db"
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
        self.paper_id = self._seed_paper()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _seed_paper(self, subject_code: str = "SCI") -> int:
        subs = self.client.get("/api/subjects").get_json()["data"]
        subj = next(s for s in subs if s["code"] == subject_code)
        classes = self.client.get("/api/classes").get_json()["data"]
        c9 = next(c for c in classes if c["grade_level"] == 9)
        paper, ak = _sample_editor_paper_and_key()
        paper["subject_name"] = subj["name"]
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
            )
            return int(created["id"])

    def test_manual_question_edit_updates_only_target_creates_revision_and_keeps_ak_separate(self) -> None:
        with db_session(self.db_path) as conn:
            orig = get_paper(conn, self.paper_id)
            q1_orig = orig["paper"]["questions"][0]
            q4_orig = orig["paper"]["questions"][3]

            # Edit Q3 text, difficulty, and answer key
            updated = edit_paper_question(
                conn,
                self.paper_id,
                "Q3",
                {
                    "expected_revision_number": 1,
                    "question_text": "Explain the light-dependent and Calvin cycle stages of photosynthesis.",
                    "difficulty_level": "Hard",
                    "correct_answer": "Light reactions produce ATP/NADPH; Calvin cycle fixes CO2 into glucose.",
                    "change_note": "Increased depth for Q3",
                },
            )
            self.assertEqual(updated["current_revision_number"], 2)
            # Only Q3 changed; Q1 and Q4 remain verbatim
            q_by_id = {q["question_id"]: q for q in updated["paper"]["questions"]}
            self.assertEqual(q_by_id["Q1"], q1_orig)
            self.assertEqual(q_by_id["Q4"], q4_orig)
            self.assertIn("Calvin cycle", q_by_id["Q3"]["question_text"])
            self.assertEqual(q_by_id["Q3"]["difficulty_level"], "Hard")
            self.assertTrue(all("correct_answer" not in q for q in updated["paper"]["questions"]))

            ak_by_id = {a["question_id"]: a for a in updated["answer_key"]}
            self.assertIn("ATP/NADPH", ak_by_id["Q3"]["correct_answer"])

            # Invalid marks or unsupported type rejected without touching revision 2
            with self.assertRaises(ValidationError):
                edit_paper_question(conn, self.paper_id, "Q3", {"marks": 0})
            with self.assertRaises(ValidationError):
                edit_paper_question(conn, self.paper_id, "Q3", {"question_type": "invalid_type"})

            # Stale expected_revision_number rejected with 409 ApiError
            with self.assertRaises(ApiError) as ctx:
                edit_paper_question(
                    conn,
                    self.paper_id,
                    "Q3",
                    {"expected_revision_number": 1, "question_text": "Stale edit"},
                )
            self.assertEqual(ctx.exception.status_code, 409)

            # Revision 1 stays untouched
            rev1 = get_paper_revision(conn, self.paper_id, 1)
            self.assertEqual(
                rev1["paper"]["questions"][2]["question_text"],
                "Define photosynthesis in clear scientific terms.",
            )

    def test_add_and_delete_question_update_numbering_totals_and_revisions(self) -> None:
        with db_session(self.db_path) as conn:
            # Add question to SEC-B (4 -> 5 questions, SEC-B 8 -> 11 marks, total 10 -> 13)
            after_add = add_paper_question(
                conn,
                self.paper_id,
                {
                    "expected_revision_number": 1,
                    "section_id": "SEC-B",
                    "question_type": "short",
                    "question_text": "State two functions of chlorophyll in plant leaves.",
                    "marks": 3,
                    "difficulty_level": "Medium",
                    "correct_answer": "Absorbs light energy and initiates electron transport.",
                    "chapter": "Photosynthesis",
                    "topic": "Chlorophyll",
                },
            )
            self.assertEqual(after_add["current_revision_number"], 2)
            self.assertEqual(len(after_add["paper"]["questions"]), 5)
            self.assertEqual(
                [q["question_number"] for q in after_add["paper"]["questions"]],
                [1, 2, 3, 4, 5],
            )
            self.assertEqual(after_add["paper"]["total_marks"], 13)
            sec_b = next(s for s in after_add["paper"]["sections"] if s["section_id"] == "SEC-B")
            self.assertEqual(sec_b["section_marks"], 11)
            new_qid = after_add["paper"]["questions"][4]["question_id"]
            self.assertEqual(
                next(a for a in after_add["answer_key"] if a["question_id"] == new_qid)["correct_answer"],
                "Absorbs light energy and initiates electron transport.",
            )

            # Delete Q2 from SEC-A -> remaining questions renumbered 1..4 cleanly, SEC-A=1, total=12
            after_del = delete_paper_question(
                conn,
                self.paper_id,
                "Q2",
                expected_revision_number=2,
            )
            self.assertEqual(after_del["current_revision_number"], 3)
            self.assertEqual(len(after_del["paper"]["questions"]), 4)
            self.assertEqual(
                [q["question_number"] for q in after_del["paper"]["questions"]],
                [1, 2, 3, 4],
            )
            self.assertNotIn("Q2", {q["question_id"] for q in after_del["paper"]["questions"]})
            self.assertNotIn("Q2", {a["question_id"] for a in after_del["answer_key"]})
            self.assertEqual(after_del["paper"]["total_marks"], 12)

            revs = list_paper_revisions(conn, self.paper_id)
            self.assertEqual(
                [r["change_source"] for r in revs],
                ["question_deleted", "question_added", "ai_generation"],
            )

    def test_targeted_ai_regeneration_proposal_accept_reject_and_conflicts(self) -> None:
        # First check validation warning acknowledgement selective carry-forward
        with db_session(self.db_path) as conn:
            report1 = validate_paper_revision(conn, self.paper_id)
            q4_warns = [i["issue_id"] for i in report1["issues"] if i["severity"] == "warning" and "Q4" in i["affected_question_ids"]]
            self.assertTrue(len(q4_warns) > 0)
            acknowledge_paper_warnings(conn, self.paper_id, q4_warns)

            # Propose AI regeneration for Q3 ONLY
            regen_payload = {
                "question_text": "Explain how chloroplast structure adapts leaves for maximum photosynthesis.",
                "question_type": "short",
                "marks": 4,
                "difficulty_level": "Hard",
                "options": None,
                "correct_answer": "Thylakoid membranes maximize light capture while stroma houses Calvin cycle enzymes.",
                "chapter": "Photosynthesis",
                "topic": "Chloroplast Adaptation",
                "rationale": "Elevated from recall definition to structural-functional explanation.",
            }
            stub = _StubQuestionRegenProvider([json.dumps(regen_payload)])
            with patch(
                "app.services.question_editor_service.get_llm_provider_from_config",
                return_value=stub,
            ):
                proposal = propose_question_regeneration(
                    conn,
                    self.paper_id,
                    "Q3",
                    mode="increase_difficulty",
                    instruction="Focus on chloroplast adaptation without changing marks.",
                    app_config=self.app.config,
                )

            self.assertEqual(proposal["status"], "pending")
            self.assertEqual(proposal["base_revision_number"], 1)
            self.assertEqual(proposal["proposed_question"]["marks"], 4)
            # Before acceptance, paper MUST stay at Revision 1 unchanged!
            current_before = get_paper(conn, self.paper_id)
            self.assertEqual(current_before["current_revision_number"], 1)
            self.assertEqual(
                current_before["paper"]["questions"][2]["question_text"],
                "Define photosynthesis in clear scientific terms.",
            )

            # Rejecting a second proposal leaves paper untouched
            stub2 = _StubQuestionRegenProvider([json.dumps(regen_payload)])
            with patch(
                "app.services.question_editor_service.get_llm_provider_from_config",
                return_value=stub2,
            ):
                p2 = propose_question_regeneration(
                    conn, self.paper_id, "Q3", mode="improve_clarity", app_config=self.app.config
                )
            rejected = reject_question_proposal(conn, self.paper_id, p2["proposal_uid"])
            self.assertEqual(rejected["status"], "rejected")
            self.assertEqual(get_paper(conn, self.paper_id)["current_revision_number"], 1)

            # Accepting first proposal creates Revision 2 and leaves Q1/Q2/Q4 verbatim
            accepted = accept_question_proposal(conn, self.paper_id, proposal["proposal_uid"])
            self.assertEqual(accepted["current_revision_number"], 2)
            q_by_id = {q["question_id"]: q for q in accepted["paper"]["questions"]}
            self.assertIn("chloroplast structure", q_by_id["Q3"]["question_text"])
            self.assertEqual(q_by_id["Q1"]["question_text"], "Which organelle performs cellular respiration?")
            self.assertEqual(q_by_id["Q4"]["question_text"], "Compare prokaryotic and eukaryotic cells with two differences.")
            # Untouched Q4 warning acknowledgement kept; modified Q3 had no stale ack carried
            self.assertTrue(set(q4_warns).issubset(set(accepted["acknowledged_warning_ids"])))

            # Conflict check: changing question type to a subject-disallowed type fails BEFORE calling LLM
            disallowed_stub = _StubQuestionRegenProvider([])
            with patch(
                "app.services.question_editor_service.get_llm_provider_from_config",
                return_value=disallowed_stub,
            ):
                # Make Subject CS disallow 'numerical' check
                eng_id = self._seed_paper(subject_code="ENG")
                with self.assertRaises(ApiError) as err_ctx:
                    propose_question_regeneration(
                        conn,
                        eng_id,
                        "Q3",
                        mode="change_question_type",
                        target_question_type="numerical",
                        app_config=self.app.config,
                    )
                self.assertEqual(err_ctx.exception.status_code, 422)
                self.assertEqual(len(disallowed_stub.calls), 0)

            # Graceful LLM provider unavailable handling
            with patch(
                "app.services.question_editor_service.get_llm_provider_from_config",
                side_effect=LLMProviderUnavailableError("Provider offline"),
            ):
                with self.assertRaises(LLMProviderUnavailableError):
                    propose_question_regeneration(
                        conn, self.paper_id, "Q3", mode="improve_wording", app_config=self.app.config
                    )


class Phase84EditorApiIntegrationTestCase(unittest.TestCase):
    """Integration tests for REST question edit, add/delete, AI proposal accept/reject, and all 9 subjects."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(self.temp_dir.name)
        self.db_path = base / "database" / "test_phase8_4_api.db"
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

    def _seed_paper(self, subject_code: str = "SCI") -> int:
        subs = self.client.get("/api/subjects").get_json()["data"]
        subj = next(s for s in subs if s["code"] == subject_code)
        classes = self.client.get("/api/classes").get_json()["data"]
        c9 = next(c for c in classes if c["grade_level"] == 9)
        paper, ak = _sample_editor_paper_and_key()
        paper["subject_name"] = subj["name"]
        paper["examination_title"] = f"Class 9 {subj['name']} Mid-Term"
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
            )
            return int(created["id"])

    def test_rest_edit_add_delete_and_stale_revision_workflow(self) -> None:
        paper_id = self._seed_paper("SCI")

        # 1. PATCH /api/papers/<id>/questions/Q3 -> Revision 2
        patch_resp = self.client.patch(
            f"/api/papers/{paper_id}/questions/Q3",
            json={
                "expected_revision_number": 1,
                "question_text": "Describe photosynthesis and name its main products.",
                "difficulty_level": "Medium",
                "correct_answer": "Glucose and oxygen are produced from CO2 and water using light.",
                "change_note": "Clarified Q3 via API",
            },
        )
        self.assertEqual(patch_resp.status_code, 200)
        p2 = patch_resp.get_json()["data"]
        self.assertEqual(p2["current_revision_number"], 2)
        self.assertIn("main products", p2["paper"]["questions"][2]["question_text"])

        # Stale expected_revision_number -> 409 Conflict
        stale_resp = self.client.patch(
            f"/api/papers/{paper_id}/questions/Q3",
            json={"expected_revision_number": 1, "question_text": "Stale overwrite attempt"},
        )
        self.assertEqual(stale_resp.status_code, 409)

        # 2. POST /api/papers/<id>/questions -> Add Q5 -> Revision 3
        add_resp = self.client.post(
            f"/api/papers/{paper_id}/questions",
            json={
                "expected_revision_number": 2,
                "section_id": "SEC-B",
                "question_type": "short",
                "question_text": "Why are stomata important for leaves?",
                "marks": 2,
                "difficulty_level": "Easy",
                "correct_answer": "They regulate gas exchange and transpiration.",
            },
        )
        self.assertEqual(add_resp.status_code, 201)
        p3 = add_resp.get_json()["data"]
        self.assertEqual(p3["current_revision_number"], 3)
        self.assertEqual(p3["total_marks"], 12)
        self.assertEqual(len(p3["paper"]["questions"]), 5)

        # 3. DELETE /api/papers/<id>/questions/Q4 -> Delete Q4 -> Revision 4
        del_resp = self.client.delete(
            f"/api/papers/{paper_id}/questions/Q4",
            json={"expected_revision_number": 3, "change_note": "Removed Q4"},
        )
        self.assertEqual(del_resp.status_code, 200)
        p4 = del_resp.get_json()["data"]
        self.assertEqual(p4["current_revision_number"], 4)
        self.assertEqual(p4["total_marks"], 8)
        self.assertEqual(len(p4["paper"]["questions"]), 4)
        self.assertEqual([q["question_number"] for q in p4["paper"]["questions"]], [1, 2, 3, 4])

        # Original Revision 1 stays untouched
        rev1 = self.client.get(f"/api/papers/{paper_id}/revisions/1").get_json()["data"]
        self.assertEqual(len(rev1["paper"]["questions"]), 4)
        self.assertEqual(
            rev1["paper"]["questions"][2]["question_text"],
            "Define photosynthesis in clear scientific terms.",
        )

        # Missing question returns 404
        self.assertEqual(
            self.client.patch(
                f"/api/papers/{paper_id}/questions/NONEXISTENT",
                json={"question_text": "Nope"},
            ).status_code,
            404,
        )

    def test_rest_ai_regenerate_reject_and_accept_endpoints(self) -> None:
        paper_id = self._seed_paper("SCI")
        proposed_json = json.dumps(
            {
                "question_text": "Explain why guard cells control stomatal opening during photosynthesis.",
                "question_type": "short",
                "marks": 4,
                "difficulty_level": "Hard",
                "options": None,
                "correct_answer": "Guard cells swell or shrink to allow CO2 entry while limiting water loss.",
                "chapter": "Photosynthesis",
                "topic": "Stomata Regulation",
                "rationale": "Promotes analytical explanation.",
            }
        )
        stub = _StubQuestionRegenProvider([proposed_json, proposed_json])
        with patch(
            "app.services.question_editor_service.get_llm_provider_from_config",
            return_value=stub,
        ):
            r1 = self.client.post(
                f"/api/papers/{paper_id}/questions/Q3/regenerate",
                json={"mode": "increase_difficulty", "instruction": "Focus on stomata."},
            )
            self.assertEqual(r1.status_code, 200)
            prop1 = r1.get_json()["data"]
            self.assertEqual(prop1["status"], "pending")

            # Reject proposal -> paper still at Revision 1
            rej = self.client.post(f"/api/papers/{paper_id}/proposals/{prop1['proposal_uid']}/reject")
            self.assertEqual(rej.status_code, 200)
            self.assertEqual(rej.get_json()["data"]["status"], "rejected")
            self.assertEqual(
                self.client.get(f"/api/papers/{paper_id}").get_json()["data"]["current_revision_number"],
                1,
            )

            # Second proposal -> Accept -> Revision 2 with ai_regeneration + validation
            r2 = self.client.post(
                f"/api/papers/{paper_id}/questions/Q3/regenerate",
                json={"mode": "alternative_question"},
            )
            prop2 = r2.get_json()["data"]
            acc = self.client.post(
                f"/api/papers/{paper_id}/proposals/{prop2['proposal_uid']}/accept",
                json={"expected_revision_number": 1},
            )
            self.assertEqual(acc.status_code, 200)
            updated = acc.get_json()["data"]
            self.assertEqual(updated["current_revision_number"], 2)
            self.assertIn("guard cells", updated["paper"]["questions"][2]["question_text"])
            self.assertEqual(
                self.client.get(f"/api/papers/{paper_id}/revisions").get_json()["data"][0]["change_source"],
                "ai_regeneration",
            )

            # Cannot re-accept an already accepted proposal
            re_acc = self.client.post(
                f"/api/papers/{paper_id}/proposals/{prop2['proposal_uid']}/accept"
            )
            self.assertEqual(re_acc.status_code, 400)

    def test_all_nine_registered_subjects_support_question_edit_and_revalidation(self) -> None:
        for code in ("MATH", "ENG", "URD", "ISL", "WQA", "SCI", "SST", "CS", "OTHER"):
            pid = self._seed_paper(code)
            resp = self.client.patch(
                f"/api/papers/{pid}/questions/Q3",
                json={
                    "expected_revision_number": 1,
                    "question_text": f"Updated {code} sample question with clear instructions.",
                    "correct_answer": f"Updated {code} answer key.",
                },
            )
            self.assertEqual(resp.status_code, 200, f"Edit failed for {code}")
            data = resp.get_json()["data"]
            self.assertEqual(data["current_revision_number"], 2)
            self.assertEqual(data["validation_report"]["summary"]["errors"], 0)

    def test_browser_paper_editor_edit_question_and_ai_proposal_accept(self) -> None:
        from tests.test_generator_initialization import (
            FRONTEND_DIR,
            _QuietStaticHandler,
            _find_headless_browser,
        )

        browser = _find_headless_browser()
        if browser is None:
            self.skipTest("Headless Edge/Chrome not available.")

        paper_id = self._seed_paper("SCI")
        tmp_front = Path(self.temp_dir.name) / "frontend"
        shutil.copytree(FRONTEND_DIR, tmp_front)

        frontend_srv = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            partial(_QuietStaticHandler, directory=str(tmp_front)),
        )
        front_port = frontend_srv.server_address[1]
        app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": self.db_path,
                "STORAGE_DIR": Path(self.temp_dir.name) / "storage",
                "VECTOR_STORE_DIR": Path(self.temp_dir.name) / "vector_store",
                "CORS_ALLOWED_ORIGINS": [f"http://127.0.0.1:{front_port}"],
            }
        )
        backend_srv = make_server("127.0.0.1", 0, app)
        back_port = backend_srv.server_address[1]

        api_js_path = tmp_front / "js" / "api.js"
        api_js_path.write_text(
            api_js_path.read_text(encoding="utf-8").replace(":5000", f":{back_port}"),
            encoding="utf-8",
        )

        proposed_json = json.dumps(
            {
                "question_text": "Explain how chlorophyll captures light during photosynthesis.",
                "question_type": "short",
                "marks": 4,
                "difficulty_level": "Medium",
                "options": None,
                "correct_answer": "Chlorophyll absorbs red/blue photons to energize electrons.",
                "chapter": "Photosynthesis",
                "topic": "Chlorophyll",
                "rationale": "Clarified mechanism.",
            }
        )
        stub = _StubQuestionRegenProvider([proposed_json])

        probe_head = (
            "<script>"
            "window.__probeErrors=[];"
            "window.addEventListener('error',(e)=>window.__probeErrors.push('ERR:'+e.message));"
            "window.addEventListener('unhandledrejection',(e)=>window.__probeErrors.push('REJ:'+String(e.reason)));"
            f"try{{window.localStorage.setItem('examcraft_last_saved_paper_id','{paper_id}');}}catch(e){{}}"
            "</script>"
        )
        probe_foot = (
            "<pre id='__probe_report'></pre><script>"
            "window.addEventListener('DOMContentLoaded',()=>{"
            "const btn=document.querySelector('button[data-view=\"paper-editor\"]');if(btn)btn.click();"
            "setTimeout(()=>{"
            "const qBtns=Array.from(document.querySelectorAll('#editor-questions-list button'));"
            "const q3Btn=qBtns.find(b=>b.textContent.includes('(Q3)'));"
            "if(q3Btn)q3Btn.click();"
            "const txt=document.getElementById('edit-q-text');"
            "if(txt)txt.value='Describe photosynthesis step by step.';"
            "const saveBtn=document.getElementById('editor-save-question-btn');"
            "if(saveBtn)saveBtn.click();"
            "},700);"
            "setTimeout(()=>{"
            "const qBtns=Array.from(document.querySelectorAll('#editor-questions-list button'));"
            "const q3Btn=qBtns.find(b=>b.textContent.includes('(Q3)'));"
            "if(q3Btn)q3Btn.click();"
            "const rBtn=document.getElementById('editor-request-regen-btn');"
            "if(rBtn)rBtn.click();"
            "},1500);"
            "setTimeout(()=>{"
            "const accBtn=document.getElementById('editor-accept-proposal-btn');"
            "if(accBtn)accBtn.click();"
            "},2300);"
            "setTimeout(()=>{"
            "const rep={"
            "errors:window.__probeErrors,"
            "hasEditor:Boolean(window.ExamCraftPaperEditor),"
            "revBadge:(document.getElementById('editor-revision-badge')||{}).textContent,"
            "revRows:document.querySelectorAll('#editor-revisions-body tr').length,"
            "q3Text:(document.getElementById('edit-q-text')||{}).value,"
            "proposalHidden:(document.getElementById('editor-proposal-box')||{}).hidden,"
            "valSummary:(document.getElementById('editor-validation-summary')||{}).textContent"
            "};"
            "document.getElementById('__probe_report').textContent=JSON.stringify(rep);"
            "},3100);"
            "});</script>"
        )
        raw_index = (tmp_front / "index.html").read_text(encoding="utf-8")
        patched = raw_index.replace("</head>", probe_head + "</head>", 1).replace("</body>", probe_foot + "</body>", 1)
        (tmp_front / "_harness_p84.html").write_text(patched, encoding="utf-8")

        t_back = threading.Thread(target=backend_srv.serve_forever, daemon=True)
        t_front = threading.Thread(target=frontend_srv.serve_forever, daemon=True)
        t_back.start()
        t_front.start()
        try:
            with patch(
                "app.services.question_editor_service.get_llm_provider_from_config",
                return_value=stub,
            ):
                proc = subprocess.run(
                    [
                        browser,
                        "--headless=new",
                        "--no-sandbox",
                        "--disable-gpu",
                        "--virtual-time-budget=4500",
                        "--dump-dom",
                        f"http://127.0.0.1:{front_port}/_harness_p84.html",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            m = re.search(r'<pre id="__probe_report"[^>]*>(.*?)</pre>', proc.stdout, re.S)
            self.assertIsNotNone(m)
            rep = json.loads(m.group(1))
            self.assertEqual(rep["errors"], [])
            self.assertTrue(rep["hasEditor"])
            self.assertEqual(rep["revBadge"], "Revision 3")
            self.assertEqual(rep["revRows"], 3)
            self.assertTrue(rep["proposalHidden"])
            self.assertIn("chlorophyll captures light", rep["q3Text"])
        finally:
            backend_srv.shutdown()
            backend_srv.server_close()
            frontend_srv.shutdown()
            frontend_srv.server_close()
