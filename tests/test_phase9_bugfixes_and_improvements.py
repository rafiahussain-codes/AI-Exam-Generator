"""Phase 9 Bug Fixes & Improvements TDD tests (Stages B, C, D)."""

from __future__ import annotations

import json
import re
import shutil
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
from app.database import db_session
from app.services.paper_history_service import create_generated_paper_record
from tests.test_phase8_4_question_editor import _sample_editor_paper_and_key


class Task3SavedDraftViewTestCase(unittest.TestCase):
    """Task 3: Verify Saved Draft View button, Generate, and Delete without Edit/Duplicate."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(self.temp_dir.name)
        self.db_path = base / "database" / "test_stage_b.db"
        self.storage_dir = base / "storage"
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": self.db_path,
                "STORAGE_DIR": self.storage_dir,
                "VECTOR_STORE_DIR": base / "vector_store",
                "CHROMA_ANONYMIZED_TELEMETRY": False,
                "AUTO_INDEX_ON_UPLOAD": False,
                "ALLOWED_ORIGINS": ["*"],
            }
        )
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _seed_base_config(self) -> tuple[dict, dict, dict, dict, dict]:
        classes = self.client.get("/api/classes").get_json()["data"]
        c9 = next(c for c in classes if c["grade_level"] == 9)
        subs = self.client.get(f"/api/classes/{c9['id']}/subjects").get_json()["data"]
        sci = subs[0]
        phy = subs[1] if len(subs) > 1 else subs[0]
        currs = self.client.get("/api/curricula").get_json()["data"]
        pats = self.client.get("/api/examination-patterns").get_json()["data"]

        res = self.client.post(
            "/api/paper-configurations",
            json={
                "title": "Initial Draft Exam",
                "academic_session": "2026-2027",
                "class_id": c9["id"],
                "subject_id": sci["id"],
                "curriculum_id": currs[0]["id"],
                "pattern_id": pats[0]["id"],
                "total_marks": 50,
                "time_allowed_minutes": 90,
                "difficulty_level": "Mixed",
                "mcq_count": 10,
                "short_question_count": 10,
                "long_question_count": 2,
                "instructions": "Original instructions.",
                "custom_instructions": "Original custom prompt.",
                "target_a4_pages": 2,
            },
        )
        self.assertEqual(res.status_code, 201, res.get_json())
        return res.get_json()["data"], c9, sci, phy, currs[0]

    def test_put_paper_configuration_updates_in_place_and_preserves_generated_papers(self) -> None:
        cfg, c9, sci, phy, curr = self._seed_base_config()
        cfg_id = cfg["id"]
        pats = self.client.get("/api/examination-patterns").get_json()["data"]

        # Link an existing generated paper + revision to this configuration
        p, ak = _sample_editor_paper_and_key()
        with db_session(self.db_path) as conn:
            created = create_generated_paper_record(
                conn,
                title=p["examination_title"],
                configuration_id=cfg_id,
                class_id=c9["id"],
                subject_id=sci["id"],
                curriculum_id=curr["id"],
                total_marks=40,
                time_allowed=60,
                student_paper=p,
                answer_key=ak,
            )
            paper_id = int(created["id"])

        # Update configuration in-place via PUT
        upd = self.client.put(
            f"/api/paper-configurations/{cfg_id}",
            json={
                "title": "Updated Mid-Term Physics Exam",
                "academic_session": "2027-2028",
                "class_id": c9["id"],
                "subject_id": phy["id"],
                "curriculum_id": curr["id"],
                "pattern_id": pats[-1]["id"],
                "total_marks": 75,
                "time_allowed_minutes": 120,
                "difficulty_level": "Hard",
                "mcq_count": 15,
                "short_question_count": 15,
                "long_question_count": 3,
                "instructions": "Updated general instructions.",
                "custom_instructions": "Focus on numericals.",
                "target_a4_pages": 3,
            },
        )
        self.assertEqual(upd.status_code, 200, upd.get_json())
        updated = upd.get_json()["data"]
        self.assertEqual(updated["id"], cfg_id)
        self.assertEqual(updated["title"], "Updated Mid-Term Physics Exam")
        self.assertEqual(updated["academic_session"], "2027-2028")
        self.assertEqual(updated["subject_id"], phy["id"])
        self.assertEqual(updated["total_marks"], 75)
        self.assertEqual(updated["time_allowed_minutes"], 120)
        self.assertEqual(updated["difficulty_level"], "Hard")
        self.assertEqual(updated["mcq_count"], 15)
        self.assertEqual(updated["instructions"], "Updated general instructions.")
        self.assertEqual(updated["custom_instructions"], "Focus on numericals.")
        self.assertEqual(updated["target_a4_pages"], 3)

        # Confirm NO duplicate configuration was created
        listing = self.client.get("/api/paper-configurations").get_json()["data"]
        self.assertEqual(len(listing), 1)
        self.assertEqual(listing[0]["id"], cfg_id)

        # Confirm existing generated paper and its revision history remain intact
        paper_res = self.client.get(f"/api/papers/{paper_id}")
        self.assertEqual(paper_res.status_code, 200)
        self.assertEqual(paper_res.get_json()["data"]["configuration_id"], cfg_id)
        self.assertEqual(paper_res.get_json()["data"]["current_revision_number"], 1)

    def test_put_paper_configuration_not_found_and_validation_error(self) -> None:
        cfg, c9, sci, _, curr = self._seed_base_config()
        pats = self.client.get("/api/examination-patterns").get_json()["data"]

        missing = self.client.put(
            "/api/paper-configurations/999999",
            json={
                "title": "Missing",
                "academic_session": "2026-2027",
                "class_id": c9["id"],
                "subject_id": sci["id"],
                "curriculum_id": curr["id"],
                "pattern_id": pats[0]["id"],
                "total_marks": 50,
                "time_allowed_minutes": 90,
                "difficulty_level": "Mixed",
                "mcq_count": 5,
                "short_question_count": 5,
                "long_question_count": 1,
            },
        )
        self.assertEqual(missing.status_code, 404)

        invalid = self.client.put(
            f"/api/paper-configurations/{cfg['id']}",
            json={
                "title": "",
                "academic_session": "2026-2027",
                "class_id": c9["id"],
                "subject_id": sci["id"],
                "curriculum_id": curr["id"],
                "pattern_id": pats[0]["id"],
                "total_marks": 50,
                "time_allowed_minutes": 90,
                "difficulty_level": "Mixed",
                "mcq_count": 0,
                "short_question_count": 0,
                "long_question_count": 0,
            },
        )
        self.assertEqual(invalid.status_code, 400)

    def test_view_saved_draft_displays_complete_saved_fields_and_preserves_generate_delete(self) -> None:
        browser = shutil.which("msedge") or r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
        if not Path(browser).exists():
            self.skipTest("Microsoft Edge not installed")

        class QuietHandler(
            __import__("http.server").server.SimpleHTTPRequestHandler
        ):
            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                pass

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            base = Path(tmp_dir)
            tmp_front = base / "frontend"
            shutil.copytree(PROJECT_ROOT / "frontend", tmp_front)
            frontend_srv = ThreadingHTTPServer(
                ("127.0.0.1", 0),
                partial(QuietHandler, directory=str(tmp_front)),
            )
            front_port = frontend_srv.server_address[1]
            ui_app = create_app(
                {
                    "TESTING": True,
                    "DATABASE_PATH": base / "database" / "ui_task3.db",
                    "STORAGE_DIR": base / "storage",
                    "VECTOR_STORE_DIR": base / "vector_store",
                    "CHROMA_ANONYMIZED_TELEMETRY": False,
                    "AUTO_INDEX_ON_UPLOAD": False,
                    "CORS_ALLOWED_ORIGINS": [f"http://127.0.0.1:{front_port}"],
                }
            )
            ui_client = ui_app.test_client()
            classes = ui_client.get("/api/classes").get_json()["data"]
            c9 = next(c for c in classes if c["grade_level"] == 9)
            subs = ui_client.get(f"/api/classes/{c9['id']}/subjects").get_json()["data"]
            currs = ui_client.get("/api/curricula").get_json()["data"]
            pats = ui_client.get("/api/examination-patterns").get_json()["data"]
            tpls = ui_client.get("/api/templates?is_active=1").get_json()["data"]
            tpl_id = tpls[0]["id"] if tpls else None

            # Create 2 saved drafts (one with marks + template + target A4 pages, one unmarked)
            res1 = ui_client.post(
                "/api/paper-configurations",
                json={
                    "title": "Saved Draft Alpha",
                    "academic_session": "2026-2027",
                    "class_id": c9["id"],
                    "subject_id": subs[0]["id"],
                    "curriculum_id": currs[0]["id"],
                    "pattern_id": pats[0]["id"],
                    "total_marks": 50,
                    "time_allowed_minutes": 90,
                    "difficulty_level": "Mixed",
                    "mcq_count": 10,
                    "short_question_count": 10,
                    "long_question_count": 2,
                    "instructions": "Attempt all sections cleanly.",
                    "custom_instructions": "Include conceptual questions.",
                    "template_id": tpl_id,
                    "target_a4_pages": 2,
                },
            )
            self.assertEqual(res1.status_code, 201, res1.get_json())
            res2 = ui_client.post(
                "/api/paper-configurations",
                json={
                    "title": "Saved Draft Beta Unmarked",
                    "academic_session": "2026-2027",
                    "class_id": c9["id"],
                    "subject_id": subs[0]["id"],
                    "curriculum_id": currs[0]["id"],
                    "pattern_id": pats[0]["id"],
                    "total_marks": None,
                    "time_allowed_minutes": 45,
                    "difficulty_level": "Easy",
                    "mcq_count": 5,
                    "short_question_count": 3,
                    "long_question_count": 0,
                    "instructions": "Practice sheet.",
                    "custom_instructions": "Unmarked practice.",
                    "template_id": None,
                    "target_a4_pages": None,
                },
            )
            self.assertEqual(res2.status_code, 201, res2.get_json())

            backend_srv = make_server("127.0.0.1", 0, ui_app)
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
                "</script>"
            )
            scenario_js = """
            await __waitFor(()=>document.querySelectorAll('#configs-table-body tr').length===2, '2 saved rows');
            const firstRowButtons = Array.from(document.querySelectorAll('#configs-table-body tr:first-child button')).map(b=>b.textContent.trim());

            const viewBtns = Array.from(document.querySelectorAll('#configs-table-body .js-row-view-btn'));
            viewBtns[1].click();
            await __waitFor(()=>!document.getElementById('config-detail-panel').hidden && document.getElementById('detail-title').textContent.includes('Saved Draft Alpha'), 'Alpha detail');
            const alphaText = document.getElementById('detail-grid').textContent;

            viewBtns[0].click();
            await __waitFor(()=>document.getElementById('detail-title').textContent.includes('Saved Draft Beta Unmarked'), 'Beta detail');
            const betaText = document.getElementById('detail-grid').textContent;
            const tplValAfterBeta = document.getElementById('gen-template-select').value;

            window.__probeResult = {
              errors: window.__probeErrors,
              firstRowButtons,
              alphaText,
              betaText,
              tplValAfterBeta,
            };
            """
            probe_foot = (
                "<pre id='__probe_report'></pre><script>"
                "async function __waitFor(fn,label='condition',timeoutMs=7000){"
                "const t0=Date.now();"
                "while(Date.now()-t0<timeoutMs){try{const v=fn();if(v)return v;}catch(e){}await new Promise(r=>setTimeout(r,80));}"
                "throw new Error('Timeout waiting for '+label);"
                "}"
                "window.addEventListener('DOMContentLoaded',async()=>{"
                "const btn=document.querySelector('button[data-view=\"generator\"]');if(btn)btn.click();"
                "try{" + scenario_js + "}catch(err){window.__probeResult={errors:[...window.__probeErrors,'SCENARIO:'+String(err)]};}"
                "document.getElementById('__probe_report').textContent=JSON.stringify(window.__probeResult||{errors:window.__probeErrors});"
                "});</script>"
            )
            raw_index = (tmp_front / "index.html").read_text(encoding="utf-8")
            patched = raw_index.replace("</head>", probe_head + "</head>", 1).replace("</body>", probe_foot + "</body>", 1)
            (tmp_front / "_harness_task3.html").write_text(patched, encoding="utf-8")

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
                        "--window-size=1440,900",
                        f"--user-data-dir={base / 'edge_profile'}",
                        "--virtual-time-budget=10000",
                        "--dump-dom",
                        f"http://127.0.0.1:{front_port}/_harness_task3.html",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=35,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                m = re.search(r'<pre id="__probe_report"[^>]*>(.*?)</pre>', proc.stdout, re.S)
                self.assertIsNotNone(m)
                rep = json.loads(m.group(1))
                self.assertEqual(rep["errors"], [], rep)
                self.assertEqual(rep["firstRowButtons"], ["Generate", "View", "Delete"])
                for expected in ("Saved Draft Alpha", "2026-2027", "50", "90 minutes", "10 MCQs, 10 Short, 2 Long", "Include conceptual questions.", "Target 2 page(s)", "Selected Chapters"):
                    self.assertIn(expected, rep["alphaText"])
                for expected in ("Saved Draft Beta Unmarked", "Unmarked (Optional)", "45 minutes", "Unmarked practice.", "Automatic Pagination"):
                    self.assertIn(expected, rep["betaText"])
                self.assertEqual(rep["tplValAfterBeta"], "")
            finally:
                backend_srv.shutdown()
                backend_srv.server_close()
                frontend_srv.shutdown()
                frontend_srv.server_close()

        # Verify Delete still works cleanly and missing ID returns 404
        missing_get = self.client.get("/api/paper-configurations/999999")
        self.assertEqual(missing_get.status_code, 404)
        cfg, *_ = self._seed_base_config()
        del_res = self.client.delete(f"/api/paper-configurations/{cfg['id']}")
        self.assertEqual(del_res.status_code, 200)


class StageCOptionalMarksTestCase(unittest.TestCase):
    """Stage C: Optional Total Marks & Question Marks (Migration 011, Services, Validation, Exports, UI)."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(self.temp_dir.name)
        self.db_path = base / "database" / "test_stage_c.db"
        self.storage_dir = base / "storage"
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": self.db_path,
                "STORAGE_DIR": self.storage_dir,
                "VECTOR_STORE_DIR": base / "vector_store",
                "CHROMA_ANONYMIZED_TELEMETRY": False,
                "AUTO_INDEX_ON_UPLOAD": False,
            }
        )
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_migration_011_on_temporary_copy_of_live_database(self) -> None:
        import sqlite3
        from app.database import initialize_database
        from app.models.schemas import apply_migrations, get_schema_version

        live_db = PROJECT_ROOT / "database" / "examcraft.db"
        if not live_db.exists():
            self.skipTest("Live database/examcraft.db not present")

        tmp_db = Path(self.temp_dir.name) / "examcraft_copy.db"
        shutil.copy2(live_db, tmp_db)

        with sqlite3.connect(tmp_db) as before_conn:
            before_conn.row_factory = sqlite3.Row
            cfg_rows_before = before_conn.execute(
                "SELECT id, title, total_marks FROM paper_configurations ORDER BY id;"
            ).fetchall()
            gp_rows_before = before_conn.execute(
                "SELECT id, paper_uid, title, total_marks FROM generated_papers ORDER BY id;"
            ).fetchall()
            rev_count_before = before_conn.execute(
                "SELECT COUNT(*) FROM paper_revisions;"
            ).fetchone()[0]

        initialize_database(tmp_db)

        with db_session(tmp_db) as conn:
            version = get_schema_version(conn)
            self.assertGreaterEqual(version, 11)
            # Verify idempotency
            version_again = apply_migrations(conn)
            self.assertEqual(version_again, version)

            fk_violations = conn.execute("PRAGMA foreign_key_check;").fetchall()
            self.assertEqual(fk_violations, [])

            cfg_rows_after = conn.execute(
                "SELECT id, title, total_marks FROM paper_configurations ORDER BY id;"
            ).fetchall()
            gp_rows_after = conn.execute(
                "SELECT id, paper_uid, title, total_marks FROM generated_papers ORDER BY id;"
            ).fetchall()
            rev_count_after = conn.execute(
                "SELECT COUNT(*) FROM paper_revisions;"
            ).fetchone()[0]

            self.assertEqual([tuple(r) for r in cfg_rows_after], [tuple(r) for r in cfg_rows_before])
            self.assertEqual([tuple(r) for r in gp_rows_after], [tuple(r) for r in gp_rows_before])
            self.assertEqual(rev_count_after, rev_count_before)

            # Verify CHECK constraint rejects 0 but allows NULL
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    """
                    INSERT INTO paper_configurations (
                        title, academic_session, class_id, subject_id, curriculum_id, pattern_id,
                        total_marks, time_allowed_minutes, difficulty_level
                    ) VALUES ('Bad', '2026', 1, 1, 1, 1, 0, 60, 'Mixed');
                    """
                )

    def test_optional_marks_config_blueprint_validation_and_exports(self) -> None:
        from app.services.blueprint_service import build_examination_blueprint
        from app.services.paper_validation_service import acknowledge_paper_warnings, validate_paper_revision

        classes = self.client.get("/api/classes").get_json()["data"]
        c9 = next(c for c in classes if c["grade_level"] == 9)
        subs = self.client.get(f"/api/classes/{c9['id']}/subjects").get_json()["data"]
        currs = self.client.get("/api/curricula").get_json()["data"]
        pats = self.client.get("/api/examination-patterns").get_json()["data"]

        # 1. Saving config with omitted/null total_marks succeeds and stays None
        res = self.client.post(
            "/api/paper-configurations",
            json={
                "title": "Unmarked Practice Sheet",
                "academic_session": "2026-2027",
                "class_id": c9["id"],
                "subject_id": subs[0]["id"],
                "curriculum_id": currs[0]["id"],
                "pattern_id": pats[0]["id"],
                "total_marks": None,
                "time_allowed_minutes": 45,
                "difficulty_level": "Mixed",
                "mcq_count": 2,
                "short_question_count": 2,
                "long_question_count": 0,
            },
        )
        self.assertEqual(res.status_code, 201, res.get_json())
        cfg = res.get_json()["data"]
        self.assertIsNone(cfg["total_marks"])

        # 2. Zero or negative total_marks still fails with 400
        bad = self.client.post(
            "/api/paper-configurations",
            json={
                "title": "Zero Marks",
                "academic_session": "2026-2027",
                "class_id": c9["id"],
                "subject_id": subs[0]["id"],
                "curriculum_id": currs[0]["id"],
                "pattern_id": pats[0]["id"],
                "total_marks": 0,
                "time_allowed_minutes": 45,
                "difficulty_level": "Mixed",
                "mcq_count": 2,
                "short_question_count": 0,
                "long_question_count": 0,
            },
        )
        self.assertEqual(bad.status_code, 400)

        # 3. Blueprint with total_marks=None does not invent marks
        bp = build_examination_blueprint(cfg)
        self.assertIsNone(bp.total_marks)
        self.assertTrue(bp.marks_optional)

        # 4. Unmarked generated paper passes validation & exports without Total Marks
        p, ak = _sample_editor_paper_and_key()
        p["total_marks"] = None
        for sec in p.get("sections", []):
            sec["section_marks"] = None
        for q in p.get("questions", []):
            q["marks"] = None
            for sq in q.get("subquestions", []):
                sq["marks"] = None
        for entry in ak:
            entry["marks"] = None

        with db_session(self.db_path) as conn:
            created = create_generated_paper_record(
                conn,
                title="Unmarked Practice Sheet",
                configuration_id=cfg["id"],
                class_id=c9["id"],
                subject_id=subs[0]["id"],
                curriculum_id=currs[0]["id"],
                total_marks=None,
                time_allowed=45,
                student_paper=p,
                answer_key=ak,
            )
            pid = int(created["id"])
            rep = validate_paper_revision(conn, pid, revision_number=1, include_ai_review=False)
            err_codes = [i["rule_code"] for i in rep["issues"] if i["severity"] == "error"]
            self.assertEqual(err_codes, [], rep["issues"])
            warn_ids = [i["issue_id"] for i in rep["issues"] if i["severity"] == "warning"]
            acknowledge_paper_warnings(conn, pid, warn_ids, revision_number=1)

        # Export DOCX & PDF for unmarked paper via HTTP API
        exp_docx = self.client.post(
            f"/api/papers/{pid}/export",
            json={"revision_number": 1, "document_type": "student_paper", "format": "docx"},
        )
        self.assertEqual(exp_docx.status_code, 201, exp_docx.get_json())
        dl_docx = self.client.get(f"/api/papers/{pid}/exports/{exp_docx.get_json()['data']['export_uid']}/download")
        self.assertEqual(dl_docx.status_code, 200)
        import io as _io, docx as _docx
        doc_text = "\n".join(par.text for par in _docx.Document(_io.BytesIO(dl_docx.data)).paragraphs)
        self.assertNotIn("Total Marks:", doc_text)

        exp_pdf = self.client.post(
            f"/api/papers/{pid}/export",
            json={"revision_number": 1, "document_type": "student_paper", "format": "pdf"},
        )
        self.assertEqual(exp_pdf.status_code, 201, exp_pdf.get_json())
        dl_pdf = self.client.get(f"/api/papers/{pid}/exports/{exp_pdf.get_json()['data']['export_uid']}/download")
        self.assertEqual(dl_pdf.status_code, 200)
        import pymupdf
        with pymupdf.open(stream=dl_pdf.data, filetype="pdf") as pdf_doc:
            pdf_text = "\n".join(page.get_text() for page in pdf_doc)
        self.assertNotIn("Total Marks:", pdf_text)

        # 5. Strict validation STILL applies when total_marks IS provided
        p_marked, ak_marked = _sample_editor_paper_and_key()
        p_marked["total_marks"] = 99
        with db_session(self.db_path) as conn:
            created_m = create_generated_paper_record(
                conn,
                title="Strict Marked Paper",
                class_id=c9["id"],
                subject_id=subs[0]["id"],
                curriculum_id=currs[0]["id"],
                total_marks=99,
                time_allowed=60,
                student_paper=p_marked,
                answer_key=ak_marked,
            )
            rep_m = validate_paper_revision(
                conn, int(created_m["id"]), revision_number=1, include_ai_review=False
            )
            err_codes_m = [i["rule_code"] for i in rep_m["issues"] if i["severity"] == "error"]
            self.assertIn("TOTAL_MARKS_MISMATCH", err_codes_m)


class StageDPageWiseA4PreviewTestCase(unittest.TestCase):
    """Stage D: Headless Edge browser verification of realistic A4 page-wise preview."""

    def test_browser_a4_page_wise_preview_pagination_rtl_and_unmarked(self) -> None:
        browser = shutil.which("msedge") or r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
        if not Path(browser).exists():
            self.skipTest("Microsoft Edge not installed")

        class QuietHandler(
            __import__("http.server").server.SimpleHTTPRequestHandler
        ):
            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                pass

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            base = Path(tmp_dir)
            tmp_front = base / "frontend"
            shutil.copytree(PROJECT_ROOT / "frontend", tmp_front)
            frontend_srv = ThreadingHTTPServer(
                ("127.0.0.1", 0),
                partial(QuietHandler, directory=str(tmp_front)),
            )
            front_port = frontend_srv.server_address[1]

            # Build a dense 18-question paper that spans >= 2 physical A4 sheets
            long_qs = []
            for idx in range(1, 19):
                long_qs.append(
                    {
                        "question_id": f"Q{idx}",
                        "question_number": idx,
                        "section_id": "SEC-A" if idx <= 6 else "SEC-B",
                        "question_type": "mcq" if idx <= 6 else "long",
                        "question_text": (
                            f"Question {idx}: Explain the fundamental principles, mathematical derivation, "
                            "and practical real-world applications of this topic in detail. "
                            "Provide clear examples and verify boundary conditions."
                        ),
                        "marks": None,
                        "difficulty_level": "Medium",
                        "options": ["Option A", "Option B", "Option C", "Option D"] if idx <= 6 else None,
                        "correct_answer": None,
                        "subquestions": None,
                    }
                )
            dense_paper = {
                "examination_title": "Stage D Multi-Page A4 Preview Test",
                "class_name": "Class 9",
                "subject_name": "Physics",
                "curriculum": "PCTB",
                "examination_pattern": "School Examination",
                "total_marks": None,
                "time_allowed_minutes": 120,
                "general_instructions": "Attempt all questions neatly. Diagrams carry credit.",
                "sections": [
                    {
                        "section_id": "SEC-A",
                        "section_title": "Section A — Multiple Choice Questions",
                        "instructions": "Choose the correct option.",
                        "question_type": "mcq",
                        "section_marks": None,
                    },
                    {
                        "section_id": "SEC-B",
                        "section_title": "Section B — Detailed Questions",
                        "instructions": "Answer all detailed questions.",
                        "question_type": "long",
                        "section_marks": None,
                    },
                ],
                "questions": long_qs,
            }
            urdu_paper = {
                "examination_title": "جماعت نہم اردو پرچہ",
                "class_name": "Class 9",
                "subject_name": "Urdu",
                "curriculum": "PCTB",
                "examination_pattern": "School Examination",
                "total_marks": 50,
                "time_allowed_minutes": 90,
                "general_instructions": "تمام سوالات لازمی ہیں۔ Use neat handwriting.",
                "sections": [
                    {
                        "section_id": "SEC-U",
                        "section_title": "حصہ اول",
                        "instructions": "درج ذیل سوالات کے جوابات لکھیں۔",
                        "question_type": "short",
                        "section_marks": 50,
                    }
                ],
                "questions": [
                    {
                        "question_id": f"U{i}",
                        "question_number": i,
                        "section_id": "SEC-U",
                        "question_type": "short",
                        "question_text": f"سوال {i}: اردو ادب اور English grammar کے اصول بیان کریں۔",
                        "marks": 5,
                        "difficulty_level": "Medium",
                        "options": None,
                        "correct_answer": None,
                        "subquestions": None,
                    }
                    for i in range(1, 11)
                ],
            }

            test_html = f"""<!doctype html>
<html>
<head>
<meta charset="utf-8" />
<link rel="stylesheet" href="/css/styles.css" />
<link rel="stylesheet" href="/css/templates.css" />
<script>
window.__probeErrors=[];
window.addEventListener('error',(e)=>window.__probeErrors.push('ERR:'+e.message));
window.addEventListener('unhandledrejection',(e)=>window.__probeErrors.push('REJ:'+String(e.reason)));
</script>
</head>
<body>
<div id="multi-container"></div>
<div id="urdu-container"></div>
<pre id="__probe_report"></pre>
<script src="/js/paper_viewer.js"></script>
<script>
window.addEventListener('DOMContentLoaded', () => {{
  try {{
    const viewer = window.ExamCraftPaperViewer;
    const dense = {json.dumps(dense_paper)};
    const urdu = {json.dumps(urdu_paper)};

    const mc = document.getElementById('multi-container');
    viewer.applyTemplatePresentation(dense, null, {{school_name: 'Alams Schooling Pakistan'}}, null, mc, {{targetA4Pages: 2}});

    const sheets = Array.from(mc.querySelectorAll('.paper-sheet.a4-page-sheet'));
    const rects = sheets.map((s) => ({{
      w: Math.round(s.getBoundingClientRect().width),
      h: Math.round(s.getBoundingClientRect().height),
      pageNum: s.dataset.pageNumber,
      totalPages: s.dataset.totalPages,
      footer: (s.querySelector('.paper-footer-block') || {{}}).textContent || '',
      qCount: s.querySelectorAll('.question-card').length,
    }}));
    const barText = (mc.querySelector('.paper-pagination-bar') || {{}}).textContent || '';
    const multiText = mc.textContent || '';

    const uc = document.getElementById('urdu-container');
    viewer.applyTemplatePresentation(urdu, null, {{school_name: 'Alams Schooling Pakistan'}}, null, uc, {{isRtl: true}});
    const urduSheets = Array.from(uc.querySelectorAll('.paper-sheet.a4-page-sheet'));
    const urduDirs = urduSheets.map((s) => ({{
      dir: s.getAttribute('dir'),
      isRtl: s.classList.contains('is-rtl'),
    }}));

    document.getElementById('__probe_report').textContent = JSON.stringify({{
      errors: window.__probeErrors,
      sheetCount: sheets.length,
      rects,
      barText,
      hasTotalMarksLabel: multiText.includes('Total Marks'),
      totalRenderedQuestions: mc.querySelectorAll('.question-card').length,
      urduDirs,
    }});
  }} catch (err) {{
    document.getElementById('__probe_report').textContent = JSON.stringify({{errors: [...window.__probeErrors, String(err)]}});
  }}
}});
</script>
</body>
</html>"""
            (tmp_front / "_harness_stage_d.html").write_text(test_html, encoding="utf-8")

            t_front = threading.Thread(target=frontend_srv.serve_forever, daemon=True)
            t_front.start()
            try:
                proc = subprocess.run(
                    [
                        browser,
                        "--headless=new",
                        "--no-sandbox",
                        "--disable-gpu",
                        "--window-size=1440,900",
                        f"--user-data-dir={base / 'edge_profile'}",
                        "--virtual-time-budget=3000",
                        "--dump-dom",
                        f"http://127.0.0.1:{front_port}/_harness_stage_d.html",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                m = re.search(r'<pre id="__probe_report"[^>]*>(.*?)</pre>', proc.stdout, re.S)
                self.assertIsNotNone(m)
                rep = json.loads(m.group(1))
                self.assertEqual(rep["errors"], [], rep)
                self.assertGreaterEqual(rep["sheetCount"], 2, rep)
                self.assertEqual(rep["totalRenderedQuestions"], 18)
                self.assertFalse(rep["hasTotalMarksLabel"], "Unmarked paper must hide Total Marks")
                self.assertIn("A4 Page-Wise Preview:", rep["barText"])
                for idx, r in enumerate(rep["rects"], start=1):
                    self.assertGreaterEqual(r["w"], 780)
                    self.assertGreaterEqual(r["h"], 1100)
                    self.assertEqual(r["pageNum"], str(idx))
                    self.assertEqual(r["totalPages"], str(rep["sheetCount"]))
                    self.assertIn(f"Page {idx} of {rep['sheetCount']}", r["footer"])
                self.assertTrue(all(u["dir"] == "rtl" and u["isRtl"] for u in rep["urduDirs"]), rep["urduDirs"])
            finally:
                frontend_srv.shutdown()
                frontend_srv.server_close()


if __name__ == "__main__":
    unittest.main()
