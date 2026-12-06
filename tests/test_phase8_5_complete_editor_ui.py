"""Phase 8.5 TDD backend, structure/compare API, and headless browser Paper Editor UI tests."""

from __future__ import annotations

import copy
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
from app.services.paper_history_service import compare_paper_revisions, create_generated_paper_record
from app.services.question_editor_service import (
    add_paper_question,
    delete_paper_question,
    edit_paper_question,
    update_paper_structure,
)
from tests.test_phase8_4_question_editor import _sample_editor_paper_and_key


class Phase85BackendStructureAndCompareTestCase(unittest.TestCase):
    """TDD tests for paper structure/reorder updates, revision diff by question_id, and subject metadata."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(self.temp_dir.name)
        self.db_path = base / "database" / "test_phase8_5.db"
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": self.db_path,
                "STORAGE_DIR": base / "storage",
                "VECTOR_STORE_DIR": base / "vector_store",
                "CHROMA_ANONYMIZED_TELEMETRY": False,
                "AUTO_INDEX_ON_UPLOAD": False,
            }
        )
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _seed_paper(self, subject_code: str = "SCI") -> int:
        subs = self.client.get("/api/subjects").get_json()["data"]
        subj = next(s for s in subs if s["code"] == subject_code)
        classes = self.client.get("/api/classes").get_json()["data"]
        c9 = next(c for c in classes if c["grade_level"] == 9)
        paper, ak = _sample_editor_paper_and_key()
        paper["subject_name"] = subj["name"]
        paper["examination_title"] = f"Class 9 {subj['name']} Mid-Term"
        paper["general_instructions"] = "Read all questions carefully before answering."
        with db_session(self.db_path) as conn:
            created = create_generated_paper_record(
                conn,
                title=paper["examination_title"],
                total_marks=paper["total_marks"],
                time_allowed=paper["time_allowed_minutes"],
                student_paper=paper,
                answer_key=ak,
                class_id=c9["id"],
                subject_id=subj["id"],
            )
            return int(created["id"])

    def test_get_paper_exposes_subject_config_and_structure_endpoint_reorders_cleanly(self) -> None:
        pid = self._seed_paper("URD")
        get_res = self.client.get(f"/api/papers/{pid}")
        self.assertEqual(get_res.status_code, 200)
        pdata = get_res.get_json()["data"]
        self.assertEqual(pdata["subject_config"]["code"], "URD")
        self.assertEqual(pdata["subject_config"]["text_direction"], "rtl")
        self.assertIn("mcq", pdata["subject_config"]["supported_question_types"])

        # Reorder sections (SEC-B, SEC-A) and questions (Q4, Q3, Q2, Q1), edit title & instructions
        struct_resp = self.client.patch(
            f"/api/papers/{pid}/structure",
            json={
                "expected_revision_number": 1,
                "title": "Class 9 Urdu Revised Paper",
                "general_instructions": "تمام سوالات کے جوابات خوشخط تحریر کریں۔",
                "section_order": ["SEC-B", "SEC-A"],
                "question_order": ["Q4", "Q3", "Q2", "Q1"],
                "sections_updates": {
                    "SEC-B": {"instructions": "کم از کم دو مختصر جوابات دیں۔"}
                },
            },
        )
        self.assertEqual(struct_resp.status_code, 200)
        updated = struct_resp.get_json()["data"]
        self.assertEqual(updated["current_revision_number"], 2)
        self.assertEqual(updated["title"], "Class 9 Urdu Revised Paper")
        self.assertEqual(updated["paper"]["examination_title"], "Class 9 Urdu Revised Paper")
        self.assertEqual(
            [s["section_id"] for s in updated["paper"]["sections"]], ["SEC-B", "SEC-A"]
        )
        self.assertEqual(
            [q["question_id"] for q in updated["paper"]["questions"]], ["Q4", "Q3", "Q2", "Q1"]
        )
        self.assertEqual(
            [q["question_number"] for q in updated["paper"]["questions"]], [1, 2, 3, 4]
        )
        # Preserve marks and keep answer_key aligned with new question_number
        q_marks = {q["question_id"]: q["marks"] for q in updated["paper"]["questions"]}
        self.assertEqual(q_marks, {"Q4": 4, "Q3": 4, "Q2": 1, "Q1": 1})
        ak_q4 = next(a for a in updated["answer_key"] if a["question_id"] == "Q4")
        self.assertEqual(ak_q4["question_number"], 1)

        # Reject missing/extra IDs in question_order -> 400
        bad_order = self.client.patch(
            f"/api/papers/{pid}/structure",
            json={"expected_revision_number": 2, "question_order": ["Q4", "Q3"]},
        )
        self.assertEqual(bad_order.status_code, 400)

        # Reject stale expected_revision_number -> 409
        stale = self.client.patch(
            f"/api/papers/{pid}/structure",
            json={"expected_revision_number": 1, "title": "Stale Title"},
        )
        self.assertEqual(stale.status_code, 409)

    def test_revision_comparison_tracks_added_deleted_modified_marks_and_answer_keys_by_qid(self) -> None:
        pid = self._seed_paper("MATH")
        with db_session(self.db_path) as conn:
            # Rev 2: Reorder Q2 before Q1 -> same QIDs, zero added/deleted!
            update_paper_structure(
                conn,
                pid,
                {
                    "expected_revision_number": 1,
                    "question_order": ["Q2", "Q1", "Q3", "Q4"],
                },
            )
            # Rev 3: Edit Q3 (marks 4 -> 6, text, answer key)
            edit_paper_question(
                conn,
                pid,
                "Q3",
                {
                    "expected_revision_number": 2,
                    "question_text": "Solve and derive photosynthesis chemical equation.",
                    "marks": 6,
                    "correct_answer": "6CO2 + 6H2O -> C6H12O6 + 6O2 (updated)",
                },
            )
            # Rev 4: Add new Q5 and Delete Q4 (Rev 4 & Rev 5)
            add_paper_question(
                conn,
                pid,
                {
                    "expected_revision_number": 3,
                    "section_id": "SEC-B",
                    "question_type": "short",
                    "question_text": "Added Q5 theorem check.",
                    "marks": 3,
                    "correct_answer": "Added Q5 answer.",
                },
            )
            delete_paper_question(conn, pid, "Q4", expected_revision_number=4)

        # Compare Rev 1 -> Rev 2 (pure reorder: 0 added, 0 deleted, Q1/Q2 renumbered cleanly)
        cmp_reorder = self.client.get(f"/api/papers/{pid}/revisions/compare?from=1&to=2")
        self.assertEqual(cmp_reorder.status_code, 200)
        re_data = cmp_reorder.get_json()["data"]
        self.assertEqual(re_data["added_questions"], [])
        self.assertEqual(re_data["deleted_questions"], [])
        self.assertEqual(re_data["changed_marks"], [])
        self.assertEqual(re_data["changed_answer_keys"], [])

        # Compare Rev 1 -> Rev 5 (contains added Q5, deleted Q4, modified Q3, changed marks Q3, changed AK Q3)
        cmp_full = self.client.get(f"/api/papers/{pid}/revisions/compare?from=1&to=5")
        self.assertEqual(cmp_full.status_code, 200)
        full = cmp_full.get_json()["data"]
        self.assertEqual([q["question_id"] for q in full["added_questions"]], ["Q5"])
        self.assertEqual([q["question_id"] for q in full["deleted_questions"]], ["Q4"])
        self.assertIn("Q3", [q["question_id"] for q in full["modified_questions"]])
        self.assertEqual([m["question_id"] for m in full["changed_marks"]], ["Q3"])
        self.assertEqual(full["changed_marks"][0]["from_marks"], 4)
        self.assertEqual(full["changed_marks"][0]["to_marks"], 6)
        self.assertIn("Q3", [a["question_id"] for a in full["changed_answer_keys"]])

        # Invalid compare parameters return 400/404 cleanly
        self.assertEqual(
            self.client.get(f"/api/papers/{pid}/revisions/compare?from=1&to=99").status_code,
            404,
        )
        self.assertEqual(
            self.client.get(f"/api/papers/{pid}/revisions/compare?from=abc&to=2").status_code,
            400,
        )


class Phase85BrowserEditorUiTestCase(unittest.TestCase):
    """End-to-end headless browser tests for Phase 8.5 Paper Editor UI."""

    def _run_editor_browser_scenario(
        self,
        *,
        subject_code: str,
        customize_paper_fn,
        scenario_js: str,
        window_size: str = "1280,900",
        virtual_time_ms: int = 9500,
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

            db_path = base / "database" / "test_p85_browser.db"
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
            customize_paper_fn(paper, ak, subj)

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
                "window.__confirmCalls=[];"
                "window.confirm=(msg)=>{window.__confirmCalls.push(String(msg));return true;};"
                "window.addEventListener('error',(e)=>window.__probeErrors.push('ERR:'+e.message));"
                "window.addEventListener('unhandledrejection',(e)=>window.__probeErrors.push('REJ:'+String(e.reason)));"
                f"try{{window.localStorage.setItem('examcraft_last_saved_paper_id','{paper_id}');}}catch(e){{}}"
                "</script>"
            )
            probe_foot = (
                "<pre id='__probe_report'></pre><script>"
                "async function __waitFor(fn,timeoutMs=4500){"
                "const t0=Date.now();"
                "while(Date.now()-t0<timeoutMs){try{const v=fn();if(v)return v;}catch(e){}await new Promise(r=>setTimeout(r,60));}"
                "throw new Error('Timeout waiting for condition');"
                "}"
                "window.addEventListener('DOMContentLoaded',async()=>{"
                "const btn=document.querySelector('button[data-view=\"paper-editor\"]');if(btn)btn.click();"
                "try{"
                + scenario_js
                + "}catch(err){window.__probeErrors.push('SCENARIO:'+String(err&&err.message?err.message:err));}"
                "document.getElementById('__probe_report').textContent=JSON.stringify(window.__probeResult||{errors:window.__probeErrors});"
                "});</script>"
            )

            raw_index = (tmp_front / "index.html").read_text(encoding="utf-8")
            patched = raw_index.replace("</head>", probe_head + "</head>", 1).replace("</body>", probe_foot + "</body>", 1)
            (tmp_front / "_harness_p85.html").write_text(patched, encoding="utf-8")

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
                        f"--virtual-time-budget={virtual_time_ms}",
                        "--dump-dom",
                        f"http://127.0.0.1:{front_port}/_harness_p85.html",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=35,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                m = re.search(r'<pre id="__probe_report"[^>]*>(.*?)</pre>', proc.stdout, re.S)
                self.assertIsNotNone(m, "Browser harness did not emit __probe_report")
                return json.loads(m.group(1))
            finally:
                backend_srv.shutdown()
                backend_srv.server_close()
                frontend_srv.shutdown()
                frontend_srv.server_close()

    def test_browser_complete_editor_types_subquestions_reorder_validation_jump_and_compare_restore(self) -> None:
        def setup_math(paper: dict, _ak: list[dict], _subj: dict) -> None:
            paper["examination_title"] = "Class 9 Mathematics Mid-Term"
            paper["general_instructions"] = "Attempt all sections neatly."
            # Trigger clickable Q4 validation warning by clearing Q4 source provenance
            paper["questions"][3]["source_document_id"] = None
            paper["questions"][3]["source_chunk_id"] = None
            paper["questions"][3]["source_reference"] = ""

        scenario_js = """
        await __waitFor(()=>document.querySelectorAll('#editor-questions-list .editor-q-item').length===4);
        const typeOpts=Array.from(document.getElementById('edit-q-type').options).map(o=>o.value);

        // 1) Save paper title & general instructions -> Revision 2
        document.getElementById('edit-paper-title-input').value='Class 9 Math Revised Title';
        document.getElementById('edit-paper-instructions-input').value='Show all working steps clearly.';
        document.getElementById('editor-save-details-btn').click();
        await __waitFor(()=>document.getElementById('editor-revision-badge').textContent==='Revision 2');

        // 2) Reorder Q4 upward -> Revision 3, check marks summary preserved
        const rows=Array.from(document.querySelectorAll('#editor-questions-list .editor-q-row-wrap'));
        const q4Row=rows.find(r=>r.textContent.includes('(Q4)'));
        const q4UpBtn=Array.from(q4Row.querySelectorAll('.editor-q-move-btns button')).find(b=>b.title==='Move Q4 up');
        q4UpBtn.click();
        await __waitFor(()=>document.getElementById('editor-revision-badge').textContent==='Revision 3');
        const marksAfterReorder=document.getElementById('editor-marks-summary').textContent;
        const orderAfterReorder=Array.from(document.querySelectorAll('#editor-questions-list .editor-q-item')).map(b=>b.textContent);

        // 3) Select Q3, add two subquestions (2+2=4 marks), edit question -> Revision 4
        const q3Item=Array.from(document.querySelectorAll('#editor-questions-list .editor-q-item')).find(b=>b.textContent.includes('(Q3)'));
        q3Item.click();
        await __waitFor(()=>document.getElementById('edit-q-text').value.includes('photosynthesis'));
        document.getElementById('edit-q-add-subq-btn').click();
        document.getElementById('edit-q-add-subq-btn').click();
        const subRows=document.querySelectorAll('#edit-q-subq-list .editor-subq-row');
        subRows[0].children[1].value='Part (a): State Pythagoras theorem.';
        subRows[0].children[2].value='2';
        subRows[0].children[2].dispatchEvent(new Event('input'));
        subRows[1].children[1].value='Part (b): Verify a right triangle.';
        subRows[1].children[2].value='2';
        subRows[1].children[2].dispatchEvent(new Event('input'));
        const subSumHint=document.getElementById('edit-q-subq-sum-hint').textContent;
        document.getElementById('editor-save-question-btn').click();
        await __waitFor(()=>document.getElementById('editor-revision-badge').textContent==='Revision 4');

        // 4) Click clickable validation issue for Q4 -> jumps selection to Q4
        const valCards=Array.from(document.querySelectorAll('#editor-validation-issues .validation-issue-card.is-clickable'));
        const q4Card=valCards.find(c=>c.textContent.includes('Q4'));
        if(q4Card)q4Card.click();
        await __waitFor(()=>document.getElementById('edit-q-text').value.includes('prokaryotic'));
        const jumpedText=document.getElementById('edit-q-text').value;

        // 5) Compare Revisions tab (Rev 1 -> Rev 4)
        document.getElementById('editor-tab-compare').click();
        document.getElementById('compare-from-select').value='1';
        document.getElementById('compare-to-select').value='4';
        document.getElementById('editor-run-compare-btn').click();
        await __waitFor(()=>document.querySelectorAll('#editor-compare-results .diff-card').length===5);
        const compareText=document.getElementById('editor-compare-results').textContent;

        // 6) Restore Revision 1 with confirmation -> Revision 5
        document.getElementById('editor-tab-edit').click();
        const revRows=Array.from(document.querySelectorAll('#editor-revisions-body tr'));
        const rev1Row=revRows.find(r=>r.textContent.includes('Rev 1'));
        const restoreBtn=Array.from(rev1Row.querySelectorAll('button')).find(b=>b.textContent.trim()==='Restore');
        restoreBtn.click();
        await __waitFor(()=>document.getElementById('editor-revision-badge').textContent==='Revision 5');

        window.__probeResult={
          errors:window.__probeErrors,
          confirmCalls:window.__confirmCalls.length,
          typeOpts,
          marksAfterReorder,
          orderAfterReorder,
          subSumHint,
          jumpedText,
          compareText,
          revBadge:document.getElementById('editor-revision-badge').textContent,
          valCardsCount:valCards.length
        };
        """
        rep = self._run_editor_browser_scenario(
            subject_code="MATH",
            customize_paper_fn=setup_math,
            scenario_js=scenario_js,
        )
        self.assertEqual(rep["errors"], [])
        self.assertGreaterEqual(rep["confirmCalls"], 1)
        # Matches MATH subject_configurations supported_question_types dynamically
        self.assertIn("mcq", rep["typeOpts"])
        self.assertIn("numerical", rep["typeOpts"])
        self.assertIn("Printed Questions Sum: 10", rep["marksAfterReorder"])
        self.assertIn("Paper Total: 10", rep["marksAfterReorder"])
        # Reordered Q4 now appears at slot 3 before Q3
        self.assertTrue(rep["orderAfterReorder"][2].startswith("Q3 (Q4)"))
        self.assertIn("4", rep["subSumHint"])
        self.assertGreaterEqual(rep["valCardsCount"], 1)
        self.assertIn("prokaryotic", rep["jumpedText"].lower())
        self.assertIn("Q3", rep["compareText"])
        self.assertEqual(rep["revBadge"], "Revision 5")

    def test_browser_urdu_rtl_mixed_text_student_preview_isolation_and_mobile_viewport(self) -> None:
        def setup_urdu(paper: dict, ak: list[dict], _subj: dict) -> None:
            paper["examination_title"] = "جماعت نہم اردو ششماہی امتحان"
            paper["general_instructions"] = "تمام سوالات لازمی ہیں۔ Use black or blue pen only."
            paper["questions"][2]["question_text"] = "اردو عبارت اور English grammar کے بنیادی اصول واضح کریں۔"
            for entry in ak:
                entry["correct_answer"] = f"SECRET_AK_SENTINEL_12345 :: {entry.get('correct_answer', '')}"

        scenario_js = """
        await __waitFor(()=>document.querySelectorAll('#editor-questions-list .editor-q-item').length===4);
        const urduTypeOpts=Array.from(document.getElementById('edit-q-type').options).map(o=>o.value);

        // Open Student Paper Preview
        document.getElementById('editor-tab-preview').click();
        await __waitFor(()=>document.querySelector('#editor-student-preview-container .paper-sheet'));

        const sheet=document.querySelector('#editor-student-preview-container .paper-sheet');
        const previewHostHtml=document.getElementById('editor-mode-preview').innerHTML;
        const previewText=document.getElementById('editor-student-preview-container').textContent;
        const akChildrenWhileStudent=document.getElementById('editor-answer-preview-container').children.length;
        const akHiddenWhileStudent=document.getElementById('editor-answer-preview-container').hidden;
        const sheetDir=sheet.getAttribute('dir');
        const sheetHasRtl=sheet.classList.contains('is-rtl');
        const computedDir=window.getComputedStyle(sheet).direction;
        const scrollW=document.documentElement.scrollWidth;
        const innerW=window.innerWidth;

        // Switch to Answer Key Preview -> isolates Student container & reveals answer keys
        document.getElementById('editor-tab-answer-preview').click();
        await __waitFor(()=>document.getElementById('editor-answer-preview-container').textContent.includes('SECRET_AK_SENTINEL_12345'));
        const stuChildrenWhileAk=document.getElementById('editor-student-preview-container').children.length;
        const stuHiddenWhileAk=document.getElementById('editor-student-preview-container').hidden;

        window.__probeResult={
          errors:window.__probeErrors,
          urduTypeOpts,
          sheetDir,
          sheetHasRtl,
          computedDir,
          hasMixedText:previewText.includes('اردو عبارت') && previewText.includes('English grammar'),
          hasInstructions:previewText.includes('Use black or blue pen only'),
          leakInStudentMode:previewHostHtml.includes('SECRET_AK_SENTINEL_12345'),
          akChildrenWhileStudent,
          akHiddenWhileStudent,
          stuChildrenWhileAk,
          stuHiddenWhileAk,
          scrollW,
          innerW
        };
        """
        rep = self._run_editor_browser_scenario(
            subject_code="URD",
            customize_paper_fn=setup_urdu,
            scenario_js=scenario_js,
            window_size="390,844",
        )
        self.assertEqual(rep["errors"], [])
        self.assertNotIn("numerical", rep["urduTypeOpts"])
        self.assertIn("mcq", rep["urduTypeOpts"])
        self.assertEqual(rep["sheetDir"], "rtl")
        self.assertTrue(rep["sheetHasRtl"])
        self.assertEqual(rep["computedDir"], "rtl")
        self.assertTrue(rep["hasMixedText"])
        self.assertTrue(rep["hasInstructions"])
        self.assertFalse(rep["leakInStudentMode"])
        self.assertEqual(rep["akChildrenWhileStudent"], 0)
        self.assertTrue(rep["akHiddenWhileStudent"])
        self.assertEqual(rep["stuChildrenWhileAk"], 0)
        self.assertTrue(rep["stuHiddenWhileAk"])
        self.assertLessEqual(rep["scrollW"], rep["innerW"])
