"""Phase 7.1 TDD tests for template configuration schema, Migration 4, and idempotent seeding."""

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

from app.database import db_session, initialize_database
from app.models.schemas import (
    _ensure_migrations_table,
    _migration_001_phase3_initial_schema,
    _migration_002_phase4_document_management,
    _migration_003_phase5_text_chunking,
    get_schema_version,
    seed_reference_data,
)
from app.services.exceptions import ValidationError
from app.services.template_schema import (
    DEFAULT_SCHOOL_NAME,
    SCHEMA_VERSION,
    build_default_template_config,
    build_system_template_definitions,
    validate_template_configuration,
)


class Phase71TemplateSchemaUnitTestCase(unittest.TestCase):
    """Verify strict template configuration schema validation and sanitization."""

    def test_default_template_config_validates_cleanly(self) -> None:
        cfg = build_default_template_config()
        validated = validate_template_configuration(cfg)
        self.assertEqual(validated["schema_version"], SCHEMA_VERSION)
        self.assertEqual(validated["page"]["size"], "A4")
        self.assertEqual(validated["page"]["orientation"], "portrait")
        self.assertTrue(validated["branding"]["use_school_defaults"])

    def test_rejects_unsupported_properties_and_executable_markup(self) -> None:
        cfg = build_default_template_config()
        cfg["unexpected_key"] = "bad"
        with self.assertRaises(ValidationError):
            validate_template_configuration(cfg)

        cfg2 = build_default_template_config()
        cfg2["footer"]["custom_text"] = "<script>alert(1)</script>"
        with self.assertRaises(ValidationError):
            validate_template_configuration(cfg2)

        cfg3 = build_default_template_config()
        cfg3["branding"]["custom_school_name"] = "School <img onerror=alert(1)>"
        with self.assertRaises(ValidationError):
            validate_template_configuration(cfg3)

    def test_rejects_invalid_page_margins_typography_and_layout_values(self) -> None:
        cfg = build_default_template_config()
        cfg["page"]["size"] = "A0"
        with self.assertRaises(ValidationError):
            validate_template_configuration(cfg)

        cfg2 = build_default_template_config()
        cfg2["page"]["margins"]["top"] = 200
        with self.assertRaises(ValidationError):
            validate_template_configuration(cfg2)

        cfg3 = build_default_template_config()
        cfg3["typography"]["question_size"] = 4
        with self.assertRaises(ValidationError):
            validate_template_configuration(cfg3)

        cfg4 = build_default_template_config()
        cfg4["subject_options"]["urdu"]["direction"] = "sideways"
        with self.assertRaises(ValidationError):
            validate_template_configuration(cfg4)

    def test_system_template_definitions_have_ten_distinct_valid_configs(self) -> None:
        defs = build_system_template_definitions()
        self.assertGreaterEqual(len(defs), 10)
        codes = [d["system_code"] for d in defs]
        self.assertEqual(len(codes), len(set(codes)))
        for item in defs:
            validated = validate_template_configuration(item["configuration"])
            self.assertEqual(validated["schema_version"], SCHEMA_VERSION)


class Phase71MigrationTestCase(unittest.TestCase):
    """Verify additive Migration 4 and idempotent seeding preserving pre-Phase 7 records."""

    def test_migration_004_creates_tables_indexes_and_idempotent_seeds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "test_migration.db"
            initialize_database(db_path)

            with db_session(db_path) as conn:
                self.assertGreaterEqual(get_schema_version(conn), 4)
                tables = {
                    row["name"]
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table';"
                    ).fetchall()
                }
                self.assertIn("paper_templates", tables)
                self.assertIn("template_versions", tables)
                self.assertIn("school_settings", tables)

                pc_cols = {
                    row["name"]
                    for row in conn.execute("PRAGMA table_info(paper_configurations);").fetchall()
                }
                self.assertIn("template_id", pc_cols)
                self.assertIn("template_version_number", pc_cols)

                settings = conn.execute("SELECT * FROM school_settings WHERE id = 1;").fetchone()
                self.assertIsNotNone(settings)
                self.assertEqual(settings["school_name"], DEFAULT_SCHOOL_NAME)

                sys_templates = conn.execute(
                    "SELECT * FROM paper_templates WHERE is_system = 1;"
                ).fetchall()
                self.assertEqual(len(sys_templates), 10)

                # Re-running seeding + initialize_database must stay 100% idempotent
                seed_reference_data(conn)
                sys_templates_after = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM paper_templates WHERE is_system = 1;"
                ).fetchone()["cnt"]
                self.assertEqual(sys_templates_after, 10)

            initialize_database(db_path)
            with db_session(db_path) as conn:
                self.assertEqual(
                    conn.execute("SELECT COUNT(*) AS cnt FROM paper_templates WHERE is_system = 1;").fetchone()["cnt"],
                    10,
                )

    def test_migration_004_upgrades_v3_db_preserving_null_template_configurations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "v3_legacy.db"
            with db_session(db_path) as conn:
                _ensure_migrations_table(conn)
                for ver, name, fn in (
                    (1, "phase3_initial_schema", _migration_001_phase3_initial_schema),
                    (2, "phase4_document_management", _migration_002_phase4_document_management),
                    (3, "phase5_text_chunking", _migration_003_phase5_text_chunking),
                ):
                    fn(conn)
                    conn.execute(
                        "INSERT INTO schema_migrations (version, name) VALUES (?, ?);",
                        (ver, name),
                    )
                seed_reference_data(conn)
                c9 = conn.execute("SELECT id FROM classes WHERE grade_level = 9;").fetchone()["id"]
                math = conn.execute("SELECT id FROM subjects WHERE code = 'MATH';").fetchone()["id"]
                pctb = conn.execute("SELECT id FROM curricula LIMIT 1;").fetchone()["id"]
                pat = conn.execute("SELECT id FROM examination_patterns LIMIT 1;").fetchone()["id"]
                conn.execute(
                    """
                    INSERT INTO paper_configurations (
                        title, academic_session, class_id, subject_id, curriculum_id, pattern_id,
                        total_marks, time_allowed_minutes, difficulty_level, mcq_count,
                        short_question_count, long_question_count, template_id, status
                    )
                    VALUES ('Legacy Config', '2026-2027', ?, ?, ?, ?, 50, 90, 'Mixed', 5, 6, 0, NULL, 'draft');
                    """,
                    (c9, math, pctb, pat),
                )

            # Upgrade legacy v3 DB cleanly through v4+
            initialize_database(db_path)
            with db_session(db_path) as conn:
                self.assertGreaterEqual(get_schema_version(conn), 4)
                legacy_row = conn.execute(
                    "SELECT title, template_id, template_version_number FROM paper_configurations WHERE title = 'Legacy Config';"
                ).fetchone()
                self.assertIsNotNone(legacy_row)
                self.assertIsNone(legacy_row["template_id"])
                self.assertIsNone(legacy_row["template_version_number"])
                self.assertEqual(
                    conn.execute("SELECT COUNT(*) AS cnt FROM paper_templates WHERE is_system = 1;").fetchone()["cnt"],
                    10,
                )


if __name__ == "__main__":
    unittest.main()
