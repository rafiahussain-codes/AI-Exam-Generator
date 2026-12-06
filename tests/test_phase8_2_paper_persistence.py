"""Phase 8.2 tests for permanent paper persistence, Migration 008, revision history, and APIs."""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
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
from app.models.schemas import get_schema_version
from app.services.exceptions import ValidationError
from app.services.paper_history_service import (
    create_generated_paper_record,
    create_paper_revision,
    get_paper,
    get_paper_revision,
    list_paper_revisions,
)
from tests.test_phase6_6_paper_generation_api import (
    _StubExamLLMProvider,
    _valid_exam_payload_json,
)


class Phase82PaperPersistenceTestCase(unittest.TestCase):
    """Verify Migration 008, atomic persistence, revision immutability, restore, and concurrency."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(self.temp_dir.name)
        self.test_db_path = base / "database" / "test_phase8_2.db"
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

    def _create_saved_config(self) -> tuple[int, dict[str, int]]:
        classes = self.client.get("/api/classes").get_json()["data"]
        c9 = next(c for c in classes if c["grade_level"] == 9)
        math = next(
            s
            for s in self.client.get(f"/api/classes/{c9['id']}/subjects").get_json()["data"]
            if s["code"] == "MATH"
        )
        pctb = self.client.get("/api/curricula").get_json()["data"][0]
        school = next(
            p
            for p in self.client.get("/api/examination-patterns").get_json()["data"]
            if p["code"] == "SCHOOL"
        )
        resp = self.client.post(
            "/api/paper-configurations",
            json={
                "class_id": c9["id"],
                "subject_id": math["id"],
                "curriculum_id": pctb["id"],
                "pattern_id": school["id"],
                "title": "Class 9 Mathematics Mid-Term",
                "academic_session": "2026-2027",
                "total_marks": 50,
                "time_allowed_minutes": 90,
                "difficulty_level": "Mixed",
                "mcq_count": 5,
                "short_question_count": 6,
                "long_question_count": 0,
                "instructions": "Attempt all questions.",
            },
        )
        self.assertEqual(resp.status_code, 201)
        return resp.get_json()["data"]["id"], {
            "class_id": c9["id"],
            "subject_id": math["id"],
            "curriculum_id": pctb["id"],
            "pattern_id": school["id"],
        }

    def test_migration_008_tables_fk_unique_constraints_and_db_copy(self) -> None:
        with db_session(self.test_db_path) as conn:
            self.assertGreaterEqual(get_schema_version(conn), 8)
            tables = {
                row["name"]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table';"
                ).fetchall()
            }
            self.assertIn("generated_papers", tables)
            self.assertIn("paper_revisions", tables)

            # FK check: paper_revisions referencing non-existent paper_id must fail
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    """
                    INSERT INTO paper_revisions (
                        paper_id, revision_number, change_source, change_note, paper_json, answer_key_json
                    )
                    VALUES (9999, 1, 'ai_generation', 'bad', '{"questions": []}', '[]');
                    """
                )

        # Verify Migration 008 safely upgrades a copy of existing database/examcraft.db
        live_db = PROJECT_ROOT / "database" / "examcraft.db"
        if live_db.exists():
            copy_db = Path(self.temp_dir.name) / "examcraft_copy_008.db"
            shutil.copy2(live_db, copy_db)
            conn_pre = sqlite3.connect(copy_db)
            pre_counts = {
                tbl: conn_pre.execute(f"SELECT COUNT(*) FROM {tbl};").fetchone()[0]
                for tbl in ("paper_configurations", "documents", "paper_templates", "class_subjects")
            }
            conn_pre.close()

            initialize_database(copy_db)
            initialize_database(copy_db)

            conn_post = sqlite3.connect(copy_db)
            conn_post.row_factory = sqlite3.Row
            self.assertGreaterEqual(get_schema_version(conn_post), 8)
            for tbl, cnt in pre_counts.items():
                self.assertEqual(
                    conn_post.execute(f"SELECT COUNT(*) FROM {tbl};").fetchone()[0],
                    cnt,
                )
            conn_post.close()

    def test_generate_persists_paper_and_immutable_revision_1_and_skips_invalid(self) -> None:
        config_id, _refs = self._create_saved_config()
        valid_json = _valid_exam_payload_json()
        stub = _StubExamLLMProvider([valid_json])

        with patch(
            "app.services.paper_generation_api_service.get_llm_provider_from_config",
            return_value=stub,
        ):
            gen_resp = self.client.post(
                "/api/exams/generate",
                json={
                    "config_id": config_id,
                    "use_syllabus_retrieval": False,
                    "overrides": {"section_marks": {"mcq_marks": 4, "short_marks": 5}},
                },
            )
        self.assertEqual(gen_resp.status_code, 200)
        data = gen_resp.get_json()["data"]
        self.assertIn("paper_id", data)
        self.assertEqual(data["revision_number"], 1)
        self.assertEqual(data["paper_status"], "draft_review")
        self.assertFalse(data["is_export_ready"])
        paper_id = data["paper_id"]

        # Retrieve from GET /api/papers/<paper_id>
        fetch_resp = self.client.get(f"/api/papers/{paper_id}")
        self.assertEqual(fetch_resp.status_code, 200)
        saved = fetch_resp.get_json()["data"]
        self.assertEqual(saved["current_revision_number"], 1)
        self.assertEqual(saved["configuration_id"], config_id)
        self.assertEqual(len(saved["paper"]["questions"]), 11)
        self.assertTrue(
            all("correct_answer" not in q for q in saved["paper"]["questions"]),
            "Student paper must never store correct_answer.",
        )
        self.assertEqual(len(saved["answer_key"]), 11)

        # Failed generation must NOT create a generated_papers record
        bad_stub = _StubExamLLMProvider(["{not valid json", "{still broken", "{broken again"])
        with patch(
            "app.services.paper_generation_api_service.get_llm_provider_from_config",
            return_value=bad_stub,
        ):
            fail_resp = self.client.post(
                "/api/exams/generate",
                json={"config_id": config_id, "use_syllabus_retrieval": False, "max_validation_retries": 1},
            )
        self.assertEqual(fail_resp.status_code, 422)
        list_resp = self.client.get("/api/papers").get_json()
        self.assertEqual(len(list_resp["data"]), 1)

    def test_atomic_rollback_and_persistence_error_reporting(self) -> None:
        # 1. Invalid JSON / answer_key leakage triggers atomic rollback (0 rows left)
        with db_session(self.test_db_path) as conn:
            with self.assertRaises(ValidationError):
                create_generated_paper_record(
                    conn,
                    title="Leaked Paper",
                    total_marks=10,
                    time_allowed=30,
                    student_paper={"questions": [{"question_id": "Q1", "correct_answer": "4"}]},
                    answer_key=[],
                )
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM generated_papers;").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM paper_revisions;").fetchone()[0], 0)

            # Unique revision constraint check via direct SQL constraint failure inside _write_transaction
            with self.assertRaises(sqlite3.IntegrityError):
                created = create_generated_paper_record(
                    conn,
                    title="Valid Base",
                    total_marks=10,
                    time_allowed=30,
                    student_paper={"questions": [{"question_id": "Q1", "question_text": "1+1?"}]},
                    answer_key=[{"question_id": "Q1", "correct_answer": "2"}],
                )
                conn.execute(
                    """
                    INSERT INTO paper_revisions (
                        paper_id, revision_number, change_source, change_note, paper_json, answer_key_json
                    )
                    VALUES (?, 1, 'manual_edit', 'dup', '{"questions": []}', '[]');
                    """,
                    (created["id"],),
                )

        # 2. Failed DB persistence during /api/exams/generate returns clean 500 without leaking paths
        config_id, _ = self._create_saved_config()
        valid_json = _valid_exam_payload_json()
        stub = _StubExamLLMProvider([valid_json])
        with (
            patch(
                "app.services.paper_generation_api_service.get_llm_provider_from_config",
                return_value=stub,
            ),
            patch(
                "app.services.paper_generation_api_service.create_generated_paper_record",
                side_effect=sqlite3.OperationalError("simulated disk write failure at C:\\secret\\path.db"),
            ),
        ):
            resp = self.client.post(
                "/api/exams/generate",
                json={
                    "config_id": config_id,
                    "use_syllabus_retrieval": False,
                    "overrides": {"section_marks": {"mcq_marks": 4, "short_marks": 5}},
                },
            )
        self.assertEqual(resp.status_code, 500)
        body = resp.get_json()
        self.assertEqual(body["error"], "Paper Persistence Error")
        self.assertNotIn("secret", json.dumps(body).lower())

    def test_revision_history_restore_pagination_and_validation(self) -> None:
        config_id, refs = self._create_saved_config()
        valid_json = _valid_exam_payload_json()
        with patch(
            "app.services.paper_generation_api_service.get_llm_provider_from_config",
            return_value=_StubExamLLMProvider([valid_json]),
        ):
            gen = self.client.post(
                "/api/exams/generate",
                json={
                    "config_id": config_id,
                    "use_syllabus_retrieval": False,
                    "overrides": {"section_marks": {"mcq_marks": 4, "short_marks": 5}},
                },
            ).get_json()["data"]
        paper_id = gen["paper_id"]
        orig_first_q = gen["paper"]["questions"][0]["question_text"]

        # Create Revision 2 (manual_edit), ignoring spoofed revision_number / current_revision_number
        edited_paper = json.loads(json.dumps(gen["paper"]))
        edited_paper["questions"][0]["question_text"] = "Edited question text in rev 2"
        rev2_resp = self.client.post(
            f"/api/papers/{paper_id}/revisions",
            json={
                "paper": edited_paper,
                "answer_key": gen["answer_key"],
                "change_source": "manual_edit",
                "change_note": "Clarified Q1 phrasing",
                "revision_number": 999,
                "current_revision_number": 999,
                "status": "ready_for_export",
                "is_export_ready": True,
            },
        )
        self.assertEqual(rev2_resp.status_code, 201)
        rev2_data = rev2_resp.get_json()["data"]
        self.assertEqual(rev2_data["current_revision_number"], 2)
        # Phase 8.3 readiness guard: client cannot force ready_for_export when unacknowledged warnings exist
        self.assertEqual(rev2_data["status"], "draft_review")
        self.assertFalse(rev2_data["is_export_ready"])

        # Revision 1 must remain completely untouched
        rev1_get = self.client.get(f"/api/papers/{paper_id}/revisions/1")
        self.assertEqual(rev1_get.status_code, 200)
        self.assertEqual(
            rev1_get.get_json()["data"]["paper"]["questions"][0]["question_text"],
            orig_first_q,
        )

        # Reject invalid change_source='ai_generation' or leaked answer in student paper
        bad_source = self.client.post(
            f"/api/papers/{paper_id}/revisions",
            json={"paper": edited_paper, "change_source": "ai_generation"},
        )
        self.assertEqual(bad_source.status_code, 400)

        leaked_paper = json.loads(json.dumps(edited_paper))
        leaked_paper["questions"][0]["correct_answer"] = "secret"
        bad_leak = self.client.post(
            f"/api/papers/{paper_id}/revisions",
            json={"paper": leaked_paper, "change_source": "manual_edit"},
        )
        self.assertEqual(bad_leak.status_code, 400)

        # Restore Revision 1 -> creates Revision 3 with revision_restore without touching rev 1 or rev 2
        restore_resp = self.client.post(
            f"/api/papers/{paper_id}/restore/1",
            json={"change_note": "Reverting to AI original"},
        )
        self.assertEqual(restore_resp.status_code, 201)
        restored = restore_resp.get_json()["data"]
        self.assertEqual(restored["current_revision_number"], 3)
        self.assertEqual(restored["paper"]["questions"][0]["question_text"], orig_first_q)

        # List revisions ordered newest first (3, 2, 1)
        hist = self.client.get(f"/api/papers/{paper_id}/revisions").get_json()["data"]
        self.assertEqual([r["revision_number"] for r in hist], [3, 2, 1])
        self.assertEqual(
            [r["change_source"] for r in hist],
            ["revision_restore", "manual_edit", "ai_generation"],
        )

        # Pagination & filtering on GET /api/papers
        filtered = self.client.get(
            f"/api/papers?page=1&per_page=5&class_id={refs['class_id']}&subject_id={refs['subject_id']}&search=Mid-Term"
        )
        self.assertEqual(filtered.status_code, 200)
        fjson = filtered.get_json()
        self.assertEqual(len(fjson["data"]), 1)
        self.assertEqual(fjson["pagination"]["total"], 1)

        # Missing paper/revision return 404
        self.assertEqual(self.client.get("/api/papers/99999").status_code, 404)
        self.assertEqual(self.client.get(f"/api/papers/{paper_id}/revisions/99").status_code, 404)

    def test_concurrent_revision_creation_produces_unique_sequential_numbers(self) -> None:
        with db_session(self.test_db_path) as conn:
            created = create_generated_paper_record(
                conn,
                title="Concurrency Test Paper",
                total_marks=10,
                time_allowed=30,
                student_paper={"questions": [{"question_id": "Q1", "question_text": "Initial"}]},
                answer_key=[{"question_id": "Q1", "correct_answer": "Ans"}],
            )
            paper_id = created["id"]

        def worker(idx: int) -> int:
            conn = get_db_connection(self.test_db_path)
            try:
                res = create_paper_revision(
                    conn,
                    paper_id,
                    {
                        "paper": {"questions": [{"question_id": "Q1", "question_text": f"Edit {idx}"}]},
                        "change_source": "manual_edit",
                        "change_note": f"Concurrent edit {idx}",
                    },
                )
                return res["current_revision_number"]
            finally:
                conn.close()

        with ThreadPoolExecutor(max_workers=4) as pool:
            rev_numbers = list(pool.map(worker, range(6)))

        self.assertEqual(sorted(rev_numbers), [2, 3, 4, 5, 6, 7])
        with db_session(self.test_db_path) as conn:
            latest = get_paper(conn, paper_id)
            self.assertEqual(latest["current_revision_number"], 7)
            rev1 = get_paper_revision(conn, paper_id, 1)
            self.assertEqual(rev1["paper"]["questions"][0]["question_text"], "Initial")
            all_revs = list_paper_revisions(conn, paper_id)
            self.assertEqual([r["revision_number"] for r in all_revs], [7, 6, 5, 4, 3, 2, 1])

    def test_browser_reload_recovers_persisted_paper_by_saved_id(self) -> None:
        from tests.test_generator_initialization import (
            FRONTEND_DIR,
            _QuietStaticHandler,
            _find_headless_browser,
        )

        browser = _find_headless_browser()
        if browser is None:
            self.skipTest("Headless Edge/Chrome not available.")

        config_id, _ = self._create_saved_config()
        valid_json = _valid_exam_payload_json()
        with patch(
            "app.services.paper_generation_api_service.get_llm_provider_from_config",
            return_value=_StubExamLLMProvider([valid_json]),
        ):
            gen_data = self.client.post(
                "/api/exams/generate",
                json={
                    "config_id": config_id,
                    "use_syllabus_retrieval": False,
                    "overrides": {"section_marks": {"mcq_marks": 4, "short_marks": 5}},
                },
            ).get_json()["data"]
        saved_paper_id = gen_data["paper_id"]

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
                "DATABASE_PATH": self.test_db_path,
                "STORAGE_DIR": self.storage_dir,
                "VECTOR_STORE_DIR": self.vector_dir,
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

        probe_head = (
            "<script>"
            "window.__probeErrors=[];"
            "window.addEventListener('error',(e)=>window.__probeErrors.push('ERR:'+e.message));"
            "window.addEventListener('unhandledrejection',(e)=>window.__probeErrors.push('REJ:'+String(e.reason)));"
            f"try{{window.localStorage.setItem('examcraft_last_saved_paper_id','{saved_paper_id}');}}catch(e){{}}"
            "</script>"
        )
        probe_foot = (
            "<pre id='__probe_report'></pre><script>"
            "window.addEventListener('DOMContentLoaded',()=>{"
            "const gBtn=document.querySelector('button[data-view=\"generator\"]');if(gBtn)gBtn.click();"
            "setTimeout(()=>{"
            "const rep={"
            "errors:window.__probeErrors,"
            "outputHidden:(document.getElementById('paper-output-section')||{}).hidden,"
            "paperText:(document.getElementById('student-paper-container')||{}).textContent,"
            "statusText:(document.getElementById('generation-status-message')||{}).textContent"
            "};"
            "document.getElementById('__probe_report').textContent=JSON.stringify(rep);"
            "},1800);"
            "});</script>"
        )
        raw_index = (tmp_front / "index.html").read_text(encoding="utf-8")
        patched = raw_index.replace("</head>", probe_head + "</head>", 1).replace("</body>", probe_foot + "</body>", 1)
        (tmp_front / "_harness_p82.html").write_text(patched, encoding="utf-8")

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
                    "--virtual-time-budget=3500",
                    "--dump-dom",
                    f"http://127.0.0.1:{front_port}/_harness_p82.html",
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
            self.assertFalse(rep["outputHidden"])
            self.assertIn("Class 9 Mathematics Mid-Term", rep["paperText"])
            self.assertIn(f"Paper #{saved_paper_id}", rep["statusText"])
        finally:
            backend_srv.shutdown()
            backend_srv.server_close()
            frontend_srv.shutdown()
            frontend_srv.server_close()
