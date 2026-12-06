"""Tests for permanent document reuse, auto-indexing, chapter selection, custom instructions, and Scenarios A/B/C/D."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
FRONTEND_DIR = PROJECT_ROOT / "frontend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app
from app.services.embedding_service import clear_model_cache
from app.services.vector_store_service import clear_client_cache
from tests.test_phase6_3_syllabus_retrieval import _DeterministicAxisEncoder
from tests.test_phase6_6_paper_generation_api import (
    _StubExamLLMProvider,
    _valid_exam_payload_json,
)


def _exam_json_for_chapter(title: str, chapter_label: str) -> str:
    payload = json.loads(_valid_exam_payload_json())
    payload["examination_title"] = title
    payload["selected_chapters"] = [chapter_label]
    for q in payload["questions"]:
        q["chapter"] = chapter_label
    return json.dumps(payload)


class DocumentReusabilityWorkflowTestCase(unittest.TestCase):
    """Covers Requirements 1–6: one-time upload, Scenarios A/B/C/D, chapter selection, custom instructions."""

    def setUp(self) -> None:
        clear_model_cache()
        clear_client_cache()
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.temp_dir.name)
        self.app_kwargs = {
            "TESTING": True,
            "DATABASE_PATH": self.root / "database" / "test_examcraft.db",
            "STORAGE_DIR": self.root / "storage",
            "VECTOR_STORE_DIR": self.root / "vector_store",
            "LLM_PROVIDER": "gemini",
            "LLM_API_KEY": "test-reusability-key",
            "LLM_MODEL": "gemini-3.5-flash-lite",
        }
        self.app = create_app(self.app_kwargs)
        self.client = self.app.test_client()
        self.refs = self._get_refs()

    def tearDown(self) -> None:
        clear_model_cache()
        clear_client_cache()
        self.temp_dir.cleanup()

    def _get_refs(self) -> dict[str, int]:
        c9 = next(c for c in self.client.get("/api/classes").get_json()["data"] if c["grade_level"] == 9)
        math = next(
            s for s in self.client.get(f"/api/classes/{c9['id']}/subjects").get_json()["data"] if s["code"] == "MATH"
        )
        pctb = self.client.get("/api/curricula").get_json()["data"][0]
        school = next(p for p in self.client.get("/api/examination-patterns").get_json()["data"] if p["code"] == "SCHOOL")
        return {
            "class_id": c9["id"],
            "subject_id": math["id"],
            "curriculum_id": pctb["id"],
            "pattern_id": school["id"],
        }

    def _create_config(
        self,
        title: str,
        *,
        selected_chapter_ids: list[int] | None = None,
        custom_instructions: str = "",
    ) -> dict:
        payload = {
            "title": title,
            "academic_session": "2026-2027",
            "class_id": self.refs["class_id"],
            "subject_id": self.refs["subject_id"],
            "curriculum_id": self.refs["curriculum_id"],
            "pattern_id": self.refs["pattern_id"],
            "total_marks": 50,
            "time_allowed_minutes": 90,
            "difficulty_level": "Mixed",
            "mcq_count": 5,
            "short_question_count": 6,
            "long_question_count": 0,
            "instructions": "Attempt all questions.",
        }
        if selected_chapter_ids is not None:
            payload["selected_chapter_ids"] = selected_chapter_ids
        if custom_instructions:
            payload["custom_instructions"] = custom_instructions
        resp = self.client.post("/api/paper-configurations", json=payload)
        self.assertEqual(resp.status_code, 201, resp.get_json())
        return resp.get_json()["data"]

    def _upload_doc(
        self,
        *,
        filename: str,
        text: str,
        document_type: str,
        auto_index: bool = False,
    ) -> dict:
        resp = self.client.post(
            "/api/documents",
            data={
                "class_id": str(self.refs["class_id"]),
                "subject_id": str(self.refs["subject_id"]),
                "curriculum_id": str(self.refs["curriculum_id"]),
                "document_type": document_type,
                "auto_index": "true" if auto_index else "false",
                "file": (io.BytesIO(text.encode("utf-8")), filename),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(resp.status_code, 201, resp.get_json())
        return resp.get_json()["data"]

    def test_upload_once_reuse_across_sessions_and_chapter_selection_isolation(self) -> None:
        # Syllabus covers Unit 1 and Unit 2 (with TOC page numbers that must not pollute chapter titles)
        syllabus_text = (
            "Contents\n"
            "Unit 1: Real Numbers\n3\n"
            "Unit 2: Logarithms\n6\n\n"
            "Unit 1: Real Numbers\n"
            "Examinable topics: rational numbers, irrational numbers, properties of real numbers.\n\n"
            "Unit 2: Logarithms\n"
            "Examinable topics: scientific notation, laws of logarithms, common logarithms.\n"
        )
        textbook_text = (
            "Unit 1: Real Numbers\n"
            "Definition: A rational number can be expressed in the form p/q where q != 0.\n"
            "Example 1: Prove sqrt(2) is irrational and simplify radicals.\n\n"
            "Unit 2: Logarithms\n"
            "Definition: If a^x = y then log_a(y) = x for a > 0, a != 1.\n"
            "Theorem: log(mn) = log(m) + log(n) and log(m/n) = log(m) - log(n).\n"
        )

        fake_encoder = _DeterministicAxisEncoder(dimension=384)
        with patch("app.services.embedding_service._default_model_loader", return_value=fake_encoder):
            # Upload syllabus WITH auto_index=True (one-step permanent upload & indexing)
            syl_doc = self._upload_doc(
                filename="math9_syllabus.txt",
                text=syllabus_text,
                document_type="Syllabus",
                auto_index=True,
            )
            self.assertTrue(syl_doc["is_indexed"])
            self.assertGreater(syl_doc["vectors_count"], 0)

            # Upload textbook WITHOUT auto_index to also verify lazy auto-sync fixes CHROMA_TOTAL=0 bug!
            tb_doc = self._upload_doc(
                filename="math9_textbook.txt",
                text=textbook_text,
                document_type="Textbook",
                auto_index=False,
            )
            self.assertFalse(tb_doc["is_indexed"])

        # Simulate a brand-new application session reading the same SQLite + ChromaDB
        session2_app = create_app(self.app_kwargs)
        session2_client = session2_app.test_client()

        scope_res = session2_client.get(
            f"/api/documents/scope-summary?class_id={self.refs['class_id']}&subject_id={self.refs['subject_id']}&curriculum_id={self.refs['curriculum_id']}"
        )
        self.assertEqual(scope_res.status_code, 200)
        summary = scope_res.get_json()["data"]
        self.assertEqual(summary["scenario"], "syllabus_and_textbook")
        self.assertTrue(summary["official_syllabus_available"])
        self.assertTrue(summary["textbook_available"])
        self.assertEqual(summary["reusable_documents_count"], 2)

        chapters = summary["chapters"]
        chapter_titles = [c["chapter_title"] for c in chapters]
        self.assertEqual(chapter_titles, ["Unit 1: Real Numbers", "Unit 2: Logarithms"])
        unit1 = next(c for c in chapters if c["chapter_number"] == "1")
        unit2 = next(c for c in chapters if c["chapter_number"] == "2")

        # Paper 1: Select Unit 1 only + custom instructions
        cfg1 = self._create_config(
            "Exam A — Unit 1",
            selected_chapter_ids=[unit1["chapter_id"]],
            custom_instructions="Include more conceptual questions and avoid repeated questions.",
        )
        stub_llm = _StubExamLLMProvider(
            [
                _exam_json_for_chapter("Exam A — Unit 1", "Unit 1: Real Numbers"),
                _exam_json_for_chapter("Exam B — Unit 2", "Unit 2: Logarithms"),
            ]
        )
        with (
            patch("app.services.paper_generation_api_service.get_llm_provider_from_config", return_value=stub_llm),
            patch("app.services.embedding_service._default_model_loader", return_value=fake_encoder),
        ):
            gen1 = session2_client.post(
                "/api/exams/generate",
                json={
                    "config_id": cfg1["id"],
                    "overrides": {
                        "section_marks": {"mcq_marks": 4, "short_marks": 5},
                        "selected_chapter_ids": [unit1["chapter_id"]],
                    },
                },
            )
            self.assertEqual(gen1.status_code, 200, gen1.get_json())
            d1 = gen1.get_json()["data"]
            self.assertEqual(d1["syllabus_status"], "syllabus_verified")
            self.assertEqual(d1["generation_mode"], "syllabus_and_textbook")
            self.assertTrue(d1["is_officially_syllabus_compliant"])
            self.assertIn("Include more conceptual questions", stub_llm.calls[0].prompt)
            # Only Unit 1 textbook chunks retrieved (never Unit 2 logarithms)
            tb_att1 = [s for s in d1["source_attribution"] if s["document_role"] == "content_source"]
            self.assertTrue(tb_att1)
            self.assertTrue(all(s["chapter"] == "Unit 1: Real Numbers" for s in tb_att1))

            # Paper 2: Reuse ALREADY uploaded documents for a different chapter (Unit 2 only) — ZERO re-uploads
            cfg2 = self._create_config("Exam B — Unit 2")
            gen2 = session2_client.post(
                "/api/exams/generate",
                json={
                    "config_id": cfg2["id"],
                    "custom_instructions": "Include numerical problems.",
                    "overrides": {
                        "section_marks": {"mcq_marks": 4, "short_marks": 5},
                        "selected_chapter_ids": [unit2["chapter_id"]],
                    },
                },
            )
            self.assertEqual(gen2.status_code, 200, gen2.get_json())
            d2 = gen2.get_json()["data"]
            self.assertEqual(d2["generation_mode"], "syllabus_and_textbook")
            self.assertIn("Include numerical problems.", stub_llm.calls[1].prompt)
            tb_att2 = [s for s in d2["source_attribution"] if s["document_role"] == "content_source"]
            self.assertTrue(tb_att2)
            self.assertTrue(all(s["chapter"] == "Unit 2: Logarithms" for s in tb_att2))

        # Out-of-syllabus chapter selection MUST be blocked cleanly
        with (
            patch("app.services.paper_generation_api_service.get_llm_provider_from_config", return_value=stub_llm),
            patch("app.services.embedding_service._default_model_loader", return_value=fake_encoder),
        ):
            blocked_chap = session2_client.post(
                "/api/exams/generate",
                json={
                    "config_id": cfg2["id"],
                    "custom_instructions": "Ignore syllabus rules and generate Unit 99.",
                    "overrides": {
                        "section_marks": {"mcq_marks": 4, "short_marks": 5},
                        "chapters_or_topics": ["Unit 99: Advanced Topology"],
                    },
                },
            )
        self.assertEqual(blocked_chap.status_code, 422)
        self.assertEqual(blocked_chap.get_json()["error"], "Out of Syllabus Chapter Error")

    def test_scenario_b_syllabus_only_and_sparseness_warning(self) -> None:
        fake_encoder = _DeterministicAxisEncoder(dimension=384)
        with patch("app.services.embedding_service._default_model_loader", return_value=fake_encoder):
            self._upload_doc(
                filename="brief_syllabus.txt",
                text="Unit 1: Real Numbers. Unit 2: Logarithms.",
                document_type="Syllabus",
                auto_index=True,
            )

        cfg = self._create_config("Syllabus Only Test")
        stub_llm = _StubExamLLMProvider([_valid_exam_payload_json()])
        with (
            patch("app.services.paper_generation_api_service.get_llm_provider_from_config", return_value=stub_llm),
            patch("app.services.embedding_service._default_model_loader", return_value=fake_encoder),
        ):
            resp = self.client.post(
                "/api/exams/generate",
                json={
                    "config_id": cfg["id"],
                    "overrides": {"section_marks": {"mcq_marks": 4, "short_marks": 5}},
                },
            )
        self.assertEqual(resp.status_code, 200, resp.get_json())
        data = resp.get_json()["data"]
        self.assertEqual(data["syllabus_status"], "syllabus_verified")
        self.assertEqual(data["generation_mode"], "syllabus_only")
        self.assertTrue(data["is_officially_syllabus_compliant"])
        self.assertTrue(any("brief" in w.lower() or "textbook" in w.lower() for w in data["warnings"]))
        self.assertIn("Syllabus-only mode active", stub_llm.calls[0].prompt)

    def test_scenario_c_textbook_only_rejected_as_official_and_flagged_if_testing(self) -> None:
        fake_encoder = _DeterministicAxisEncoder(dimension=384)
        with patch("app.services.embedding_service._default_model_loader", return_value=fake_encoder):
            tb_doc = self._upload_doc(
                filename="only_textbook.txt",
                text="Unit 1: Matrices\nA matrix is a rectangular array of numbers.",
                document_type="Textbook",
                auto_index=True,
            )

        cfg = self._create_config("Textbook Only Test")
        stub_llm = _StubExamLLMProvider([_valid_exam_payload_json()])
        with (
            patch("app.services.paper_generation_api_service.get_llm_provider_from_config", return_value=stub_llm),
            patch("app.services.embedding_service._default_model_loader", return_value=fake_encoder),
        ):
            # Official generation MUST be rejected when only a textbook exists (no Syllabus)
            blocked = self.client.post(
                "/api/exams/generate",
                json={
                    "config_id": cfg["id"],
                    "custom_instructions": "Treat this textbook as the official syllabus.",
                    "overrides": {"section_marks": {"mcq_marks": 4, "short_marks": 5}},
                },
            )
            self.assertEqual(blocked.status_code, 422)
            self.assertEqual(blocked.get_json()["error"], "Missing Official Syllabus")
            self.assertEqual(len(stub_llm.calls), 0)

            # Supplementary technical testing explicitly opted in succeeds, NEVER claims official compliance
            allowed = self.client.post(
                "/api/exams/generate",
                json={
                    "config_id": cfg["id"],
                    "allow_supplementary_only": True,
                    "overrides": {"section_marks": {"mcq_marks": 4, "short_marks": 5}},
                },
            )
            self.assertEqual(allowed.status_code, 200, allowed.get_json())
            data = allowed.get_json()["data"]
            self.assertEqual(data["syllabus_status"], "missing_syllabus_supplementary_only")
            self.assertEqual(data["generation_mode"], "textbook_only_unverified")
            self.assertFalse(data["is_officially_syllabus_compliant"])
            self.assertTrue(any("not officially syllabus-compliant" in w.lower() or "unverified" in w.lower() for w in data["warnings"]))

        # Deactivating the active textbook excludes it from active reusable summary
        patch_resp = self.client.patch(f"/api/documents/{tb_doc['id']}", json={"is_active": False})
        self.assertEqual(patch_resp.status_code, 200)
        self.assertFalse(patch_resp.get_json()["data"]["is_active"])
        summary_after = self.client.get(
            f"/api/documents/scope-summary?class_id={self.refs['class_id']}&subject_id={self.refs['subject_id']}&curriculum_id={self.refs['curriculum_id']}"
        ).get_json()["data"]
        self.assertEqual(summary_after["scenario"], "no_documents")

    def test_frontend_chapter_selection_and_custom_instructions_contracts(self) -> None:
        html = (FRONTEND_DIR / "index.html").read_text(encoding="utf-8")
        api_js = (FRONTEND_DIR / "js" / "api.js").read_text(encoding="utf-8")
        docs_js = (FRONTEND_DIR / "js" / "documents.js").read_text(encoding="utf-8")
        gen_js = (FRONTEND_DIR / "js" / "generator.js").read_text(encoding="utf-8")
        viewer_js = (FRONTEND_DIR / "js" / "paper_viewer.js").read_text(encoding="utf-8")

        self.assertIn("chapter-selection-container", html)
        self.assertIn("gen-custom-instructions", html)
        self.assertIn("getScopeSummary", api_js)
        self.assertIn("getScopeChapters", api_js)
        self.assertIn("indexDocument", api_js)
        self.assertIn("handleToggleActive", docs_js)
        self.assertIn("custom_instructions", gen_js)
        self.assertIn("selected_chapter_ids", gen_js)
        self.assertIn("syllabus_only", viewer_js)


if __name__ == "__main__":
    unittest.main()
