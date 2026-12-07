"""Phase 9 Stage 3 TDD tests for Export API endpoints, security, and Paper Editor Export UI."""

from __future__ import annotations

import copy
import io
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

import docx
import pymupdf
from werkzeug.serving import make_server

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app
from app.database import db_session
from app.services.paper_history_service import create_generated_paper_record, create_paper_revision
from app.services.paper_validation_service import acknowledge_paper_warnings, validate_paper_revision
from tests.test_phase8_4_question_editor import _sample_editor_paper_and_key
from tests.test_phase9_export_services import _make_dense_student_paper_and_key


def _extract_docx_bytes_text(raw: bytes) -> str:
    doc = docx.Document(io.BytesIO(raw))
    parts: list[str] = []
    for p in doc.paragraphs:
        if p.text:
            parts.append(p.text)
    for t in doc.tables:
        for row in t.rows:
            for cell in row.cells:
                if cell.text:
                    parts.append(cell.text)
    for sec in doc.sections:
        for p in sec.footer.paragraphs:
            if p.text:
                parts.append(p.text)
    return "\n".join(parts)


class Phase9Stage3ExportApiTestCase(unittest.TestCase):
    """Integration & security tests for Phase 9 Export HTTP endpoints."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(self.temp_dir.name)
        self.db_path = base / "database" / "test_p9_s3.db"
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

    def _seed_two_papers(self) -> tuple[int, int]:
        subs = self.client.get("/api/subjects").get_json()["data"]
        sci = next(s for s in subs if s["code"] == "SCI")
        urd = next(s for s in subs if s["code"] == "URD")
        classes = self.client.get("/api/classes").get_json()["data"]
        c9 = next(c for c in classes if c["grade_level"] == 9)

        p1, ak1 = _sample_editor_paper_and_key()
        p1["subject_name"] = sci["name"]
        p1["examination_title"] = "Rev1 Science Exam"
        for entry in ak1:
            if entry.get("question_type") != "mcq":
                entry["correct_answer"] = f"SECRET_AK_P1 :: {entry['correct_answer']}"

        p2, ak2 = _sample_editor_paper_and_key()
        p2["subject_name"] = urd["name"]
        p2["examination_title"] = "جماعت نہم اردو امتحان"
        p2["general_instructions"] = "تمام سوالات لازمی ہیں۔ Use black ink."
        p2["questions"][2]["question_text"] = "اردو عبارت اور English grammar کے بنیادی اصول واضح کریں۔"
        # Ensure all p2 questions have provenance so only warnings/no-errors if needed
        with db_session(self.db_path) as conn:
            c1 = create_generated_paper_record(
                conn,
                title=p1["examination_title"],
                total_marks=p1["total_marks"],
                time_allowed=p1["time_allowed_minutes"],
                student_paper=p1,
                answer_key=ak1,
                class_id=c9["id"],
                subject_id=sci["id"],
                target_a4_pages=2,
            )
            pid1 = int(c1["id"])
            rep1 = validate_paper_revision(conn, pid1, revision_number=1, include_ai_review=False)
            w1 = [i["issue_id"] for i in rep1["issues"] if i["severity"] == "warning"]
            acknowledge_paper_warnings(conn, pid1, w1, revision_number=1)

            # Create Rev 2 with a different title and leave Rev 2 unacknowledged initially
            p1_v2 = copy.deepcopy(p1)
            p1_v2["examination_title"] = "Rev2 Science Updated"
            create_paper_revision(
                conn,
                pid1,
                {
                    "paper": p1_v2,
                    "answer_key": ak1,
                    "change_source": "manual_edit",
                    "title": "Rev2 Science Updated",
                    "acknowledged_warning_ids": [],
                },
            )
            validate_paper_revision(conn, pid1, revision_number=2, include_ai_review=False)

            c2 = create_generated_paper_record(
                conn,
                title=p2["examination_title"],
                total_marks=p2["total_marks"],
                time_allowed=p2["time_allowed_minutes"],
                student_paper=p2,
                answer_key=ak2,
                class_id=c9["id"],
                subject_id=urd["id"],
            )
            pid2 = int(c2["id"])
            rep2 = validate_paper_revision(conn, pid2, revision_number=1, include_ai_review=False)
            w2 = [i["issue_id"] for i in rep2["issues"] if i["severity"] == "warning"]
            acknowledge_paper_warnings(conn, pid2, w2, revision_number=1)

        return pid1, pid2

    def test_preview_export_history_download_and_security_controls(self) -> None:
        pid1, pid2 = self._seed_two_papers()

        # 1) Preview on unready Rev 2 returns 200 with is_export_ready=False & summary
        prev_unready = self.client.post(
            f"/api/papers/{pid1}/export/preview",
            json={"revision_number": 2, "format": "pdf", "document_type": "student_paper"},
        )
        self.assertEqual(prev_unready.status_code, 200, prev_unready.get_json())
        pu_data = prev_unready.get_json()["data"]
        self.assertFalse(pu_data["is_export_ready"])
        self.assertGreater(pu_data["readiness"]["summary"]["unacknowledged_warnings"], 0)

        # Export on unready Rev 2 MUST be blocked (422)
        exp_blocked = self.client.post(
            f"/api/papers/{pid1}/export",
            json={"revision_number": 2, "format": "pdf", "document_type": "student_paper"},
        )
        self.assertEqual(exp_blocked.status_code, 422)

        # 2) Preview on ready Rev 1 PDF returns verified A4 page count & target achieved
        prev_ready = self.client.post(
            f"/api/papers/{pid1}/export/preview",
            json={"revision_number": 1, "format": "pdf", "document_type": "student_paper", "target_a4_pages": 2},
        )
        self.assertEqual(prev_ready.status_code, 200, prev_ready.get_json())
        pr_data = prev_ready.get_json()["data"]
        self.assertTrue(pr_data["is_export_ready"])
        self.assertEqual(pr_data["page_size"], "A4")
        self.assertEqual(pr_data["requested_a4_pages"], 2)
        self.assertTrue(pr_data["page_count_verified"])
        self.assertEqual(pr_data["actual_page_count"], 1)
        self.assertTrue(pr_data["pagination_target_achieved"])

        # 3) Export Student Paper DOCX & PDF for exact Rev 1 (must NOT export Rev 2 title!)
        exp_docx = self.client.post(
            f"/api/papers/{pid1}/export",
            json={"revision_number": 1, "format": "docx", "document_type": "student_paper"},
        )
        self.assertEqual(exp_docx.status_code, 201, exp_docx.get_json())
        docx_meta = exp_docx.get_json()["data"]
        self.assertFalse(docx_meta["page_count_verified"])
        self.assertIsNone(docx_meta["actual_page_count"])
        self.assertEqual(docx_meta["page_size"], "A4")
        self.assertIn(f"/api/papers/{pid1}/exports/{docx_meta['export_uid']}/download", docx_meta["download_url"])

        dl_docx = self.client.get(docx_meta["download_url"])
        self.assertEqual(dl_docx.status_code, 200)
        self.assertEqual(dl_docx.headers.get("X-Content-Type-Options"), "nosniff")
        docx_text = _extract_docx_bytes_text(dl_docx.data)
        self.assertIn("Rev1 Science Exam", docx_text)
        self.assertNotIn("Rev2 Science Updated", docx_text)
        self.assertNotIn("SECRET_AK_P1", docx_text)
        d_obj = docx.Document(io.BytesIO(dl_docx.data))
        self.assertAlmostEqual(d_obj.sections[0].page_width.mm, 210.0, delta=1.0)
        self.assertAlmostEqual(d_obj.sections[0].page_height.mm, 297.0, delta=1.0)

        exp_pdf = self.client.post(
            f"/api/papers/{pid1}/export",
            json={"revision_number": 1, "format": "pdf", "document_type": "student_paper"},
        )
        self.assertEqual(exp_pdf.status_code, 201, exp_pdf.get_json())
        pdf_meta = exp_pdf.get_json()["data"]
        self.assertTrue(pdf_meta["page_count_verified"])
        self.assertEqual(pdf_meta["actual_page_count"], 1)

        dl_pdf = self.client.get(pdf_meta["download_url"])
        self.assertEqual(dl_pdf.status_code, 200)
        with pymupdf.open(stream=dl_pdf.data, filetype="pdf") as pdoc:
            self.assertAlmostEqual(pdoc[0].rect.width, 595.0, delta=4.0)
            self.assertAlmostEqual(pdoc[0].rect.height, 842.0, delta=4.0)
            ptxt = "\n".join(p.get_text() for p in pdoc)
            self.assertIn("Rev1 Science Exam", ptxt)
            self.assertNotIn("Rev2 Science Updated", ptxt)
            self.assertNotIn("SECRET_AK_P1", ptxt)

        # 4) Separate Answer Key PDF & DOCX
        exp_ak = self.client.post(
            f"/api/papers/{pid1}/export",
            json={"revision_number": 1, "format": "pdf", "document_type": "answer_key"},
        )
        self.assertEqual(exp_ak.status_code, 201)
        dl_ak = self.client.get(exp_ak.get_json()["data"]["download_url"])
        self.assertEqual(dl_ak.status_code, 200)
        with pymupdf.open(stream=dl_ak.data, filetype="pdf") as adoc:
            atxt = "\n".join(p.get_text() for p in adoc)
            self.assertIn("SECRET_AK_P1", atxt)

        # 5) Export History lists all 3 without overwriting earlier exports
        hist = self.client.get(f"/api/papers/{pid1}/exports")
        self.assertEqual(hist.status_code, 200)
        self.assertEqual(len(hist.get_json()["data"]), 3)

        # 6) Security checks: cross-paper download, traversal UID, bad formats/types/revisions/JSON
        self.assertEqual(
            self.client.get(f"/api/papers/{pid2}/exports/{docx_meta['export_uid']}/download").status_code,
            404,
        )
        self.assertEqual(
            self.client.get(f"/api/papers/{pid1}/exports/..%2F..%2Fsecret/download").status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                f"/api/papers/{pid1}/export",
                json={"revision_number": 1, "format": "html", "document_type": "student_paper"},
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.post(
                f"/api/papers/{pid1}/export",
                json={"revision_number": 1, "format": "pdf", "document_type": "combined"},
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.post(
                f"/api/papers/{pid1}/export",
                json={"revision_number": 99, "format": "pdf", "document_type": "student_paper"},
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                f"/api/papers/{pid1}/export",
                data="not-json",
                content_type="text/plain",
            ).status_code,
            400,
        )

    def test_dense_paper_overflow_reports_target_not_achieved_via_api(self) -> None:
        subs = self.client.get("/api/subjects").get_json()["data"]
        sci = next(s for s in subs if s["code"] == "SCI")
        classes = self.client.get("/api/classes").get_json()["data"]
        c9 = next(c for c in classes if c["grade_level"] == 9)
        dense_p, dense_ak = _make_dense_student_paper_and_key(24)

        with db_session(self.db_path) as conn:
            created = create_generated_paper_record(
                conn,
                title=dense_p["examination_title"],
                total_marks=dense_p["total_marks"],
                time_allowed=dense_p["time_allowed_minutes"],
                student_paper=dense_p,
                answer_key=dense_ak,
                class_id=c9["id"],
                subject_id=sci["id"],
                target_a4_pages=1,
            )
            pid = int(created["id"])
            rep = validate_paper_revision(conn, pid, revision_number=1, include_ai_review=False)
            w = [i["issue_id"] for i in rep["issues"] if i["severity"] == "warning"]
            acknowledge_paper_warnings(conn, pid, w, revision_number=1)

        res = self.client.post(
            f"/api/papers/{pid}/export/preview",
            json={"revision_number": 1, "format": "pdf", "document_type": "student_paper"},
        )
        self.assertEqual(res.status_code, 200, res.get_json())
        d = res.get_json()["data"]
        self.assertEqual(d["requested_a4_pages"], 1)
        self.assertGreater(d["actual_page_count"], 1)
        self.assertFalse(d["pagination_target_achieved"])
        self.assertIn("requires more pages", d["pagination_warning"])


class Phase9Stage3BrowserExportUiTestCase(unittest.TestCase):
    """End-to-end headless Microsoft Edge tests for Paper Editor Export UI & History."""

    def _run_export_ui_scenario(
        self,
        *,
        subject_code: str,
        ready: bool,
        scenario_js: str,
        window_size: str = "1280,900",
    ) -> dict:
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

            db_path = base / "database" / "test_p9_s3_ui.db"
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
            subj = next(s for s in subs if s["code"] == subject_code)
            classes = client.get("/api/classes").get_json()["data"]
            c9 = next(c for c in classes if c["grade_level"] == 9)

            paper, ak = _sample_editor_paper_and_key()
            paper["subject_name"] = subj["name"]
            if subject_code == "URD":
                paper["examination_title"] = "جماعت نہم اردو امتحان"
                paper["general_instructions"] = "تمام سوالات لازمی ہیں۔ Use black ink."
                paper["questions"][2]["question_text"] = "اردو عبارت اور English grammar کے بنیادی اصول واضح کریں۔"
            else:
                paper["examination_title"] = "Class 9 Math Export Test"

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
                pid = int(created["id"])
                rep = validate_paper_revision(conn, pid, revision_number=1, include_ai_review=False)
                if ready:
                    w = [i["issue_id"] for i in rep["issues"] if i["severity"] == "warning"]
                    acknowledge_paper_warnings(conn, pid, w, revision_number=1)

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
                f"try{{window.localStorage.setItem('examcraft_last_saved_paper_id','{pid}');}}catch(e){{}}"
                "</script>"
            )
            probe_foot = (
                "<pre id='__probe_report'></pre><script>"
                "async function __waitFor(fn,timeoutMs=6000){"
                "const t0=Date.now();"
                "while(Date.now()-t0<timeoutMs){try{const v=fn();if(v)return v;}catch(e){}await new Promise(r=>setTimeout(r,80));}"
                "throw new Error('Timeout waiting for condition');"
                "}"
                "window.addEventListener('DOMContentLoaded',async()=>{"
                "const btn=document.querySelector('button[data-view=\"paper-editor\"]');if(btn)btn.click();"
                "try{"
                + scenario_js
                + "}catch(err){window.__probeResult={errors:[...window.__probeErrors,'SCENARIO:'+String(err)]};}"
                "document.getElementById('__probe_report').textContent=JSON.stringify(window.__probeResult||{errors:window.__probeErrors});"
                "});</script>"
            )
            raw_index = (tmp_front / "index.html").read_text(encoding="utf-8")
            patched = raw_index.replace("</head>", probe_head + "</head>", 1).replace("</body>", probe_foot + "</body>", 1)
            (tmp_front / "_harness_p9_s3.html").write_text(patched, encoding="utf-8")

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
                        f"--window-size={window_size}",
                        f"--user-data-dir={base / 'edge_profile'}",
                        "--virtual-time-budget=12000",
                        "--dump-dom",
                        f"http://127.0.0.1:{front_port}/_harness_p9_s3.html",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=50,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                m = re.search(r'<pre id="__probe_report"[^>]*>(.*?)</pre>', proc.stdout, re.S)
                self.assertIsNotNone(m)
                return json.loads(m.group(1))
            finally:
                backend_srv.shutdown()
                backend_srv.server_close()
                frontend_srv.shutdown()
                frontend_srv.server_close()

    def test_browser_export_tab_readiness_a4_pages_docx_pdf_and_history(self) -> None:
        scenario_js = """
        await __waitFor(()=>document.querySelectorAll('#editor-questions-list .editor-q-item').length===4);
        document.getElementById('editor-tab-export').click();
        await __waitFor(()=>document.getElementById('export-readiness-box').textContent.includes('Ready to Export'));

        const a4Sel=document.getElementById('export-target-a4-pages');
        const initialA4=a4Sel.value;
        a4Sel.value='2';
        a4Sel.dispatchEvent(new Event('change'));

        // Preview pagination (PDF)
        document.getElementById('export-format-select').value='pdf';
        document.getElementById('editor-export-preview-btn').click();
        await __waitFor(()=>document.getElementById('export-readiness-box').textContent.includes('Actual PDF pages: 1'));

        // Export Student Paper PDF
        document.getElementById('editor-export-run-btn').click();
        await __waitFor(()=>document.getElementById('editor-export-status').textContent.includes('Export Successful')
            && document.querySelectorAll('#editor-exports-body tr').length===1);

        // Export Answer Key DOCX
        document.getElementById('export-doc-type-select').value='answer_key';
        document.getElementById('export-format-select').value='docx';
        document.getElementById('editor-export-run-btn').click();
        await __waitFor(()=>document.querySelectorAll('#editor-exports-body tr').length===2);

        const historyText=document.getElementById('editor-exports-body').textContent;
        const readinessText=document.getElementById('export-readiness-box').textContent;
        const retainedEditA4=document.getElementById('edit-paper-a4-pages').value;

        window.__probeResult={
          errors:window.__probeErrors,
          initialA4,
          retainedEditA4,
          readinessText,
          historyRows:document.querySelectorAll('#editor-exports-body tr').length,
          historyText
        };
        """
        rep = self._run_export_ui_scenario(subject_code="MATH", ready=True, scenario_js=scenario_js)
        self.assertEqual(rep["errors"], [])
        self.assertEqual(rep["initialA4"], "3")
        self.assertEqual(rep["retainedEditA4"], "2")
        self.assertIn("Ready to Export", rep["readinessText"])
        self.assertEqual(rep["historyRows"], 2)
        self.assertIn("PDF", rep["historyText"])
        self.assertIn("DOCX", rep["historyText"])
        self.assertIn("Page count not verified", rep["historyText"])

    def test_browser_export_blocked_paper_and_urdu_mobile_responsive(self) -> None:
        # 1) Unready paper shows Warnings Requiring Acknowledgement and Export Failed
        blocked_js = """
        await __waitFor(()=>document.querySelectorAll('#editor-questions-list .editor-q-item').length===4);
        document.getElementById('editor-tab-export').click();
        await __waitFor(()=>document.getElementById('export-readiness-box').textContent.includes('Warnings Requiring Acknowledgement'));
        document.getElementById('editor-export-run-btn').click();
        await __waitFor(()=>document.getElementById('editor-export-status').textContent.includes('Export Failed'));
        window.__probeResult={
          errors:window.__probeErrors,
          readiness:document.getElementById('export-readiness-box').textContent,
          status:document.getElementById('editor-export-status').textContent
        };
        """
        rep_blk = self._run_export_ui_scenario(subject_code="SCI", ready=False, scenario_js=blocked_js)
        self.assertEqual(rep_blk["errors"], [])
        self.assertIn("Warnings Requiring Acknowledgement", rep_blk["readiness"])
        self.assertIn("Export Failed", rep_blk["status"])

        # 2) Urdu RTL paper on mobile viewport 390x844
        urdu_js = """
        await __waitFor(()=>document.querySelectorAll('#editor-questions-list .editor-q-item').length===4);
        document.getElementById('editor-tab-export').click();
        await __waitFor(()=>document.getElementById('export-readiness-box').textContent.includes('Ready to Export'));
        document.getElementById('editor-export-run-btn').click();
        await __waitFor(()=>document.querySelectorAll('#editor-exports-body tr').length===1);
        window.__probeResult={
          errors:window.__probeErrors,
          scrollW:document.documentElement.scrollWidth,
          innerW:window.innerWidth,
          historyRows:document.querySelectorAll('#editor-exports-body tr').length
        };
        """
        rep_urd = self._run_export_ui_scenario(
            subject_code="URD",
            ready=True,
            scenario_js=urdu_js,
            window_size="390,844",
        )
        self.assertEqual(rep_urd["errors"], [])
        self.assertEqual(rep_urd["historyRows"], 1)
        self.assertLessEqual(rep_urd["scrollW"], rep_urd["innerW"])
