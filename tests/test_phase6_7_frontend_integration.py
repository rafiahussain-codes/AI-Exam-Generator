"""Phase 6.7 Frontend Integration static contract and live API integration tests.

Note: Node.js/npm is not installed in this environment, so JS/HTML static assertions
and live HTTP integration against the Flask backend are run via Python unittest.
Browser UI E2E tests (if executed separately) are explicitly reported as separate.
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
import threading
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import httpx

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
FRONTEND_DIR = PROJECT_ROOT / "frontend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app
from app.services.embedding_service import clear_model_cache
from app.services.paper_generation_api_service import (
    ALLOWED_GENERATE_FIELDS,
    ALLOWED_OVERRIDE_FIELDS,
)
from app.services.vector_store_service import clear_client_cache
from tests.test_phase5_embeddings import _FakeSentenceTransformer
from tests.test_phase6_6_paper_generation_api import (
    _StubCollection,
    _StubExamLLMProvider,
    _valid_exam_payload_json,
)


class _QuietStaticHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:
        return


class Phase67FrontendStaticContractTestCase(unittest.TestCase):
    """Static verification of HTML structure, API client contract, safety rules, and isolation."""

    def test_html_contains_required_phase6_7_elements_and_safe_defaults(self) -> None:
        html = (FRONTEND_DIR / "index.html").read_text(encoding="utf-8")

        required_ids = [
            "llm-provider-badge",
            "generate-paper-btn",
            "marks-preview-box",
            "gen-mcq-marks",
            "gen-short-marks",
            "gen-long-marks",
            "gen-numerical-marks",
            "gen-chapters-input",
            "gen-max-distance",
            "gen-custom-sections",
            "gen-allow-supplementary",
            "supplementary-compliance-warning",
            "generation-status-panel",
            "retry-generate-btn",
            "paper-output-section",
            "tab-student-paper",
            "tab-answer-key",
            "print-student-paper-btn",
            "print-answer-key-btn",
            "student-paper-container",
            "answer-key-container",
        ]
        for dom_id in required_ids:
            self.assertIn(f'id="{dom_id}"', html, f"Missing required element id='{dom_id}' in index.html")

        # allow_supplementary_only checkbox MUST be unchecked by default
        chk_match = re.search(r'<input[^>]*id="gen-allow-supplementary"[^>]*>', html, re.IGNORECASE)
        self.assertIsNotNone(chk_match)
        self.assertNotIn("checked", chk_match.group(0).lower())

        # Disabled Phase 6 button placeholder must be removed/replaced
        self.assertNotIn('id="future-generate-btn"', html)
        # paper_viewer.js must be loaded before generator.js / app.js
        self.assertIn('<script src="js/paper_viewer.js"></script>', html)
        self.assertLess(
            html.index('<script src="js/paper_viewer.js"></script>'),
            html.index('<script src="js/generator.js"></script>'),
        )

    def test_api_js_exposes_exact_phase6_6_endpoints_and_120s_timeout(self) -> None:
        api_js = (FRONTEND_DIR / "js" / "api.js").read_text(encoding="utf-8")
        self.assertIn('examsProviderStatus: "/api/exams/provider-status"', api_js)
        self.assertIn('examsGenerate: "/api/exams/generate"', api_js)
        self.assertIn("getLLMProviderStatus", api_js)
        self.assertIn("generateExamPaper", api_js)
        self.assertIn("120000", api_js)
        self.assertIn("AbortController", api_js)
        self.assertIn("isTimeout", api_js)
        # No API secrets in frontend JS
        self.assertNotIn("AIza", api_js)
        self.assertNotIn("LLM_API_KEY", api_js)

    def test_paper_viewer_and_generator_enforce_xss_safe_dom_and_strict_isolation(self) -> None:
        viewer_path = FRONTEND_DIR / "js" / "paper_viewer.js"
        self.assertTrue(viewer_path.exists(), "frontend/js/paper_viewer.js must exist.")
        viewer_js = viewer_path.read_text(encoding="utf-8")
        generator_js = (FRONTEND_DIR / "js" / "generator.js").read_text(encoding="utf-8")
        css = (FRONTEND_DIR / "css" / "generator.css").read_text(encoding="utf-8")

        # Zero unsafe HTML injection sinks in viewer or generator
        for forbidden in (".innerHTML", ".outerHTML", "insertAdjacentHTML", "document.write("):
            self.assertNotIn(forbidden, viewer_js, f"Unsafe DOM sink '{forbidden}' found in paper_viewer.js")
            self.assertNotIn(forbidden, generator_js, f"Unsafe DOM sink '{forbidden}' found in generator.js")

        # Safe DOM APIs must be used
        self.assertIn("document.createElement", viewer_js)
        self.assertIn(".textContent", viewer_js)

        # Printed vs attempted marks helpers present
        self.assertIn("computeBlueprintMarksPreview", viewer_js)
        self.assertIn("printedMarks", viewer_js)
        self.assertIn("attemptedMarks", viewer_js)

        # Separate student paper vs teacher answer key containers and strict answer_key check
        self.assertIn("studentPaperContainer", viewer_js)
        self.assertIn("answerKeyContainer", viewer_js)
        self.assertIn("answer_key", viewer_js)

        # Duplicate request lock and manual retry (no auto-retry on timeout)
        self.assertIn("isGenerating", generator_js)
        self.assertIn("retryGenerateBtn", generator_js)

        # Print isolation CSS present
        self.assertIn("@media print", css)
        self.assertIn("printing-student-paper", css)
        self.assertIn("printing-answer-key", css)

    def test_frontend_payload_keys_match_backend_whitelist(self) -> None:
        # Ensure all top-level and override keys documented in generator.js exist in backend whitelist
        generator_js = (FRONTEND_DIR / "js" / "generator.js").read_text(encoding="utf-8")
        expected_top = {"config_id", "overrides", "allow_supplementary_only", "max_distance"}
        expected_overrides = {"section_marks", "chapters_or_topics", "sections"}
        self.assertTrue(expected_top <= ALLOWED_GENERATE_FIELDS)
        self.assertTrue(expected_overrides <= ALLOWED_OVERRIDE_FIELDS)
        for key in expected_top | expected_overrides:
            self.assertIn(key, generator_js)


class Phase67LiveHttpIntegrationTestCase(unittest.TestCase):
    """Live HTTP verification serving real frontend assets + hitting Phase 6.6 Flask endpoints with CORS."""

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
                "LLM_API_KEY": "test-secret-phase67-key",
                "LLM_MODEL": "gemini-3.5-flash-lite",
                "CORS_ALLOWED_ORIGINS": ["http://127.0.0.1:5500", "http://localhost:5500"],
            }
        )
        self.client = self.app.test_client()

        handler = partial(_QuietStaticHandler, directory=str(FRONTEND_DIR))
        self.static_server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.static_port = self.static_server.server_address[1]
        self.static_thread = threading.Thread(target=self.static_server.serve_forever, daemon=True)
        self.static_thread.start()

    def tearDown(self) -> None:
        self.static_server.shutdown()
        self.static_server.server_close()
        clear_model_cache()
        clear_client_cache()
        self.temp_dir.cleanup()

    def test_static_frontend_assets_served_with_http_200(self) -> None:
        with httpx.Client(trust_env=False, timeout=5.0) as http:
            for rel in ("index.html", "js/api.js", "js/paper_viewer.js", "js/generator.js", "css/generator.css"):
                resp = http.get(f"http://127.0.0.1:{self.static_port}/{rel}")
                self.assertEqual(resp.status_code, 200)
                self.assertGreater(len(resp.text), 50)

    def test_phase6_7_payloads_against_live_flask_endpoints(self) -> None:
        classes = self.client.get("/api/classes").get_json()["data"]
        c9 = next(c for c in classes if c["grade_level"] == 9)
        math = next(
            s
            for s in self.client.get(f"/api/classes/{c9['id']}/subjects").get_json()["data"]
            if s["code"] == "MATH"
        )
        pctb = next(c for c in self.client.get("/api/curricula").get_json()["data"] if c["short_code"] == "PCTB")
        school = next(p for p in self.client.get("/api/examination-patterns").get_json()["data"] if p["code"] == "SCHOOL")

        cfg = self.client.post(
            "/api/paper-configurations",
            json={
                "title": "Class 9 Math Phase 6.7 Test",
                "academic_session": "2026-2027",
                "class_id": c9["id"],
                "subject_id": math["id"],
                "curriculum_id": pctb["id"],
                "pattern_id": school["id"],
                "total_marks": 50,
                "time_allowed_minutes": 90,
                "difficulty_level": "Mixed",
                "mcq_count": 5,
                "short_question_count": 6,
                "long_question_count": 0,
                "instructions": "Attempt all questions.",
            },
        ).get_json()["data"]

        # Provider status with Origin header
        pstatus = self.client.get("/api/exams/provider-status", headers={"Origin": "http://127.0.0.1:5500"})
        self.assertEqual(pstatus.status_code, 200)
        self.assertEqual(pstatus.headers.get("Access-Control-Allow-Origin"), "http://127.0.0.1:5500")
        self.assertTrue(pstatus.get_json()["data"]["configured"])

        # Exact payload shaped like Phase 6.7 frontend (config_id + overrides + allow_supplementary_only=True)
        supp_only_col = _StubCollection(
            [
                {
                    "id": "doc3_chunk_0",
                    "document": "Unit 1 Matrices definitions.",
                    "metadata": {
                        "document_id": 3,
                        "chunk_id": "doc3_chunk_0",
                        "chunk_index": 0,
                        "document_role": "supplementary",
                        "document_type": "Reference Notes",
                        "original_filename": "Class_9_Mathematics_Definitions.pdf",
                        "class_id": c9["id"],
                        "class_name": "Class 9",
                        "subject_id": math["id"],
                        "subject_name": "Mathematics",
                        "curriculum_id": pctb["id"],
                        "curriculum_code": "PCTB",
                        "chapter": "Chapter 1",
                        "topic": "Matrices",
                    },
                    "distance": 0.2,
                }
            ]
        )
        stub_llm = _StubExamLLMProvider([_valid_exam_payload_json()])
        fake_emb = _FakeSentenceTransformer()

        with (
            patch("app.services.paper_generation_api_service.get_llm_provider_from_config", return_value=stub_llm),
            patch("app.services.retrieval_service.get_chroma_client", return_value=object()),
            patch("app.services.retrieval_service.get_or_create_collection", return_value=supp_only_col),
            patch("app.services.embedding_service._default_model_loader", return_value=fake_emb),
        ):
            # Missing official syllabus blocked when allow_supplementary_only=False
            blocked_resp = self.client.post(
                "/api/exams/generate",
                headers={"Origin": "http://127.0.0.1:5500"},
                json={
                    "config_id": cfg["id"],
                    "allow_supplementary_only": False,
                    "overrides": {"section_marks": {"mcq_marks": 4, "short_marks": 5}},
                },
            )
            self.assertEqual(blocked_resp.status_code, 422)
            self.assertEqual(blocked_resp.get_json()["error"], "Missing Official Syllabus")

            gen_resp = self.client.post(
                "/api/exams/generate",
                headers={"Origin": "http://127.0.0.1:5500"},
                json={
                    "config_id": cfg["id"],
                    "allow_supplementary_only": True,
                    "max_distance": 0.75,
                    "overrides": {
                        "section_marks": {"mcq_marks": 4, "short_marks": 5},
                        "chapters_or_topics": ["Chapter 1"],
                    },
                },
            )
        self.assertEqual(gen_resp.status_code, 200)
        body = gen_resp.get_json()
        self.assertEqual(body["data"]["syllabus_status"], "missing_syllabus_supplementary_only")
        self.assertGreater(len(body["data"]["answer_key"]), 0)
        for q in body["data"]["paper"]["questions"]:
            self.assertNotIn("correct_answer", q)

        # Optional section override distinguishing printed marks (15) vs attempted marks (10) with empty answer_key
        optional_exam_json = _valid_exam_payload_json(
            total_marks=10,
            mcq_count=0,
            short_count=3,
            short_marks=5,
            difficulty_level="Medium",
            include_short_answer=False,
        )
        # Re-point SEC-B section_marks to attempted marks (10) while 3 questions x 5 = 15 printed marks
        optional_obj = json.loads(optional_exam_json)
        optional_obj["sections"][0]["section_marks"] = 10
        stub_opt_llm = _StubExamLLMProvider([json.dumps(optional_obj)])

        with (
            patch("app.services.paper_generation_api_service.get_llm_provider_from_config", return_value=stub_opt_llm),
            patch("app.services.retrieval_service.get_chroma_client", return_value=object()),
            patch("app.services.retrieval_service.get_or_create_collection", return_value=supp_only_col),
            patch("app.services.embedding_service._default_model_loader", return_value=fake_emb),
        ):
            opt_resp = self.client.post(
                "/api/exams/generate",
                json={
                    "config_id": cfg["id"],
                    "allow_supplementary_only": True,
                    "overrides": {
                        "total_marks": 10,
                        "sections": [
                            {
                                "section_id": "SEC-B",
                                "section_title": "Section B — Short Questions",
                                "instructions": "Attempt any 2 of 3.",
                                "question_type": "short",
                                "total_questions": 3,
                                "questions_to_attempt": 2,
                                "is_compulsory": False,
                                "marks_per_question": 5,
                            }
                        ],
                    },
                },
            )
        self.assertEqual(opt_resp.status_code, 200)
        opt_data = opt_resp.get_json()["data"]
        self.assertEqual(opt_data["blueprint"]["total_printed_marks"], 15)
        self.assertEqual(opt_data["blueprint"]["total_marks"], 10)
        self.assertEqual(opt_data["answer_key"], [])


if __name__ == "__main__":
    unittest.main()
