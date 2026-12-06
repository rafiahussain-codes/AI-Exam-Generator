"""Business logic for classes, subjects, curricula, and examination patterns."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from app.services.exceptions import NotFoundError


def list_classes(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return all active classes ordered by grade level."""
    rows = conn.execute(
        """
        SELECT id, name, grade_level, is_active, created_at, updated_at
        FROM classes
        WHERE is_active = 1
        ORDER BY grade_level ASC;
        """
    ).fetchall()
    return [dict(row) for row in rows]


def get_class_by_id(conn: sqlite3.Connection, class_id: int) -> dict[str, Any]:
    """Return an active class by ID or raise NotFoundError."""
    row = conn.execute(
        """
        SELECT id, name, grade_level, is_active, created_at, updated_at
        FROM classes
        WHERE id = ? AND is_active = 1;
        """,
        (class_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"Class with id {class_id} was not found.")
    return dict(row)


def list_subjects_for_class(
    conn: sqlite3.Connection, class_id: int
) -> list[dict[str, Any]]:
    """Return active subjects mapped to the given class with subject metadata."""
    get_class_by_id(conn, class_id)
    rows = conn.execute(
        """
        SELECT
            s.id,
            s.name,
            s.code,
            cs.class_id,
            s.is_active,
            s.created_at,
            COALESCE(sc.updated_at, s.updated_at) AS updated_at,
            COALESCE(sc.display_name, s.name) AS display_name,
            COALESCE(sc.default_language, 'English') AS default_language,
            COALESCE(sc.text_direction, 'ltr') AS text_direction,
            sc.supported_question_types_json,
            sc.available_pattern_codes_json,
            sc.validation_rules_json,
            sc.formatting_defaults_json
        FROM subjects AS s
        INNER JOIN class_subjects AS cs
            ON cs.subject_id = s.id
        LEFT JOIN subject_configurations AS sc
            ON sc.subject_id = s.id
        WHERE cs.class_id = ?
          AND cs.is_active = 1
          AND s.is_active = 1
        ORDER BY
            CASE WHEN s.code = 'OTHER' THEN 1 ELSE 0 END ASC,
            s.name ASC;
        """,
        (class_id,),
    ).fetchall()
    results: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item["supported_question_types"] = _parse_json_field(
            item.pop("supported_question_types_json", None), ["mcq", "short", "long"]
        )
        item["available_pattern_codes"] = _parse_json_field(
            item.pop("available_pattern_codes_json", None), ["SCHOOL", "BOARD"]
        )
        item["validation_rules"] = _parse_json_field(
            item.pop("validation_rules_json", None), {}
        )
        item["formatting_defaults"] = _parse_json_field(
            item.pop("formatting_defaults_json", None), {}
        )
        results.append(item)
    return results


def _parse_json_field(raw: Any, fallback: Any) -> Any:
    if isinstance(raw, (list, dict)):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if type(parsed) is type(fallback):
                return parsed
        except (TypeError, ValueError):
            pass
    return fallback.copy()


def list_curricula(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return all active curricula."""
    rows = conn.execute(
        """
        SELECT id, name, short_code, description, is_active, created_at, updated_at
        FROM curricula
        WHERE is_active = 1
        ORDER BY name ASC;
        """
    ).fetchall()
    return [dict(row) for row in rows]


def record_exists(
    conn: sqlite3.Connection, table: str, record_id: int
) -> bool:
    """Check whether an active record exists in an allowed lookup table."""
    queries = {
        "classes": "SELECT 1 FROM classes WHERE id = ? AND is_active = 1;",
        "subjects": "SELECT 1 FROM subjects WHERE id = ? AND is_active = 1;",
        "curricula": "SELECT 1 FROM curricula WHERE id = ? AND is_active = 1;",
        "examination_patterns": (
            "SELECT 1 FROM examination_patterns WHERE id = ? AND is_active = 1;"
        ),
    }
    sql = queries[table]
    return conn.execute(sql, (record_id,)).fetchone() is not None


def class_subject_exists(
    conn: sqlite3.Connection, class_id: int, subject_id: int
) -> bool:
    """Verify whether a subject is actively configured for the given class."""
    row = conn.execute(
        """
        SELECT 1
        FROM class_subjects
        WHERE class_id = ? AND subject_id = ? AND is_active = 1;
        """,
        (class_id, subject_id),
    ).fetchone()
    return row is not None


def list_examination_patterns(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return all active examination patterns."""
    rows = conn.execute(
        """
        SELECT id, name, code, description, is_active, created_at, updated_at
        FROM examination_patterns
        WHERE is_active = 1
        ORDER BY id ASC;
        """
    ).fetchall()
    return [dict(row) for row in rows]
