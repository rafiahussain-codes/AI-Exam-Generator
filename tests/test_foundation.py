"""Phase 2 foundation verification tests using Python's built-in unittest."""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app
from app.database import db_session, initialize_database


class FoundationTestCase(unittest.TestCase):
    """Verify Flask factory, health endpoint, CORS policy, error handling, and SQLite."""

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

    def test_health_endpoint_returns_expected_json(self) -> None:
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.get_json(),
            {
                "status": "success",
                "message": "ExamCraft AI backend is running",
            },
        )

    def test_cors_allows_configured_frontend_origins_only(self) -> None:
        allowed_resp = self.client.get(
            "/api/health",
            headers={"Origin": "http://127.0.0.1:5500"},
        )
        self.assertEqual(
            allowed_resp.headers.get("Access-Control-Allow-Origin"),
            "http://127.0.0.1:5500",
        )

        localhost_resp = self.client.get(
            "/api/health",
            headers={"Origin": "http://localhost:5500"},
        )
        self.assertEqual(
            localhost_resp.headers.get("Access-Control-Allow-Origin"),
            "http://localhost:5500",
        )

        blocked_resp = self.client.get(
            "/api/health",
            headers={"Origin": "http://untrusted.example.com"},
        )
        self.assertIsNone(blocked_resp.headers.get("Access-Control-Allow-Origin"))

    def test_unknown_route_returns_json_404(self) -> None:
        response = self.client.get("/api/does-not-exist")
        self.assertEqual(response.status_code, 404)
        payload = response.get_json()
        self.assertEqual(payload["status"], "error")
        self.assertEqual(payload["error"], "Not Found")

    def test_sqlite_initialized_with_approved_schema_and_seed(self) -> None:
        self.assertTrue(self.test_db_path.exists())
        initialize_database(self.test_db_path)

        with db_session(self.test_db_path) as conn:
            fk_row = conn.execute("PRAGMA foreign_keys;").fetchone()
            self.assertEqual(fk_row[0], 1)

            tables = {
                row["name"]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table';"
                ).fetchall()
            }
            expected_tables = {
                "schema_migrations",
                "classes",
                "subjects",
                "class_subjects",
                "curricula",
                "examination_patterns",
                "paper_configurations",
                "documents",
                "document_contents",
                "document_chunks",
            }
            self.assertTrue(expected_tables.issubset(tables))

            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM classes;").fetchone()[0], 9
            )
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM subjects;").fetchone()[0], 6
            )
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM curricula;").fetchone()[0], 1
            )
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM examination_patterns;").fetchone()[0], 2
            )
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM class_subjects;").fetchone()[0], 1
            )

            check = conn.execute("SELECT 1 AS ok;").fetchone()
            self.assertEqual(check["ok"], 1)


if __name__ == "__main__":
    unittest.main()
