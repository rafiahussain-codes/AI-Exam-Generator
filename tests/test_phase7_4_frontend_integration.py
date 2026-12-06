"""Phase 7.4–7.6 Frontend Integration static contract and live API integration tests.

Clearly distinguishes static Python-based HTML/JS/CSS checks and live Flask HTTP
integration checks from browser UI E2E tests (since Node/npm and browser drivers
are unavailable in this environment).
"""

from __future__ import annotations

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
from app.services.paper_generation_api_service import ALLOWED_GENERATE_FIELDS
from app.services.vector_store_service import clear_client_cache
from tests.test_phase5_embeddings import _FakeSentenceTransformer
from tests.test_phase6_6_paper_generation_api import (
    _StubCollection,
    _StubExamLLMProvider,
    _valid_exam_payload_json,
)


class Phase7FrontendStaticContractTestCase(unittest.TestCase):
    """Static checks for Template Library, Designer, Branding, Generation integration, and XSS safety."""

    def test_html_contains_template_library_designer_branding_and_generator_selector(self) -> None:
        html = (FRONTEND_DIR / "index.html").read_text(encoding="utf-8")

        required_ids = [
            "view-templates",
            "create-template-btn",
            "tpl-search-input",
            "tpl-category-filter",
            "tpl-subject-filter",
            "tpl-pattern-filter",
            "templates-grid",
            "template-preview-panel",
            "template-preview-notice",
            "template-designer-panel",
            "designer-name",
            "designer-page-size",
            "designer-orientation",
            "designer-urdu-direction",
            "designer-live-preview-container",
            "designer-save-btn",
            "template-versions-panel",
            "view-settings",
            "branding-form",
            "branding-school-name",
            "branding-logo-input",
            "branding-logo-preview",
            "branding-logo-placeholder",
            "branding-logo-upload-btn",
            "branding-logo-remove-btn",
            "gen-template-select",
            "gen-selected-template-badge",
        ]
        for dom_id in required_ids:
            self.assertIn(f'id="{dom_id}"', html, f"Missing required Phase 7 element id='{dom_id}'")

        self.assertIn("SAMPLE TEMPLATE PREVIEW", html)
        self.assertIn('<link rel="stylesheet" href="css/templates.css" />', html)
        self.assertIn('<script src="js/templates.js"></script>', html)
        self.assertIn('<script src="js/branding.js"></script>', html)

    def test_api_js_exposes_all_phase7_endpoints(self) -> None:
        api_js = (FRONTEND_DIR / "js" / "api.js").read_text(encoding="utf-8")
        for expected in (
            "/api/templates",
            "/api/templates/meta",
            "/api/settings/branding",
            "/api/settings/branding/logo",
            "listTemplates",
            "createTemplate",
            "updateTemplate",
            "duplicateTemplate",
            "activateTemplate",
            "deactivateTemplate",
            "deleteTemplate",
            "getTemplateVersions",
            "restoreTemplateVersion",
            "getBrandingSettings",
            "updateBrandingSettings",
            "uploadBrandingLogo",
            "deleteBrandingLogo",
            "associateConfigurationTemplate",
        ):
            self.assertIn(expected, api_js, f"Missing '{expected}' in api.js")

    def test_frontend_scripts_enforce_safe_dom_and_no_answer_key_leakage(self) -> None:
        for rel in ("js/templates.js", "js/branding.js", "js/paper_viewer.js", "js/generator.js"):
            path = FRONTEND_DIR / rel
            self.assertTrue(path.exists(), f"Missing required frontend file {rel}")
            text = path.read_text(encoding="utf-8")
            for sink in (".innerHTML", ".outerHTML", "insertAdjacentHTML", "document.write("):
                self.assertNotIn(sink, text, f"Unsafe DOM sink '{sink}' in {rel}")
            self.assertIn(".textContent", text, f"Expected safe textContent assignment in {rel}")
            if rel in ("js/templates.js", "js/paper_viewer.js", "js/generator.js"):
                self.assertIn("document.createElement", text)
            self.assertNotIn("AIza", text)
            self.assertNotIn("LLM_API_KEY", text)

        viewer_js = (FRONTEND_DIR / "js" / "paper_viewer.js").read_text(encoding="utf-8")
        self.assertIn("renderTemplatePreviewSheet", viewer_js)
        self.assertIn("applyTemplatePresentation", viewer_js)
        self.assertIn("SAMPLE TEMPLATE PREVIEW", viewer_js)

        generator_js = (FRONTEND_DIR / "js" / "generator.js").read_text(encoding="utf-8")
        self.assertIn("template_id", generator_js)
        self.assertIn("template_id", ALLOWED_GENERATE_FIELDS)
        # Re-rendering on template switch must reuse cached generated response, not re-call LLM
        self.assertIn("lastGeneratedResponse", generator_js)


class Phase7GenerationTemplateIntegrationTestCase(unittest.TestCase):
    """Live Flask API integration verifying template association & unchanged question generation."""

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
                "LLM_API_KEY": "test-secret-phase76-key",
                "LLM_MODEL": "gemini-3.5-flash-lite",
            }
        )
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        clear_model_cache()
        clear_client_cache()
        self.temp_dir.cleanup()

    def test_generate_associates_selected_template_and_preserves_answer_key_separation(self) -> None:
        c9 = next(c for c in self.client.get("/api/classes").get_json()["data"] if c["grade_level"] == 9)
        math = next(
            s
            for s in self.client.get(f"/api/classes/{c9['id']}/subjects").get_json()["data"]
            if s["code"] == "MATH"
        )
        pctb = self.client.get("/api/curricula").get_json()["data"][0]
        school = next(p for p in self.client.get("/api/examination-patterns").get_json()["data"] if p["code"] == "SCHOOL")
        math_tpl = self.client.get(f"/api/templates?subject_id={math['id']}").get_json()["data"][0]

        cfg = self.client.post(
            "/api/paper-configurations",
            json={
                "title": "Math With Template Association",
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
                "template_id": math_tpl["id"],
            },
        ).get_json()["data"]

        stub_col = _StubCollection(
            [
                {
                    "id": "doc1_chunk_0",
                    "document": "Unit 1 Matrices syllabus.",
                    "metadata": {
                        "document_id": 1,
                        "chunk_id": "doc1_chunk_0",
                        "chunk_index": 0,
                        "document_role": "syllabus_source",
                        "document_type": "Official Syllabus",
                        "original_filename": "math_syllabus.pdf",
                        "class_id": c9["id"],
                        "class_name": "Class 9",
                        "subject_id": math["id"],
                        "subject_name": "Mathematics",
                        "curriculum_id": pctb["id"],
                        "curriculum_code": "PCTB",
                        "chapter": "Chapter 1",
                        "topic": "Matrices",
                    },
                    "distance": 0.1,
                }
            ]
        )
        stub_llm = _StubExamLLMProvider([_valid_exam_payload_json()])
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
                    "config_id": cfg["id"],
                    "overrides": {"section_marks": {"mcq_marks": 4, "short_marks": 5}},
                },
            )

        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()["data"]
        self.assertEqual(data["selected_template"]["template_id"], math_tpl["id"])
        self.assertEqual(data["selected_template"]["version_number"], 1)
        self.assertEqual(data["selected_template"]["name"], math_tpl["name"])
        for q in data["paper"]["questions"]:
            self.assertNotIn("correct_answer", q)
        self.assertGreater(len(data["answer_key"]), 0)


if __name__ == "__main__":
    unittest.main()
