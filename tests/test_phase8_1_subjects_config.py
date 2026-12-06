"""Phase 8.1 tests for centralized subject system, Migration 007, and class-subject admin APIs."""

from __future__ import annotations

import io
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

from werkzeug.serving import make_server

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app
from app.database import db_session, initialize_database
from app.models.schemas import get_schema_version, seed_reference_data
from app.services.template_schema import TEMPLATE_CATEGORIES


class Phase81SubjectSystemTestCase(unittest.TestCase):
    """Verify centralized subjects, Migration 007 safety, and class-subject admin configuration."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        base = Path(self.temp_dir.name)
        self.test_db_path = base / "database" / "test_phase8_1.db"
        self.storage_dir = base / "storage"
        self.vector_dir = base / "vector_store"
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": self.test_db_path,
                "STORAGE_DIR": self.storage_dir,
                "VECTOR_STORE_DIR": self.vector_dir,
                "CHROMA_ANONYMIZED_TELEMETRY": False,
                "AUTO_INDEX_ON_UPLOAD": False,
            }
        )
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_required_subjects_seeded_idempotently_and_no_unconfirmed_mappings(self) -> None:
        resp = self.client.get("/api/subjects")
        self.assertEqual(resp.status_code, 200)
        subjects = resp.get_json()["data"]
        names = {s["name"] for s in subjects}
        codes = {s["code"] for s in subjects}

        expected_names = {
            "English",
            "Urdu",
            "Islamiat",
            "Mathematics",
            "Waqfiyat-e-Aamma",
            "Science",
            "Social Studies",
            "Computer Science",
            "Other",
        }
        self.assertEqual(names, expected_names)
        self.assertEqual(
            codes,
            {"ENG", "URD", "ISL", "MATH", "WQA", "SCI", "SST", "CS", "OTHER"},
        )

        # RTL metadata defaults for Urdu & Islamiat; LTR for English/Math/Science/SST/CS
        by_code = {s["code"]: s for s in subjects}
        self.assertEqual(by_code["URD"]["text_direction"], "rtl")
        self.assertEqual(by_code["ISL"]["text_direction"], "rtl")
        self.assertEqual(by_code["ENG"]["text_direction"], "ltr")
        self.assertEqual(by_code["MATH"]["text_direction"], "ltr")
        self.assertEqual(by_code["SST"]["text_direction"], "ltr")
        self.assertEqual(by_code["CS"]["text_direction"], "ltr")

        # Template categories cover newly added subjects while preserving Phase 7 templates
        for cat in ("Islamiat", "Waqfiyat-e-Aamma", "Social Studies"):
            self.assertIn(cat, TEMPLATE_CATEGORIES)

        # Re-running initialize_database and seed_reference_data creates zero duplicates
        initialize_database(self.test_db_path)
        with db_session(self.test_db_path) as conn:
            seed_reference_data(conn)
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM subjects;").fetchone()[0], 9
            )
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM subject_configurations;").fetchone()[0], 9
            )
            # Only confirmed Class 9 -> Mathematics row should exist initially
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM class_subjects WHERE is_active = 1;").fetchone()[0],
                1,
            )

    def test_migration_007_on_copy_of_existing_database_if_present(self) -> None:
        live_db = PROJECT_ROOT / "database" / "examcraft.db"
        if not live_db.exists():
            self.skipTest("Working database/examcraft.db not present in test workspace.")

        copy_db = Path(self.temp_dir.name) / "examcraft_copy.db"
        shutil.copy2(live_db, copy_db)

        conn_before = sqlite3.connect(copy_db)
        before_counts = {
            tbl: conn_before.execute(f"SELECT COUNT(*) FROM {tbl};").fetchone()[0]
            for tbl in (
                "paper_configurations",
                "documents",
                "document_chapters",
                "paper_templates",
                "class_subjects",
            )
        }
        conn_before.close()

        initialize_database(copy_db)
        initialize_database(copy_db)

        conn_after = sqlite3.connect(copy_db)
        conn_after.row_factory = sqlite3.Row
        self.assertGreaterEqual(get_schema_version(conn_after), 7)
        for tbl, count in before_counts.items():
            self.assertEqual(
                conn_after.execute(f"SELECT COUNT(*) FROM {tbl};").fetchone()[0],
                count,
                f"Existing rows modified in {tbl}",
            )
        self.assertEqual(conn_after.execute("SELECT COUNT(*) FROM subjects;").fetchone()[0], 9)
        self.assertEqual(
            conn_after.execute("SELECT COUNT(*) FROM subject_configurations;").fetchone()[0], 9
        )
        conn_after.close()

    def test_admin_class_subject_mapping_unlocks_documents_and_configs_and_preserves_fk(self) -> None:
        matrix_resp = self.client.get("/api/classes/subject-matrix")
        self.assertEqual(matrix_resp.status_code, 200)
        matrix = matrix_resp.get_json()["data"]
        class_1 = next(c for c in matrix["classes"] if c["grade_level"] == 1)
        class_5 = next(c for c in matrix["classes"] if c["grade_level"] == 5)
        self.assertEqual(class_1["assigned_subject_ids"], [])
        self.assertEqual(class_5["assigned_subject_ids"], [])
        # Suggested IDs are preview metadata only, never auto-saved
        self.assertGreater(len(class_1["suggested_subject_ids"]), 0)

        by_code = {s["code"]: s for s in matrix["subjects"]}
        wqa_id = by_code["WQA"]["id"]
        isl_id = by_code["ISL"]["id"]
        sst_id = by_code["SST"]["id"]
        eng_id = by_code["ENG"]["id"]
        curricula = self.client.get("/api/curricula").get_json()["data"]
        pctb_id = curricula[0]["id"]
        patterns = self.client.get("/api/examination-patterns").get_json()["data"]
        school_id = next(p["id"] for p in patterns if p["code"] == "SCHOOL")

        # Uploading for Class 1 Waqfiyat-e-Aamma must fail before admin confirmation
        blocked_upload = self.client.post(
            "/api/documents",
            data={
                "title": "Class 1 WQA Syllabus",
                "class_id": str(class_1["class_id"]),
                "subject_id": str(wqa_id),
                "curriculum_id": str(pctb_id),
                "document_type": "Syllabus",
                "file": (io.BytesIO(b"Chapter 1: Our Body"), "wqa_syllabus.txt"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(blocked_upload.status_code, 400)

        # Admin confirms English, Islamiat, Waqfiyat-e-Aamma for Class 1; Social Studies for Class 5
        put_c1 = self.client.put(
            f"/api/classes/{class_1['class_id']}/subjects",
            json={"subject_ids": [eng_id, isl_id, wqa_id]},
        )
        self.assertEqual(put_c1.status_code, 200)
        self.assertEqual(set(put_c1.get_json()["data"]["assigned_subject_ids"]), {eng_id, isl_id, wqa_id})

        put_c5 = self.client.put(
            f"/api/classes/{class_5['class_id']}/subjects",
            json={"subject_ids": [sst_id]},
        )
        self.assertEqual(put_c5.status_code, 200)

        # Verify GET /api/classes/<id>/subjects carries centralized metadata
        c1_subjects = self.client.get(f"/api/classes/{class_1['class_id']}/subjects").get_json()["data"]
        c1_by_code = {s["code"]: s for s in c1_subjects}
        self.assertEqual(set(c1_by_code.keys()), {"ENG", "ISL", "WQA"})
        self.assertEqual(c1_by_code["ISL"]["text_direction"], "rtl")

        # Document upload and paper configuration now succeed for Class 1 WQA
        ok_upload = self.client.post(
            "/api/documents",
            data={
                "title": "Class 1 WQA Syllabus",
                "class_id": str(class_1["class_id"]),
                "subject_id": str(wqa_id),
                "curriculum_id": str(pctb_id),
                "document_type": "Syllabus",
                "file": (io.BytesIO(b"Chapter 1: Manners and Cleanliness\nTopics: Hygiene"), "wqa_syllabus.txt"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(ok_upload.status_code, 201)
        doc_id = ok_upload.get_json()["data"]["id"]

        cfg_resp = self.client.post(
            "/api/paper-configurations",
            json={
                "class_id": class_1["class_id"],
                "subject_id": wqa_id,
                "curriculum_id": pctb_id,
                "pattern_id": school_id,
                "title": "Class 1 Waqfiyat-e-Aamma Term 1",
                "academic_session": "2026-2027",
                "total_marks": 25,
                "time_allowed_minutes": 60,
                "difficulty_level": "Easy",
                "mcq_count": 5,
                "short_question_count": 5,
                "long_question_count": 1,
            },
        )
        self.assertEqual(cfg_resp.status_code, 201)
        cfg_id = cfg_resp.get_json()["data"]["id"]

        # Deactivating WQA from Class 1 must succeed safely without breaking existing doc/config FK!
        remove_wqa = self.client.put(
            f"/api/classes/{class_1['class_id']}/subjects",
            json={"subject_ids": [eng_id, isl_id]},
        )
        self.assertEqual(remove_wqa.status_code, 200)

        doc_get = self.client.get(f"/api/documents/{doc_id}")
        self.assertEqual(doc_get.status_code, 200)
        cfg_get = self.client.get(f"/api/paper-configurations/{cfg_id}")
        self.assertEqual(cfg_get.status_code, 200)

        # Re-enabling WQA restores it without duplicates
        restore_wqa = self.client.put(
            f"/api/classes/{class_1['class_id']}/subjects",
            json={"subject_ids": [eng_id, isl_id, wqa_id]},
        )
        self.assertEqual(restore_wqa.status_code, 200)
        with db_session(self.test_db_path) as conn:
            row_cnt = conn.execute(
                "SELECT COUNT(*) FROM class_subjects WHERE class_id = ? AND subject_id = ?;",
                (class_1["class_id"], wqa_id),
            ).fetchone()[0]
            self.assertEqual(row_cnt, 1)

    def test_subject_configuration_patch_and_validation(self) -> None:
        wqa = next(
            s for s in self.client.get("/api/subjects").get_json()["data"] if s["code"] == "WQA"
        )
        patch_ok = self.client.patch(
            f"/api/subjects/{wqa['id']}",
            json={
                "display_name": "General Knowledge / Waqfiyat-e-Aamma",
                "default_language": "English",
                "text_direction": "ltr",
            },
        )
        self.assertEqual(patch_ok.status_code, 200)
        updated = patch_ok.get_json()["data"]
        self.assertEqual(updated["display_name"], "General Knowledge / Waqfiyat-e-Aamma")
        self.assertEqual(updated["default_language"], "English")
        self.assertEqual(updated["text_direction"], "ltr")

        bad_patch = self.client.patch(
            f"/api/subjects/{wqa['id']}",
            json={"text_direction": "diagonal", "display_name": ""},
        )
        self.assertEqual(bad_patch.status_code, 400)

    def test_browser_settings_subject_admin_unlocks_generator_subject(self) -> None:
        from tests.test_generator_initialization import (
            FRONTEND_DIR,
            _QuietStaticHandler,
            _find_headless_browser,
        )

        browser = _find_headless_browser()
        if browser is None:
            self.skipTest("Headless Edge/Chrome not available.")

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_path = Path(tmp)
            tmp_db = tmp_path / "database" / "test_browser_p81.db"
            tmp_front = tmp_path / "frontend"
            shutil.copytree(FRONTEND_DIR, tmp_front)

            frontend_srv = ThreadingHTTPServer(
                ("127.0.0.1", 0),
                partial(_QuietStaticHandler, directory=str(tmp_front)),
            )
            front_port = frontend_srv.server_address[1]
            app = create_app(
                {
                    "TESTING": True,
                    "DATABASE_PATH": tmp_db,
                    "STORAGE_DIR": tmp_path / "storage",
                    "VECTOR_STORE_DIR": tmp_path / "vector_store",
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

            scenario_js = (
                "<script>"
                "window.__probeErrors=[];"
                "window.addEventListener('error',(e)=>window.__probeErrors.push('ERR:'+e.message));"
                "window.addEventListener('unhandledrejection',(e)=>window.__probeErrors.push('REJ:'+String(e.reason)));"
                "</script>"
            )
            harness_js = (
                "<pre id='__probe_report'></pre><script>"
                "window.addEventListener('DOMContentLoaded',()=>{"
                "const sBtn=document.querySelector('button[data-view=\"settings\"]');if(sBtn)sBtn.click();"
                "setTimeout(()=>{"
                "const clsSel=document.getElementById('subject-admin-class-select');"
                "const c1=Array.from(clsSel.options).find(o=>o.textContent.includes('Class 1'));"
                "if(c1){clsSel.value=c1.value;clsSel.dispatchEvent(new Event('change'));}"
                "},600);"
                "setTimeout(()=>{"
                "const cards=Array.from(document.querySelectorAll('#subject-admin-checklist label'));"
                "cards.forEach((lbl)=>{if(lbl.textContent.includes('Islamiat')||lbl.textContent.includes('Waqfiyat-e-Aamma')){const cb=lbl.querySelector('input');if(cb&&!cb.checked)cb.click();}});"
                "const saveBtn=document.getElementById('subject-admin-save-class-btn');if(saveBtn)saveBtn.click();"
                "},1100);"
                "setTimeout(()=>{"
                "const gBtn=document.querySelector('button[data-view=\"generator\"]');if(gBtn)gBtn.click();"
                "},1700);"
                "setTimeout(()=>{"
                "const genCls=document.getElementById('config-class');"
                "const gc1=Array.from(genCls.options).find(o=>o.textContent.includes('Class 1'));"
                "if(gc1){genCls.value=gc1.value;genCls.dispatchEvent(new Event('change'));}"
                "},2300);"
                "setTimeout(()=>{"
                "const opts=Array.from((document.getElementById('config-subject')||{}).options||[]).map(o=>o.textContent);"
                "const rep={errors:window.__probeErrors,hasSubjectAdmin:Boolean(window.ExamCraftSubjectAdmin),subjectAlert:(document.getElementById('subject-admin-alert')||{}).textContent,genSubjects:opts};"
                "document.getElementById('__probe_report').textContent=JSON.stringify(rep);"
                "},3000);"
                "});</script>"
            )
            raw_index = (tmp_front / "index.html").read_text(encoding="utf-8")
            patched = raw_index.replace("</head>", scenario_js + "</head>", 1).replace("</body>", harness_js + "</body>", 1)
            (tmp_front / "_harness_p81.html").write_text(patched, encoding="utf-8")

            t_back = threading.Thread(target=backend_srv.serve_forever, daemon=True)
            t_front = threading.Thread(target=frontend_srv.serve_forever, daemon=True)
            t_back.start()
            t_front.start()
            try:
                proc = subprocess.run(
                    [
                        browser,
                        "--headless=new",
                        "--no-sandbox",
                        "--disable-gpu",
                        "--virtual-time-budget=4500",
                        "--dump-dom",
                        f"http://127.0.0.1:{front_port}/_harness_p81.html",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                m = re.search(r'<pre id="__probe_report"[^>]*>(.*?)</pre>', proc.stdout, re.S)
                self.assertIsNotNone(m, "Browser harness did not emit probe report.")
                rep = json.loads(m.group(1))
                self.assertEqual(rep["errors"], [])
                self.assertTrue(rep["hasSubjectAdmin"])
                self.assertIn("Islamiat", rep["genSubjects"])
                self.assertIn("Waqfiyat-e-Aamma", rep["genSubjects"])
            finally:
                backend_srv.shutdown()
                backend_srv.server_close()
                frontend_srv.shutdown()
                frontend_srv.server_close()
