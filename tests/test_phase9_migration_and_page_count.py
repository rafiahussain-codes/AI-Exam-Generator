"""Phase 9 Stage 1 TDD tests for Migration 010 safety and A4 Page Count configuration/persistence."""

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
from app.database import db_session, get_db_connection
from app.models.schemas import (
    _migration_010_phase9_export_and_page_count,
    apply_migrations,
    get_schema_version,
)
from app.services.llm_service import BaseLLMProvider, LLMGenerationRequest, LLMGenerationResponse, LLMUsage
from app.services.paper_history_service import create_generated_paper_record, get_paper, get_paper_revision
from tests.test_phase8_4_question_editor import _sample_editor_paper_and_key


def _make_stub_exam_json(total_marks: int = 10, duration: int = 45) -> str:
    paper, ak = _sample_editor_paper_and_key()
    ak_map = {a["question_id"]: a["correct_answer"] for a in ak}
    questions = []
    for q in paper["questions"]:
        item = dict(q)
        item["correct_answer"] = ak_map[q["question_id"]]
        questions.append(item)
    payload = dict(paper)
    payload.update(
        {
            "subject_name": "Mathematics",
            "curriculum": "PCTB",
            "examination_pattern": "School",
            "examination_title": "Class 9 Math Test Paper",
            "total_marks": total_marks,
            "time_allowed_minutes": duration,
            "questions": questions,
        }
    )
    return json.dumps(payload)


class _StubPageCountProvider(BaseLLMProvider):
    provider_name = "gemini"

    def __init__(self, text: str) -> None:
        super().__init__(api_key="test-key", model="gemini-3.5-flash-lite")
        self.text = text

    def generate(self, request: LLMGenerationRequest) -> LLMGenerationResponse:
        return LLMGenerationResponse(
            text=self.text,
            provider=self.provider_name,
            model=self.model,
            attempts=1,
            parsed_json=json.loads(self.text),
            usage=LLMUsage(prompt_tokens=100, completion_tokens=200, total_tokens=300),
            finish_reason="STOP",
        )


class Phase9Migration010SafetyTestCase(unittest.TestCase):
    """Verify Migration 010 on a temporary copy of the real working database before live apply."""

    def test_migration_010_preserves_existing_records_fks_and_is_idempotent(self) -> None:
        live_db = PROJECT_ROOT / "database" / "examcraft.db"
        if not live_db.is_file():
            self.skipTest("Working database/examcraft.db not found.")

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            copy_db = Path(tmp) / "examcraft_copy.db"
            shutil.copy2(live_db, copy_db)

            conn = get_db_connection(copy_db)
            try:
                tables_to_check = (
                    "classes",
                    "subjects",
                    "curricula",
                    "examination_patterns",
                    "paper_configurations",
                    "documents",
                    "document_chunks",
                    "paper_templates",
                    "generated_papers",
                    "paper_revisions",
                )
                pre_counts = {
                    tbl: conn.execute(f"SELECT COUNT(*) AS c FROM {tbl};").fetchone()["c"]
                    for tbl in tables_to_check
                }
                pre_paper_ids = [
                    r["id"]
                    for r in conn.execute("SELECT id FROM generated_papers ORDER BY id ASC;").fetchall()
                ]
                pre_config_ids = [
                    r["id"]
                    for r in conn.execute("SELECT id FROM paper_configurations ORDER BY id ASC;").fetchall()
                ]

                version = apply_migrations(conn)
                self.assertGreaterEqual(version, 10)
                self.assertEqual(get_schema_version(conn), version)

                # Foreign key integrity & preserved data
                fk_violations = conn.execute("PRAGMA foreign_key_check;").fetchall()
                self.assertEqual(fk_violations, [])
                for tbl in tables_to_check:
                    post_c = conn.execute(f"SELECT COUNT(*) AS c FROM {tbl};").fetchone()["c"]
                    self.assertEqual(post_c, pre_counts[tbl], f"Row count mismatch on {tbl}")

                self.assertEqual(
                    [r["id"] for r in conn.execute("SELECT id FROM generated_papers ORDER BY id ASC;").fetchall()],
                    pre_paper_ids,
                )
                self.assertEqual(
                    [r["id"] for r in conn.execute("SELECT id FROM paper_configurations ORDER BY id ASC;").fetchall()],
                    pre_config_ids,
                )

                # Expected columns & tables exist
                pc_cols = {r["name"] for r in conn.execute("PRAGMA table_info(paper_configurations);").fetchall()}
                gp_cols = {r["name"] for r in conn.execute("PRAGMA table_info(generated_papers);").fetchall()}
                self.assertIn("target_a4_pages", pc_cols)
                self.assertIn("target_a4_pages", gp_cols)

                pe_table = conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='paper_exports';"
                ).fetchone()
                self.assertIsNotNone(pe_table)

                # Idempotency: calling migration function & apply_migrations again does not fail
                _migration_010_phase9_export_and_page_count(conn)
                self.assertEqual(apply_migrations(conn), version)

                # CHECK constraints reject invalid page counts (<1 or >6)
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(
                        "UPDATE paper_configurations SET target_a4_pages = 7 WHERE id = (SELECT MIN(id) FROM paper_configurations);"
                    )
                    if pre_counts["paper_configurations"] == 0:
                        conn.execute(
                            """
                            INSERT INTO paper_configurations (
                                title, academic_session, class_id, subject_id, curriculum_id, pattern_id,
                                total_marks, time_allowed_minutes, difficulty_level, target_a4_pages
                            ) VALUES ('Bad', '2026', 1, 1, 1, 1, 10, 30, 'Easy', 7);
                            """
                        )
            finally:
                conn.close()


class Phase9PageCountConfigAndPersistenceTestCase(unittest.TestCase):
    """Test target_a4_pages across configuration CRUD, paper generation, and revision history."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(self.temp_dir.name)
        self.db_path = base / "database" / "test_p9_stage1.db"
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": self.db_path,
                "STORAGE_DIR": base / "storage",
                "VECTOR_STORE_DIR": base / "vector_store",
                "CHROMA_ANONYMIZED_TELEMETRY": False,
                "AUTO_INDEX_ON_UPLOAD": False,
                "LLM_PROVIDER": "gemini",
                "LLM_API_KEY": "test-key",
                "LLM_MODEL": "gemini-3.5-flash-lite",
            }
        )
        self.client = self.app.test_client()
        classes = self.client.get("/api/classes").get_json()["data"]
        subs = self.client.get("/api/subjects").get_json()["data"]
        curs = self.client.get("/api/curricula").get_json()["data"]
        pats = self.client.get("/api/examination-patterns").get_json()["data"]
        self.c9_id = next(c["id"] for c in classes if c["grade_level"] == 9)
        self.math_id = next(s["id"] for s in subs if s["code"] == "MATH")
        self.cur_id = curs[0]["id"]
        self.pat_id = pats[0]["id"]

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _create_cfg(self, target_a4_pages=3) -> dict:
        payload = {
            "class_id": self.c9_id,
            "subject_id": self.math_id,
            "curriculum_id": self.cur_id,
            "pattern_id": self.pat_id,
            "title": "Class 9 Math A4 Page Count Test",
            "academic_session": "2026-2027",
            "total_marks": 10,
            "time_allowed_minutes": 45,
            "difficulty_level": "Mixed",
            "mcq_count": 2,
            "short_question_count": 2,
            "long_question_count": 0,
            "instructions": "Attempt all questions.",
            "target_a4_pages": target_a4_pages,
        }
        res = self.client.post("/api/paper-configurations", json=payload)
        return res

    def test_paper_configuration_validates_and_persists_target_a4_pages(self) -> None:
        # 1..6 and None (Automatic Pagination) succeed
        for valid_val in (1, 2, 3, 6, None):
            res = self._create_cfg(valid_val)
            self.assertEqual(res.status_code, 201, res.get_json())
            cfg = res.get_json()["data"]
            self.assertEqual(cfg["target_a4_pages"], valid_val)
            fetched = self.client.get(f"/api/paper-configurations/{cfg['id']}").get_json()["data"]
            self.assertEqual(fetched["target_a4_pages"], valid_val)

        # Invalid values fail with 400
        for bad_val in (0, 7, -2, "3", True):
            res = self._create_cfg(bad_val)
            self.assertEqual(res.status_code, 400, f"Expected 400 for target_a4_pages={bad_val!r}")

    def test_generation_and_paper_revisions_preserve_and_restore_target_a4_pages(self) -> None:
        from tests.test_phase6_6_paper_generation_api import _FakeSentenceTransformer, _StubCollection

        cfg = self._create_cfg(target_a4_pages=3).get_json()["data"]
        stub = _StubPageCountProvider(_make_stub_exam_json(total_marks=10, duration=45))
        stub_col = _StubCollection(
            [
                {
                    "id": "doc1_chunk_0",
                    "document": "Unit 1 Algebra: linear and quadratic equations.",
                    "metadata": {
                        "document_id": 1,
                        "chunk_id": "doc1_chunk_0",
                        "chunk_index": 0,
                        "document_role": "syllabus_source",
                        "document_type": "Official Syllabus",
                        "original_filename": "math_9_syllabus.pdf",
                        "class_id": self.c9_id,
                        "class_name": "Class 9",
                        "subject_id": self.math_id,
                        "subject_name": "Mathematics",
                        "curriculum_id": self.cur_id,
                        "curriculum_code": "PCTB",
                        "chapter": "Cell Biology",
                        "topic": "Algebra",
                    },
                    "distance": 0.12,
                }
            ]
        )
        fake_emb = _FakeSentenceTransformer()

        with (
            patch("app.services.paper_generation_api_service.get_llm_provider_from_config", return_value=stub),
            patch("app.services.retrieval_service.get_chroma_client", return_value=object()),
            patch("app.services.retrieval_service.get_or_create_collection", return_value=stub_col),
            patch("app.services.embedding_service._default_model_loader", return_value=fake_emb),
        ):
            gen_res = self.client.post(
                "/api/exams/generate",
                json={
                    "config_id": cfg["id"],
                    "allow_supplementary_only": True,
                    "overrides": {"section_marks": {"mcq_marks": 1, "short_marks": 4}},
                },
            )
        self.assertEqual(gen_res.status_code, 200, gen_res.get_json())
        paper_id = gen_res.get_json()["data"]["paper_id"]

        loaded = self.client.get(f"/api/papers/{paper_id}").get_json()["data"]
        self.assertEqual(loaded["target_a4_pages"], 3)
        self.assertEqual(loaded["paper"]["target_a4_pages"], 3)

        # Update to 2 A4 pages via structure endpoint -> Rev 2
        upd2 = self.client.patch(
            f"/api/papers/{paper_id}/structure",
            json={"expected_revision_number": 1, "target_a4_pages": 2},
        )
        self.assertEqual(upd2.status_code, 200, upd2.get_json())
        d2 = upd2.get_json()["data"]
        self.assertEqual(d2["target_a4_pages"], 2)
        self.assertEqual(d2["paper"]["target_a4_pages"], 2)

        # Update to Automatic Pagination (None) -> Rev 3
        upd3 = self.client.patch(
            f"/api/papers/{paper_id}/structure",
            json={"expected_revision_number": 2, "target_a4_pages": None},
        )
        self.assertEqual(upd3.status_code, 200, upd3.get_json())
        d3 = upd3.get_json()["data"]
        self.assertIsNone(d3["target_a4_pages"])

        # Restore Rev 2 -> Rev 4 must restore target_a4_pages = 2
        rest = self.client.post(f"/api/papers/{paper_id}/restore/2")
        self.assertEqual(rest.status_code, 201, rest.get_json())
        d4 = rest.get_json()["data"]
        self.assertEqual(d4["target_a4_pages"], 2)
        self.assertEqual(d4["paper"]["target_a4_pages"], 2)

        # Invalid target_a4_pages on PATCH /structure returns 400
        bad = self.client.patch(
            f"/api/papers/{paper_id}/structure",
            json={"expected_revision_number": 4, "target_a4_pages": 8},
        )
        self.assertEqual(bad.status_code, 400)

        # Historical Rev 1 remains 3
        with db_session(self.db_path) as conn:
            rev1 = get_paper_revision(conn, paper_id, 1)
            self.assertEqual(rev1["paper"]["target_a4_pages"], 3)


class Phase9PageCountUiIntegrationTestCase(unittest.TestCase):
    """Browser integration test verifying Number of A4 Pages in Generator and Paper Editor UI."""

    def test_browser_a4_page_count_selector_in_generator_and_editor_persistence(self) -> None:
        from tests.test_generator_initialization import (
            FRONTEND_DIR,
            _QuietStaticHandler,
            _find_headless_browser,
        )

        browser = _find_headless_browser()
        if not browser:
            self.skipTest("Headless Edge/Chrome not installed in test environment.")

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            base = Path(tmp_dir)
            tmp_front = base / "frontend"
            shutil.copytree(FRONTEND_DIR, tmp_front)
            handler = partial(_QuietStaticHandler, directory=str(tmp_front))
            frontend_srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
            front_port = frontend_srv.server_address[1]

            db_path = base / "database" / "test_p9_ui.db"
            app = create_app(
                {
                    "TESTING": True,
                    "DATABASE_PATH": db_path,
                    "STORAGE_DIR": base / "storage",
                    "VECTOR_STORE_DIR": base / "vector_store",
                    "CHROMA_ANONYMIZED_TELEMETRY": False,
                    "AUTO_INDEX_ON_UPLOAD": False,
                    "CORS_ALLOWED_ORIGINS": [f"http://127.0.0.1:{front_port}"],
                }
            )
            client = app.test_client()
            subs = client.get("/api/subjects").get_json()["data"]
            subj = next(s for s in subs if s["code"] == "MATH")
            classes = client.get("/api/classes").get_json()["data"]
            c9 = next(c for c in classes if c["grade_level"] == 9)
            paper, ak = _sample_editor_paper_and_key()
            paper["subject_name"] = subj["name"]
            paper["target_a4_pages"] = 3

            with db_session(db_path) as conn:
                created = create_generated_paper_record(
                    conn,
                    title=paper["examination_title"],
                    total_marks=paper["total_marks"],
                    time_allowed=paper["time_allowed_minutes"],
                    student_paper=paper,
                    answer_key=ak,
                    class_id=c9["id"],
                    subject_id=subj["id"],
                    target_a4_pages=3,
                )
                paper_id = int(created["id"])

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
                f"try{{window.localStorage.setItem('examcraft_last_saved_paper_id','{paper_id}');}}catch(e){{}}"
                "</script>"
            )
            probe_foot = (
                "<pre id='__probe_report'></pre><script>"
                "async function __waitFor(fn,timeoutMs=3500){"
                "const t0=Date.now();"
                "while(Date.now()-t0<timeoutMs){try{const v=fn();if(v)return v;}catch(e){}await new Promise(r=>setTimeout(r,80));}"
                "throw new Error('Timeout waiting for condition');"
                "}"
                "window.addEventListener('DOMContentLoaded',async()=>{"
                "try{"
                "const genSel=document.getElementById('config-target-a4-pages');"
                "const genOpts=Array.from(genSel.options).map(o=>({v:o.value,t:o.textContent.trim()}));"
                "const btn=document.querySelector('button[data-view=\"paper-editor\"]');if(btn)btn.click();"
                "await __waitFor(()=>document.querySelectorAll('#editor-questions-list .editor-q-item').length===4);"
                "const edSel=document.getElementById('edit-paper-a4-pages');"
                "const initialEdVal=edSel.value;"
                "edSel.value='2';"
                "document.getElementById('editor-save-details-btn').click();"
                "await __waitFor(()=>document.getElementById('editor-revision-badge').textContent==='Revision 2');"
                "edSel.value='';"
                "document.getElementById('editor-load-paper-btn').click();"
                "await __waitFor(()=>document.getElementById('edit-paper-a4-pages').value==='2');"
                "window.__probeResult={errors:window.__probeErrors,genOpts,initialEdVal,reopenedVal:document.getElementById('edit-paper-a4-pages').value};"
                "}catch(err){window.__probeResult={errors:[...window.__probeErrors,'SCENARIO:'+String(err)]};}"
                "document.getElementById('__probe_report').textContent=JSON.stringify(window.__probeResult);"
                "});</script>"
            )
            raw_index = (tmp_front / "index.html").read_text(encoding="utf-8")
            patched = raw_index.replace("</head>", probe_head + "</head>", 1).replace("</body>", probe_foot + "</body>", 1)
            (tmp_front / "_harness_p9_s1.html").write_text(patched, encoding="utf-8")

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
                        f"--user-data-dir={base / 'edge_profile'}",
                        "--virtual-time-budget=5500",
                        "--dump-dom",
                        f"http://127.0.0.1:{front_port}/_harness_p9_s1.html",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=35,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                m = re.search(r'<pre id="__probe_report"[^>]*>(.*?)</pre>', proc.stdout, re.S)
                self.assertIsNotNone(m)
                rep = json.loads(m.group(1))
                self.assertEqual(rep["errors"], [])
                self.assertEqual([o["v"] for o in rep["genOpts"]], ["", "1", "2", "3", "4", "5", "6"])
                self.assertEqual(rep["initialEdVal"], "3")
                self.assertEqual(rep["reopenedVal"], "2")
            finally:
                backend_srv.shutdown()
                backend_srv.server_close()
                frontend_srv.shutdown()
                frontend_srv.server_close()
