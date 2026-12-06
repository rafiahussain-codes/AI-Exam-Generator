"""Phase 7.2 TDD unit and API integration tests for Examination Template Management."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app
from app.services.template_schema import build_default_template_config


class Phase72TemplateApiTestCase(unittest.TestCase):
    """Verify template CRUD, filtering, duplication, versioning, system protection, and config association."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": root / "database" / "test_examcraft.db",
                "STORAGE_DIR": root / "storage",
            }
        )
        self.client = self.app.test_client()
        self.refs = self._get_refs()

    def tearDown(self) -> None:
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

    def test_list_and_filter_seeded_system_templates(self) -> None:
        all_resp = self.client.get("/api/templates")
        self.assertEqual(all_resp.status_code, 200)
        items = all_resp.get_json()["data"]
        self.assertEqual(len(items), 10)
        self.assertTrue(all(item["is_system"] for item in items))

        math_resp = self.client.get(f"/api/templates?subject_id={self.refs['subject_id']}")
        self.assertEqual(math_resp.status_code, 200)
        math_items = math_resp.get_json()["data"]
        self.assertEqual(len(math_items), 1)
        self.assertEqual(math_items[0]["category"], "Mathematics")

        urdu_search = self.client.get("/api/templates?search=Urdu")
        self.assertEqual(urdu_search.status_code, 200)
        self.assertEqual(len(urdu_search.get_json()["data"]), 1)
        urdu_id = urdu_search.get_json()["data"][0]["id"]

        detail = self.client.get(f"/api/templates/{urdu_id}")
        self.assertEqual(detail.status_code, 200)
        detail_data = detail.get_json()["data"]
        self.assertEqual(detail_data["configuration"]["subject_options"]["urdu"]["direction"], "rtl")
        self.assertEqual(detail_data["current_version"], 1)

        missing = self.client.get("/api/templates/999999")
        self.assertEqual(missing.status_code, 404)

    def test_create_update_versioning_and_restore_custom_template(self) -> None:
        cfg = build_default_template_config(
            page={"margins": {"top": 15, "bottom": 15, "left": 15, "right": 15}},
            typography={"question_size": 12},
        )
        create_resp = self.client.post(
            "/api/templates",
            json={
                "name": "Alams Math Quiz Custom",
                "description": "Custom quiz layout",
                "category": "Mathematics",
                "examination_pattern_id": self.refs["pattern_id"],
                "class_id": self.refs["class_id"],
                "subject_id": self.refs["subject_id"],
                "configuration": cfg,
            },
        )
        self.assertEqual(create_resp.status_code, 201)
        created = create_resp.get_json()["data"]
        self.assertFalse(created["is_system"])
        self.assertTrue(created["is_active"])
        self.assertEqual(created["current_version"], 1)

        # Duplicate name conflict rejected
        dup_name_resp = self.client.post(
            "/api/templates",
            json={
                "name": "Alams Math Quiz Custom",
                "category": "Mathematics",
                "configuration": cfg,
            },
        )
        self.assertIn(dup_name_resp.status_code, (400, 409))

        # Invalid XSS/config rejected
        bad_cfg = build_default_template_config(footer={"custom_text": "<script>evil()</script>"})
        bad_resp = self.client.put(
            f"/api/templates/{created['id']}",
            json={
                "name": "Alams Math Quiz Custom",
                "category": "Mathematics",
                "configuration": bad_cfg,
            },
        )
        self.assertEqual(bad_resp.status_code, 400)

        # Valid edit increments version 1 -> 2 and preserves version 1
        cfg_v2 = build_default_template_config(
            page={"margins": {"top": 25, "bottom": 25, "left": 25, "right": 25}},
            typography={"question_size": 13},
        )
        upd_resp = self.client.put(
            f"/api/templates/{created['id']}",
            json={
                "name": "Alams Math Quiz Custom v2",
                "description": "Updated margins",
                "category": "Mathematics",
                "change_note": "Updated margins to 25mm",
                "configuration": cfg_v2,
            },
        )
        self.assertEqual(upd_resp.status_code, 200)
        updated = upd_resp.get_json()["data"]
        self.assertEqual(updated["current_version"], 2)
        self.assertEqual(updated["configuration"]["page"]["margins"]["top"], 25)

        vers_resp = self.client.get(f"/api/templates/{created['id']}/versions")
        self.assertEqual(vers_resp.status_code, 200)
        versions = vers_resp.get_json()["data"]
        self.assertEqual([v["version_number"] for v in versions], [2, 1])
        self.assertEqual(versions[1]["configuration"]["page"]["margins"]["top"], 15)
        self.assertEqual(versions[0]["change_note"], "Updated margins to 25mm")

        # Restore v1 creates immutable v3 without mutating v1 or v2
        restore_resp = self.client.post(f"/api/templates/{created['id']}/versions/1/restore")
        self.assertEqual(restore_resp.status_code, 200)
        restored = restore_resp.get_json()["data"]
        self.assertEqual(restored["current_version"], 3)
        self.assertEqual(restored["configuration"]["page"]["margins"]["top"], 15)

    def test_system_template_protection_and_duplication(self) -> None:
        sys_tpl = self.client.get("/api/templates?is_system=1").get_json()["data"][0]
        sys_id = sys_tpl["id"]

        # Overwrite and deletion MUST be blocked for system templates
        edit_sys = self.client.put(
            f"/api/templates/{sys_id}",
            json={"name": "Hacked Name", "category": sys_tpl["category"], "configuration": build_default_template_config()},
        )
        self.assertEqual(edit_sys.status_code, 403)

        del_sys = self.client.delete(f"/api/templates/{sys_id}")
        self.assertEqual(del_sys.status_code, 403)

        # Duplication creates independent custom template
        dup_resp = self.client.post(f"/api/templates/{sys_id}/duplicate", json={"name": "Custom Clone"})
        self.assertEqual(dup_resp.status_code, 201)
        cloned = dup_resp.get_json()["data"]
        self.assertFalse(cloned["is_system"])
        self.assertEqual(cloned["name"], "Custom Clone")
        self.assertEqual(cloned["current_version"], 1)

        # Activate / deactivate & delete unreferenced custom clone
        deact = self.client.post(f"/api/templates/{cloned['id']}/deactivate")
        self.assertEqual(deact.status_code, 200)
        self.assertFalse(deact.get_json()["data"]["is_active"])

        act = self.client.post(f"/api/templates/{cloned['id']}/activate")
        self.assertEqual(act.status_code, 200)
        self.assertTrue(act.get_json()["data"]["is_active"])

        del_custom = self.client.delete(f"/api/templates/{cloned['id']}")
        self.assertEqual(del_custom.status_code, 200)
        self.assertEqual(self.client.get(f"/api/templates/{cloned['id']}").status_code, 404)

    def test_referenced_template_deletion_protection_and_config_association(self) -> None:
        custom_resp = self.client.post(
            "/api/templates",
            json={
                "name": "Bound Custom Template",
                "category": "Mathematics",
                "configuration": build_default_template_config(),
            },
        )
        tpl_id = custom_resp.get_json()["data"]["id"]

        cfg_resp = self.client.post(
            "/api/paper-configurations",
            json={
                "title": "Math Paper With Template",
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
                "template_id": tpl_id,
            },
        )
        self.assertEqual(cfg_resp.status_code, 201)
        saved_cfg = cfg_resp.get_json()["data"]
        self.assertEqual(saved_cfg["template_id"], tpl_id)
        self.assertEqual(saved_cfg["template_version_number"], 1)

        # Referenced template cannot be deleted blindly
        del_blocked = self.client.delete(f"/api/templates/{tpl_id}")
        self.assertEqual(del_blocked.status_code, 409)

        # Deactivating prevents new association
        self.client.post(f"/api/templates/{tpl_id}/deactivate")
        cfg_resp_2 = self.client.patch(
            f"/api/paper-configurations/{saved_cfg['id']}/template",
            json={"template_id": tpl_id},
        )
        self.assertEqual(cfg_resp_2.status_code, 400)

        # Null clears association cleanly, allowing deletion afterward
        clear_resp = self.client.patch(
            f"/api/paper-configurations/{saved_cfg['id']}/template",
            json={"template_id": None},
        )
        self.assertEqual(clear_resp.status_code, 200)
        self.assertIsNone(clear_resp.get_json()["data"]["template_id"])

        del_ok = self.client.delete(f"/api/templates/{tpl_id}")
        self.assertEqual(del_ok.status_code, 200)


if __name__ == "__main__":
    unittest.main()
