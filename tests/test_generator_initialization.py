"""Tests for Generate Examination Paper initialization, error resilience, and browser rendering."""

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
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from flask import jsonify
from werkzeug.serving import make_server

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
FRONTEND_DIR = PROJECT_ROOT / "frontend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app

EDGE_CANDIDATES = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
)


def _find_headless_browser() -> str | None:
    for p in EDGE_CANDIDATES:
        if Path(p).is_file():
            return p
    return shutil.which("msedge") or shutil.which("chrome")


class _QuietStaticHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass


class GeneratorInitEndpointsTestCase(unittest.TestCase):
    """Integration tests verifying exact JSON shapes returned by Generator init endpoints."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        root = Path(self.temp_dir.name)
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": root / "database" / "test_init.db",
                "STORAGE_DIR": root / "storage",
                "VECTOR_STORE_DIR": root / "vector_store",
                "LLM_PROVIDER": "gemini",
                "LLM_API_KEY": "test-init-secret",
                "LLM_MODEL": "gemini-3.5-flash-lite",
            }
        )
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_init_endpoints_return_expected_json_and_404_on_wrong_patterns_route(self) -> None:
        provider_res = self.client.get("/api/exams/provider-status")
        self.assertEqual(provider_res.status_code, 200)
        pdata = provider_res.get_json()
        self.assertEqual(pdata["status"], "success")
        self.assertTrue(pdata["data"]["configured"])
        self.assertEqual(pdata["data"]["provider"], "gemini")

        for ep, min_len in (
            ("/api/classes", 9),
            ("/api/curricula", 1),
            ("/api/examination-patterns", 2),
        ):
            r = self.client.get(ep)
            self.assertEqual(r.status_code, 200)
            body = r.get_json()
            self.assertEqual(body["status"], "success")
            self.assertIsInstance(body["data"], list)
            self.assertGreaterEqual(len(body["data"]), min_len)
            for item in body["data"]:
                self.assertIn("id", item)
                self.assertIn("name", item)

        # Verify actual route is /api/examination-patterns (not /api/exams/patterns)
        wrong_route = self.client.get("/api/exams/patterns")
        self.assertEqual(wrong_route.status_code, 404)

    def test_frontend_init_js_contracts_handle_partial_failures_and_unwrapping(self) -> None:
        api_js = (FRONTEND_DIR / "js" / "api.js").read_text(encoding="utf-8")
        gen_js = (FRONTEND_DIR / "js" / "generator.js").read_text(encoding="utf-8")

        self.assertIn("Invalid JSON response returned by backend server.", api_js)
        self.assertIn("loadSingleDropdown", gen_js)
        self.assertIn("Failed to load classes", gen_js)
        self.assertIn("Failed to load curricula", gen_js)
        self.assertIn("Failed to load patterns", gen_js)
        self.assertIn("No classes available", gen_js)
        self.assertIn("Promise.allSettled", gen_js)
        self.assertIn("LLM Status Unavailable", gen_js)
        # Ensure duplicate declaration syntax regression never recurs inside buildGenerationPayload
        bp_match = re.search(r"function buildGenerationPayload\(.*?\n    \}", gen_js, re.S)
        self.assertIsNotNone(bp_match)
        self.assertEqual(len(re.findall(r"const\s*\{\s*chapterIds", bp_match.group(0))), 1)
        self.assertEqual(len(re.findall(r"const\s+customInstr", bp_match.group(0))), 1)


class GeneratorBrowserInitializationTestCase(unittest.TestCase):
    """Real browser-level verification of Generator page success, empty, partial failure, and malformed states."""

    def _run_browser_scenario(
        self,
        *,
        db_source: Path | None = None,
        before_request_hook=None,
        llm_key: str = "test-browser-secret",
        scenario_script: str = "",
    ) -> dict:
        browser = _find_headless_browser()
        self.assertIsNotNone(browser, "Headless Edge/Chrome binary must be available for browser verification.")

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_path = Path(tmp)
            tmp_db = tmp_path / "database" / "test_browser.db"
            tmp_db.parent.mkdir(parents=True, exist_ok=True)
            if db_source is not None:
                shutil.copy2(db_source, tmp_db)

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
                    "LLM_PROVIDER": "gemini",
                    "LLM_API_KEY": llm_key,
                    "LLM_MODEL": "gemini-3.5-flash-lite",
                    "CORS_ALLOWED_ORIGINS": [f"http://127.0.0.1:{front_port}"],
                }
            )
            if before_request_hook is not None:
                app.before_request(before_request_hook)

            backend_srv = make_server("127.0.0.1", 0, app)
            back_port = backend_srv.server_address[1]

            api_js_path = tmp_front / "js" / "api.js"
            api_js_path.write_text(
                api_js_path.read_text(encoding="utf-8").replace(":5000", f":{back_port}"),
                encoding="utf-8",
            )

            raw_index = (tmp_front / "index.html").read_text(encoding="utf-8")
            hook_top = (
                "<script>"
                "window.__probeErrors=[];"
                "window.addEventListener('error',(e)=>window.__probeErrors.push('ERR:'+e.message));"
                "window.addEventListener('unhandledrejection',(e)=>window.__probeErrors.push('REJ:'+String(e.reason)));"
                "</script>"
            )
            hook_bottom = (
                "<pre id='__probe_report'></pre><script>"
                "window.addEventListener('DOMContentLoaded',()=>{"
                "const btn=document.querySelector('button[data-view=\"generator\"]');if(btn)btn.click();"
                + scenario_script
                + "setTimeout(()=>{"
                "const optList=(id)=>Array.from((document.getElementById(id)||{}).options||[]).map(o=>({v:o.value,t:o.textContent}));"
                "const rep={"
                "errors:window.__probeErrors,"
                "hasGen:Boolean(window.ExamCraftGenerator),"
                "providerBadge:(document.getElementById('llm-provider-badge-text')||{}).textContent,"
                "providerClass:(document.getElementById('llm-provider-badge')||{}).className,"
                "genAlert:(document.getElementById('generator-alert')||{}).textContent,"
                "classes:optList('config-class'),"
                "subjects:optList('config-subject'),"
                "curricula:optList('config-curriculum'),"
                "patterns:optList('config-pattern'),"
                "classDisabled:(document.getElementById('config-class')||{}).disabled,"
                "curriculumDisabled:(document.getElementById('config-curriculum')||{}).disabled,"
                "patternDisabled:(document.getElementById('config-pattern')||{}).disabled,"
                "chaptersCount:document.querySelectorAll('#chapter-selection-container input[type=checkbox]').length,"
                "scopeTitle:(document.querySelector('#scope-readiness-box strong')||{}).textContent"
                "};"
                "document.getElementById('__probe_report').textContent=JSON.stringify(rep);"
                "},1500);"
                "});</script>"
            )
            patched = raw_index.replace("</head>", hook_top + "</head>", 1).replace("</body>", hook_bottom + "</body>", 1)
            (tmp_front / "_harness.html").write_text(patched, encoding="utf-8")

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
                        "--virtual-time-budget=5000",
                        "--dump-dom",
                        f"http://127.0.0.1:{front_port}/_harness.html",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                m = re.search(r'<pre id="__probe_report"[^>]*>(.*?)</pre>', proc.stdout, re.S)
                self.assertIsNotNone(m, "Browser harness did not emit probe report.")
                return json.loads(m.group(1))
            finally:
                backend_srv.shutdown()
                backend_srv.server_close()
                frontend_srv.shutdown()
                frontend_srv.server_close()

    def test_browser_success_populates_provider_and_all_dropdowns(self) -> None:
        # Select Class 9 -> Mathematics -> PCTB to verify dynamic subjects + reusable scope chapters populate
        select_scope_js = (
            "setTimeout(()=>{"
            "const cs=document.getElementById('config-class');"
            "const c9=Array.from(cs.options).find(o=>o.textContent.includes('Class 9'));"
            "if(c9){cs.value=c9.value;cs.dispatchEvent(new Event('change'));}"
            "const cur=document.getElementById('config-curriculum');"
            "if(cur&&cur.options.length>1){cur.value=cur.options[1].value;cur.dispatchEvent(new Event('change'));}"
            "},600);"
            "setTimeout(()=>{"
            "const ss=document.getElementById('config-subject');"
            "const m=Array.from(ss.options).find(o=>o.textContent.includes('Mathematics'));"
            "if(m){ss.value=m.value;ss.dispatchEvent(new Event('change'));}"
            "},1000);"
        )
        rep = self._run_browser_scenario(
            db_source=PROJECT_ROOT / "database" / "examcraft.db",
            scenario_script=select_scope_js,
        )
        self.assertEqual(rep["errors"], [])
        self.assertTrue(rep["hasGen"])
        self.assertEqual(rep["providerBadge"], "LLM Ready: gemini (gemini-3.5-flash-lite)")
        self.assertIn("status-connected", rep["providerClass"])
        self.assertEqual(rep["genAlert"], "")
        self.assertEqual(rep["classes"][0]["t"], "Select class")
        self.assertIn("Class 9", [o["t"] for o in rep["classes"]])
        self.assertIn("Mathematics", [o["t"] for o in rep["subjects"]])
        self.assertIn("Punjab Curriculum and Textbook Board (PCTB)", [o["t"] for o in rep["curricula"]])
        self.assertIn("School Examination", [o["t"] for o in rep["patterns"]])
        self.assertGreaterEqual(rep["chaptersCount"], 12)
        self.assertIn("Scenario A Ready", rep["scopeTitle"])

    def test_browser_partial_failure_resolves_loading_indicators_and_preserves_working_dropdowns(self) -> None:
        from flask import request as flask_req

        def fail_some():
            if flask_req.path == "/api/curricula":
                return jsonify({"status": "error", "message": "Curricula query failed"}), 500
            if flask_req.path == "/api/exams/provider-status":
                return jsonify({"status": "error", "message": "Provider status down"}), 503
            return None

        rep = self._run_browser_scenario(before_request_hook=fail_some)
        self.assertEqual(rep["errors"], [])
        self.assertIn("LLM Status Unavailable", rep["providerBadge"])
        self.assertIn("status-disconnected", rep["providerClass"])
        # Working dropdowns still populate!
        self.assertIn("Class 9", [o["t"] for o in rep["classes"]])
        self.assertIn("School Examination", [o["t"] for o in rep["patterns"]])
        # Failed dropdown resolves cleanly to explicit error state (NOT stuck in "Loading curricula...")
        self.assertEqual(rep["curricula"][0]["t"], "Failed to load curricula")
        self.assertTrue(rep["curriculumDisabled"])
        self.assertIn("Curricula query failed", rep["genAlert"])

    def test_browser_empty_responses_and_unconfigured_provider_resolve_cleanly(self) -> None:
        from flask import request as flask_req

        def return_empty():
            if flask_req.path in {"/api/classes", "/api/curricula", "/api/examination-patterns"}:
                return jsonify({"status": "success", "data": []}), 200
            return None

        rep = self._run_browser_scenario(before_request_hook=return_empty, llm_key="")
        self.assertEqual(rep["errors"], [])
        self.assertEqual(rep["providerBadge"], "LLM Not Configured")
        self.assertIn("status-disconnected", rep["providerClass"])
        self.assertEqual(rep["classes"][0]["t"], "No classes available")
        self.assertEqual(rep["curricula"][0]["t"], "No curricula available")
        self.assertEqual(rep["patterns"][0]["t"], "No examination patterns available")

    def test_browser_malformed_json_response_does_not_leave_loading_stuck(self) -> None:
        from flask import Response as FlaskResp, request as flask_req

        def return_bad_json():
            if flask_req.path == "/api/classes":
                return FlaskResp("<html>not json</html>", status=200, mimetype="text/html")
            if flask_req.path == "/api/exams/provider-status":
                return jsonify({"status": "success", "data": None}), 200
            return None

        rep = self._run_browser_scenario(before_request_hook=return_bad_json)
        self.assertEqual(rep["errors"], [])
        self.assertEqual(rep["classes"][0]["t"], "Failed to load classes")
        self.assertIn("Invalid JSON response", rep["genAlert"])
        self.assertIn("LLM Status Unavailable", rep["providerBadge"])
        self.assertIn("School Examination", [o["t"] for o in rep["patterns"]])


if __name__ == "__main__":
    unittest.main()
