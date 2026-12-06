"""Phase 3 REST API and SQLite persistence tests."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app


class Phase3ApiTestCase(unittest.TestCase):
    """Verify Phase 3 dashboard, classes/subjects, and paper configuration APIs."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.test_db_path = Path(self.temp_dir.name) / "database" / "test_examcraft.db"
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": self.test_db_path,
            }
        )
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _get_reference_ids(self) -> dict[str, int]:
        classes = self.client.get("/api/classes").get_json()["data"]
        class_9 = next(c for c in classes if c["grade_level"] == 9)
        class_1 = next(c for c in classes if c["grade_level"] == 1)

        subjects_9 = self.client.get(
            f"/api/classes/{class_9['id']}/subjects"
        ).get_json()["data"]
        math_subject = next(s for s in subjects_9 if s["code"] == "MATH")

        curricula = self.client.get("/api/curricula").get_json()["data"]
        pctb = next(cur for cur in curricula if cur["short_code"] == "PCTB")

        patterns = self.client.get("/api/examination-patterns").get_json()["data"]
        school = next(p for p in patterns if p["code"] == "SCHOOL")

        return {
            "class_9_id": class_9["id"],
            "class_1_id": class_1["id"],
            "math_id": math_subject["id"],
            "pctb_id": pctb["id"],
            "school_pattern_id": school["id"],
        }

    def test_classes_curricula_patterns_and_subjects_retrieval(self) -> None:
        classes_resp = self.client.get("/api/classes")
        self.assertEqual(classes_resp.status_code, 200)
        classes = classes_resp.get_json()["data"]
        self.assertEqual(len(classes), 9)
        self.assertEqual([c["grade_level"] for c in classes], list(range(1, 10)))

        class_1 = classes[0]
        class_9 = classes[8]

        subj_1_resp = self.client.get(f"/api/classes/{class_1['id']}/subjects")
        self.assertEqual(subj_1_resp.status_code, 200)
        self.assertEqual(subj_1_resp.get_json()["data"], [])

        subj_9_resp = self.client.get(f"/api/classes/{class_9['id']}/subjects")
        self.assertEqual(subj_9_resp.status_code, 200)
        subj_9 = subj_9_resp.get_json()["data"]
        self.assertEqual(len(subj_9), 1)
        self.assertEqual(subj_9[0]["name"], "Mathematics")

        missing_class_resp = self.client.get("/api/classes/9999/subjects")
        self.assertEqual(missing_class_resp.status_code, 404)

        curricula_resp = self.client.get("/api/curricula")
        self.assertEqual(curricula_resp.status_code, 200)
        self.assertEqual(curricula_resp.get_json()["data"][0]["short_code"], "PCTB")

        patterns_resp = self.client.get("/api/examination-patterns")
        self.assertEqual(patterns_resp.status_code, 200)
        codes = {p["code"] for p in patterns_resp.get_json()["data"]}
        self.assertEqual(codes, {"SCHOOL", "BOARD"})

    def test_dashboard_stats_initial_and_after_draft_lifecycle(self) -> None:
        initial = self.client.get("/api/dashboard/stats")
        self.assertEqual(initial.status_code, 200)
        stats = initial.get_json()["data"]
        self.assertEqual(stats["total_classes"], 9)
        self.assertEqual(stats["total_subjects"], 9)
        self.assertEqual(stats["configured_class_subjects"], 1)
        self.assertEqual(stats["uploaded_documents"], 0)
        self.assertEqual(stats["generated_papers"], 0)
        self.assertEqual(stats["draft_configurations"], 0)
        self.assertEqual(stats["recent_activity"], [])

    def test_paper_configuration_save_retrieve_and_delete(self) -> None:
        refs = self._get_reference_ids()
        payload = {
            "class_id": refs["class_9_id"],
            "subject_id": refs["math_id"],
            "curriculum_id": refs["pctb_id"],
            "pattern_id": refs["school_pattern_id"],
            "title": "Class 9 Mathematics First Term Examination",
            "academic_session": "2026-2027",
            "total_marks": 50,
            "time_allowed_minutes": 90,
            "difficulty_level": "Mixed",
            "mcq_count": 10,
            "short_question_count": 10,
            "long_question_count": 3,
            "instructions": "Attempt all MCQs. Attempt any 2 long questions.",
        }

        create_resp = self.client.post("/api/paper-configurations", json=payload)
        self.assertEqual(create_resp.status_code, 201)
        created = create_resp.get_json()["data"]
        config_id = created["id"]
        self.assertEqual(created["class_name"], "Class 9")
        self.assertEqual(created["subject_name"], "Mathematics")
        self.assertEqual(created["total_marks"], 50)
        self.assertEqual(created["status"], "draft")

        list_resp = self.client.get("/api/paper-configurations")
        self.assertEqual(list_resp.status_code, 200)
        self.assertEqual(len(list_resp.get_json()["data"]), 1)

        detail_resp = self.client.get(f"/api/paper-configurations/{config_id}")
        self.assertEqual(detail_resp.status_code, 200)
        self.assertEqual(detail_resp.get_json()["data"]["title"], payload["title"])

        stats_resp = self.client.get("/api/dashboard/stats").get_json()["data"]
        self.assertEqual(stats_resp["draft_configurations"], 1)
        self.assertEqual(len(stats_resp["recent_activity"]), 1)

        delete_resp = self.client.delete(f"/api/paper-configurations/{config_id}")
        self.assertEqual(delete_resp.status_code, 200)

        after_delete = self.client.get(f"/api/paper-configurations/{config_id}")
        self.assertEqual(after_delete.status_code, 404)

    def test_invalid_paper_configurations_are_rejected(self) -> None:
        refs = self._get_reference_ids()

        # Unmapped class-subject pair (Class 1 + Mathematics)
        unmapped_payload = {
            "class_id": refs["class_1_id"],
            "subject_id": refs["math_id"],
            "curriculum_id": refs["pctb_id"],
            "pattern_id": refs["school_pattern_id"],
            "title": "Invalid Mapping Test",
            "academic_session": "2026-2027",
            "total_marks": 50,
            "time_allowed_minutes": 90,
            "difficulty_level": "Easy",
            "mcq_count": 5,
            "short_question_count": 5,
            "long_question_count": 1,
        }
        resp_unmapped = self.client.post("/api/paper-configurations", json=unmapped_payload)
        self.assertEqual(resp_unmapped.status_code, 400)
        self.assertIn("subject_id", resp_unmapped.get_json()["details"])

        # Zero marks, negative count, invalid difficulty, blank title
        bad_values = {
            "class_id": refs["class_9_id"],
            "subject_id": refs["math_id"],
            "curriculum_id": refs["pctb_id"],
            "pattern_id": refs["school_pattern_id"],
            "title": "   ",
            "academic_session": "",
            "total_marks": 0,
            "time_allowed_minutes": 0,
            "difficulty_level": "Impossible",
            "mcq_count": -1,
            "short_question_count": 0,
            "long_question_count": 0,
        }
        resp_bad = self.client.post("/api/paper-configurations", json=bad_values)
        self.assertEqual(resp_bad.status_code, 400)
        details = resp_bad.get_json()["details"]
        self.assertIn("title", details)
        self.assertIn("total_marks", details)
        self.assertIn("time_allowed_minutes", details)
        self.assertIn("difficulty_level", details)
        self.assertIn("mcq_count", details)

        # Delete missing record returns 404
        resp_missing = self.client.delete("/api/paper-configurations/99999")
        self.assertEqual(resp_missing.status_code, 404)


if __name__ == "__main__":
    unittest.main()
