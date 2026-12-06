"""TDD tests for paper generation timeout investigation, embedding caching, and syllabus reindexing."""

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
from app.services.embedding_service import clear_model_cache, get_embedding_model
from app.services.exceptions import LLMTimeoutError
from app.services.vector_store_service import clear_client_cache, get_chroma_client, get_or_create_collection
from tests.test_phase6_3_syllabus_retrieval import _DeterministicAxisEncoder
from tests.test_phase6_6_paper_generation_api import (
    _StubExamLLMProvider,
    _valid_exam_payload_json,
)


class TimeoutAndSyllabusReindexingTestCase(unittest.TestCase):
    """Covers document metadata/vector reindexing, embedding warm/cache, LLM 504 vs frontend timeouts, and E2E generation."""

    def setUp(self) -> None:
        clear_model_cache()
        clear_client_cache()
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.temp_dir.name)
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": self.root / "database" / "test_examcraft.db",
                "STORAGE_DIR": self.root / "storage",
                "VECTOR_STORE_DIR": self.root / "vector_store",
                "LLM_PROVIDER": "gemini",
                "LLM_API_KEY": "test-secret-timeout-key",
                "LLM_MODEL": "gemini-3.5-flash-lite",
            }
        )
        self.client = self.app.test_client()
        self.refs = self._get_refs()

    def tearDown(self) -> None:
        clear_model_cache()
        clear_client_cache()
        self.temp_dir.cleanup()

    def _get_refs(self) -> dict[str, int]:
        c9 = next(c for c in self.client.get("/api/classes").get_json()["data"] if c["grade_level"] == 9)
        math = next(s for s in self.client.get(f"/api/classes/{c9['id']}/subjects").get_json()["data"] if s["code"] == "MATH")
        pctb = self.client.get("/api/curricula").get_json()["data"][0]
        school = next(p for p in self.client.get("/api/examination-patterns").get_json()["data"] if p["code"] == "SCHOOL")
        return {
            "class_id": c9["id"],
            "subject_id": math["id"],
            "curriculum_id": pctb["id"],
            "pattern_id": school["id"],
        }

    def test_notes_blocked_then_patch_metadata_updates_vectors_and_enables_generation(self) -> None:
        # 1. Upload Notes document -> role must remain supplementary (never official syllabus)
        up = self.client.post(
            "/api/documents",
            data={
                "class_id": str(self.refs["class_id"]),
                "subject_id": str(self.refs["subject_id"]),
                "curriculum_id": str(self.refs["curriculum_id"]),
                "document_type": "Notes",
                "file": (io.BytesIO(b"Unit 1 Matrices and Determinants definitions and properties."), "math_notes.txt"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(up.status_code, 201)
        doc = up.get_json()["data"]
        self.assertEqual(doc["document_type"], "Notes")
        self.assertEqual(doc["document_role"], "supplementary")

        fake_encoder = _DeterministicAxisEncoder(dimension=384)
        with patch("app.services.embedding_service._default_model_loader", return_value=fake_encoder):
            idx = self.client.post(f"/api/documents/{doc['id']}/index", json={})
            self.assertEqual(idx.status_code, 200)

        cfg = self.client.post(
            "/api/paper-configurations",
            json={
                "title": "Class 9 Math Test",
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
            },
        ).get_json()["data"]

        # 2. Generating while document is Notes MUST block with 422 Missing Official Syllabus
        stub_llm = _StubExamLLMProvider([_valid_exam_payload_json()])
        with (
            patch("app.services.paper_generation_api_service.get_llm_provider_from_config", return_value=stub_llm),
            patch("app.services.embedding_service._default_model_loader", return_value=fake_encoder),
        ):
            blocked = self.client.post(
                "/api/exams/generate",
                json={
                    "config_id": cfg["id"],
                    "overrides": {"section_marks": {"mcq_marks": 4, "short_marks": 5}},
                },
            )
        self.assertEqual(blocked.status_code, 422)
        self.assertEqual(blocked.get_json()["error"], "Missing Official Syllabus")
        self.assertEqual(len(stub_llm.calls), 0)

        # 3. Safe metadata update (Notes -> Syllabus) updates SQLite + ChromaDB vectors WITHOUT deleting/duplicating
        patch_resp = self.client.patch(
            f"/api/documents/{doc['id']}",
            json={"document_type": "Syllabus"},
        )
        self.assertEqual(patch_resp.status_code, 200)
        updated_doc = patch_resp.get_json()["data"]
        self.assertEqual(updated_doc["id"], doc["id"])
        self.assertEqual(updated_doc["document_type"], "Syllabus")
        self.assertEqual(updated_doc["document_role"], "syllabus_source")
        self.assertEqual(updated_doc["processing_status"], "Processed")

        # Verify ChromaDB vectors were updated directly to syllabus_source without duplicate documents
        all_docs = self.client.get("/api/documents").get_json()["data"]
        self.assertEqual(len(all_docs), 1)
        idx_status = self.client.get(f"/api/documents/{doc['id']}/index").get_json()["data"]
        self.assertEqual(idx_status["vectors_count"], updated_doc["chunk_count"])
        self.assertEqual(idx_status["document_roles"], ["syllabus_source"])

        # 4. Complete paper generation now retrieves syllabus_source and succeeds with separated answer key
        with (
            patch("app.services.paper_generation_api_service.get_llm_provider_from_config", return_value=stub_llm),
            patch("app.services.embedding_service._default_model_loader", return_value=fake_encoder),
        ):
            ok_resp = self.client.post(
                "/api/exams/generate",
                json={
                    "config_id": cfg["id"],
                    "overrides": {"section_marks": {"mcq_marks": 4, "short_marks": 5}},
                },
            )
        self.assertEqual(ok_resp.status_code, 200)
        data = ok_resp.get_json()["data"]
        self.assertEqual(data["syllabus_status"], "syllabus_verified")
        self.assertEqual(len(data["paper"]["questions"]), 11)
        self.assertEqual(len(data["answer_key"]), 11)
        for q in data["paper"]["questions"]:
            self.assertNotIn("correct_answer", q)

    def test_embedding_cache_and_prewarm_avoid_repeated_initialization(self) -> None:
        from app.services.embedding_service import prewarm_embedding_model_async

        load_count = 0
        fake_encoder = _DeterministicAxisEncoder(dimension=384)

        def _counting_loader(name: str, device: str):
            nonlocal load_count
            load_count += 1
            return fake_encoder

        with patch("app.services.embedding_service._default_model_loader", side_effect=_counting_loader):
            t = prewarm_embedding_model_async("intfloat/multilingual-e5-small", "cpu")
            if t is not None:
                t.join(timeout=5)
            m1 = get_embedding_model("intfloat/multilingual-e5-small", "cpu")
            m2 = get_embedding_model("intfloat/multilingual-e5-small", "cpu")
        self.assertIs(m1, m2)
        self.assertEqual(load_count, 1)

    def test_llm_timeout_returns_504_distinct_from_connection_timeout(self) -> None:
        up = self.client.post(
            "/api/documents",
            data={
                "class_id": str(self.refs["class_id"]),
                "subject_id": str(self.refs["subject_id"]),
                "curriculum_id": str(self.refs["curriculum_id"]),
                "document_type": "Syllabus",
                "file": (io.BytesIO(b"Unit 1 Matrices syllabus content."), "syllabus.txt"),
            },
            content_type="multipart/form-data",
        )
        doc_id = up.get_json()["data"]["id"]
        fake_encoder = _DeterministicAxisEncoder(dimension=384)
        with patch("app.services.embedding_service._default_model_loader", return_value=fake_encoder):
            self.client.post(f"/api/documents/{doc_id}/index", json={})

        cfg = self.client.post(
            "/api/paper-configurations",
            json={
                "title": "Timeout Check",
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
            },
        ).get_json()["data"]

        timeout_llm = _StubExamLLMProvider(
            error_to_raise=LLMTimeoutError("LLM provider request timed out after 45.0s.")
        )
        with (
            patch("app.services.paper_generation_api_service.get_llm_provider_from_config", return_value=timeout_llm),
            patch("app.services.embedding_service._default_model_loader", return_value=fake_encoder),
        ):
            resp = self.client.post(
                "/api/exams/generate",
                json={
                    "config_id": cfg["id"],
                    "overrides": {"section_marks": {"mcq_marks": 4, "short_marks": 5}},
                },
            )
        self.assertEqual(resp.status_code, 504)
        body = resp.get_json()
        self.assertEqual(body["error"], "LLM Request Timeout")

    def test_frontend_timeouts_and_duplicate_protection_settings(self) -> None:
        api_js = (FRONTEND_DIR / "js" / "api.js").read_text(encoding="utf-8")
        docs_js = (FRONTEND_DIR / "js" / "documents.js").read_text(encoding="utf-8")
        gen_js = (FRONTEND_DIR / "js" / "generator.js").read_text(encoding="utf-8")

        # No 30000ms timeouts on heavy embedding/document/generation endpoints
        self.assertNotIn("timeoutMs: 30000", api_js)
        self.assertIn("DOCUMENT_PROCESSING_TIMEOUT_MS", api_js)
        self.assertIn("EXAM_GENERATION_TIMEOUT_MS", api_js)
        self.assertIn("updateDocumentMetadata", api_js)
        self.assertIn('method: "PATCH"', api_js)

        # Documents UI supports metadata-only edits without re-uploading file
        self.assertIn("updateDocumentMetadata", docs_js)

        # Duplicate submission guard + explicit distinction between HTTP 504 LLM timeout and browser AbortError
        self.assertIn("isGenerating", gen_js)
        self.assertIn("LLM Request Timeout", gen_js)
        self.assertIn("error.isTimeout", gen_js)


if __name__ == "__main__":
    unittest.main()
