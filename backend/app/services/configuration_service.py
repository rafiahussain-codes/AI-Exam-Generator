"""Validation and persistence logic for examination paper configurations."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from app.services.class_service import class_subject_exists, record_exists
from app.services.exceptions import NotFoundError, ValidationError
from app.services.template_service import validate_selected_template

ALLOWED_DIFFICULTIES: tuple[str, ...] = ("Easy", "Medium", "Hard", "Mixed")

_CONFIGURATION_SELECT_SQL = """
    SELECT
        pc.id,
        pc.title,
        pc.academic_session,
        pc.class_id,
        c.name AS class_name,
        c.grade_level,
        pc.subject_id,
        s.name AS subject_name,
        s.code AS subject_code,
        pc.curriculum_id,
        cur.name AS curriculum_name,
        cur.short_code AS curriculum_code,
        pc.pattern_id,
        ep.name AS pattern_name,
        ep.code AS pattern_code,
        pc.total_marks,
        pc.time_allowed_minutes,
        pc.difficulty_level,
        pc.mcq_count,
        pc.short_question_count,
        pc.long_question_count,
        pc.instructions,
        COALESCE(pc.custom_instructions, '') AS custom_instructions,
        pc.selected_chapter_ids,
        pc.template_id,
        pc.template_version_number,
        pc.target_a4_pages,
        pt.name AS template_name,
        pt.is_system AS template_is_system,
        pc.status,
        pc.created_at,
        pc.updated_at
    FROM paper_configurations AS pc
    INNER JOIN classes AS c ON c.id = pc.class_id
    INNER JOIN subjects AS s ON s.id = pc.subject_id
    INNER JOIN curricula AS cur ON cur.id = pc.curriculum_id
    INNER JOIN examination_patterns AS ep ON ep.id = pc.pattern_id
    LEFT JOIN paper_templates AS pt ON pt.id = pc.template_id
"""


def _serialize_configuration_row(row: sqlite3.Row) -> dict[str, Any]:
    """Convert a SQLite joined configuration row into a clean response dictionary."""
    item = dict(row)
    raw_chapters = item.get("selected_chapter_ids") or "[]"
    try:
        item["selected_chapter_ids"] = json.loads(raw_chapters)
    except (TypeError, json.JSONDecodeError):
        item["selected_chapter_ids"] = []
    item["target_a4_pages"] = (
        int(item["target_a4_pages"]) if item.get("target_a4_pages") is not None else None
    )
    return item


def _parse_int(
    value: Any,
    field: str,
    errors: dict[str, str],
    *,
    min_value: int,
    max_value: int,
) -> int | None:
    """Parse an integer within inclusive bounds, rejecting booleans and strings."""
    if value is None or value == "":
        errors[field] = f"{field} is required."
        return None
    if isinstance(value, bool):
        errors[field] = f"{field} must be a valid integer."
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        errors[field] = f"{field} must be a valid integer."
        return None

    if isinstance(value, float) and not value.is_integer():
        errors[field] = f"{field} must be a whole number."
        return None

    if parsed < min_value or parsed > max_value:
        errors[field] = f"{field} must be between {min_value} and {max_value}."
        return None
    return parsed


def _parse_required_text(
    value: Any,
    field: str,
    errors: dict[str, str],
    *,
    max_length: int,
) -> str:
    """Validate a required non-empty text field."""
    if not isinstance(value, str) or not value.strip():
        errors[field] = f"{field} is required."
        return ""
    cleaned = value.strip()
    if len(cleaned) > max_length:
        errors[field] = f"{field} must be at most {max_length} characters."
        return ""
    return cleaned


def _validate_configuration_payload(
    conn: sqlite3.Connection, payload: Any
) -> dict[str, Any]:
    """Validate and normalize a draft paper configuration payload."""
    if not isinstance(payload, dict):
        raise ValidationError("Request body must be a JSON object.")

    errors: dict[str, str] = {}

    title = _parse_required_text(payload.get("title"), "title", errors, max_length=200)
    academic_session = _parse_required_text(
        payload.get("academic_session"),
        "academic_session",
        errors,
        max_length=50,
    )

    class_id = _parse_int(
        payload.get("class_id"), "class_id", errors, min_value=1, max_value=10_000
    )
    subject_id = _parse_int(
        payload.get("subject_id"), "subject_id", errors, min_value=1, max_value=10_000
    )
    curriculum_id = _parse_int(
        payload.get("curriculum_id"),
        "curriculum_id",
        errors,
        min_value=1,
        max_value=10_000,
    )
    pattern_id = _parse_int(
        payload.get("pattern_id"), "pattern_id", errors, min_value=1, max_value=10_000
    )

    raw_total_marks = payload.get("total_marks")
    if raw_total_marks is None or (isinstance(raw_total_marks, str) and not raw_total_marks.strip()):
        total_marks = None
    else:
        total_marks = _parse_int(
            raw_total_marks, "total_marks", errors, min_value=1, max_value=500
        )
    time_allowed_minutes = _parse_int(
        payload.get("time_allowed_minutes"),
        "time_allowed_minutes",
        errors,
        min_value=5,
        max_value=360,
    )

    difficulty_raw = payload.get("difficulty_level")
    if not isinstance(difficulty_raw, str) or difficulty_raw.strip() not in ALLOWED_DIFFICULTIES:
        errors["difficulty_level"] = (
            f"difficulty_level must be one of: {', '.join(ALLOWED_DIFFICULTIES)}."
        )
        difficulty_level = ""
    else:
        difficulty_level = difficulty_raw.strip()

    mcq_count = _parse_int(
        payload.get("mcq_count", 0), "mcq_count", errors, min_value=0, max_value=500
    )
    short_question_count = _parse_int(
        payload.get("short_question_count", 0),
        "short_question_count",
        errors,
        min_value=0,
        max_value=500,
    )
    long_question_count = _parse_int(
        payload.get("long_question_count", 0),
        "long_question_count",
        errors,
        min_value=0,
        max_value=500,
    )

    if (
        mcq_count is not None
        and short_question_count is not None
        and long_question_count is not None
        and (mcq_count + short_question_count + long_question_count) <= 0
    ):
        errors["question_counts"] = (
            "At least one question (MCQ, short, or long) is required."
        )

    instructions_raw = payload.get("instructions", "")
    if instructions_raw is None:
        instructions = ""
    elif not isinstance(instructions_raw, str):
        errors["instructions"] = "instructions must be a string."
        instructions = ""
    else:
        instructions = instructions_raw.strip()
        if len(instructions) > 2000:
            errors["instructions"] = "instructions must be at most 2000 characters."

    custom_raw = payload.get("custom_instructions", "")
    if custom_raw is None:
        custom_instructions = ""
    elif not isinstance(custom_raw, str):
        errors["custom_instructions"] = "custom_instructions must be a string."
        custom_instructions = ""
    else:
        custom_instructions = custom_raw.strip()
        if len(custom_instructions) > 2000:
            errors["custom_instructions"] = "custom_instructions must be at most 2000 characters."

    raw_chap_ids = payload.get("selected_chapter_ids", [])
    selected_chapter_ids: list[int] = []
    if raw_chap_ids is not None:
        if not isinstance(raw_chap_ids, list):
            errors["selected_chapter_ids"] = "selected_chapter_ids must be a list of chapter IDs."
        else:
            for item in raw_chap_ids:
                if isinstance(item, bool) or not isinstance(item, int) or item <= 0:
                    errors["selected_chapter_ids"] = "selected_chapter_ids must contain positive integers."
                    break
                selected_chapter_ids.append(int(item))
            selected_chapter_ids = list(dict.fromkeys(selected_chapter_ids))

    if class_id is not None and not record_exists(conn, "classes", class_id):
        errors["class_id"] = "Selected class does not exist."
    if subject_id is not None and not record_exists(conn, "subjects", subject_id):
        errors["subject_id"] = "Selected subject does not exist."
    if curriculum_id is not None and not record_exists(conn, "curricula", curriculum_id):
        errors["curriculum_id"] = "Selected curriculum does not exist."
    if pattern_id is not None and not record_exists(conn, "examination_patterns", pattern_id):
        errors["pattern_id"] = "Selected examination pattern does not exist."

    if (
        class_id is not None
        and subject_id is not None
        and "class_id" not in errors
        and "subject_id" not in errors
        and not class_subject_exists(conn, class_id, subject_id)
    ):
        errors["subject_id"] = (
            "Selected subject is not configured for the selected class."
        )

    template_id: int | None = None
    template_version_number: int | None = None
    raw_template_id = payload.get("template_id")
    if raw_template_id is not None and raw_template_id != "":
        parsed_tpl_id = _parse_int(
            raw_template_id, "template_id", errors, min_value=1, max_value=1_000_000
        )
        if parsed_tpl_id is not None:
            try:
                tpl = validate_selected_template(conn, parsed_tpl_id, require_active=True)
                template_id = tpl["id"]
                template_version_number = int(tpl["current_version"])
            except (NotFoundError, ValidationError) as exc:
                errors["template_id"] = exc.message

    target_a4_pages: int | None = None
    raw_target_pages = payload.get("target_a4_pages")
    if raw_target_pages is not None:
        if isinstance(raw_target_pages, str) or isinstance(raw_target_pages, bool) or not isinstance(raw_target_pages, int):
            errors["target_a4_pages"] = "target_a4_pages must be null (Automatic Pagination) or an integer between 1 and 6."
        elif raw_target_pages < 1 or raw_target_pages > 6:
            errors["target_a4_pages"] = "target_a4_pages must be between 1 and 6."
        else:
            target_a4_pages = int(raw_target_pages)

    if errors:
        raise ValidationError(
            "Invalid examination paper configuration.",
            details=errors,
        )

    return {
        "title": title,
        "academic_session": academic_session,
        "class_id": class_id,
        "subject_id": subject_id,
        "curriculum_id": curriculum_id,
        "pattern_id": pattern_id,
        "total_marks": total_marks,
        "time_allowed_minutes": time_allowed_minutes,
        "difficulty_level": difficulty_level,
        "mcq_count": mcq_count,
        "short_question_count": short_question_count,
        "long_question_count": long_question_count,
        "instructions": instructions,
        "custom_instructions": custom_instructions,
        "selected_chapter_ids_json": json.dumps(selected_chapter_ids),
        "template_id": template_id,
        "template_version_number": template_version_number,
        "target_a4_pages": target_a4_pages,
    }


def create_paper_configuration(
    conn: sqlite3.Connection, payload: Any
) -> dict[str, Any]:
    """Validate and store a draft examination paper configuration."""
    data = _validate_configuration_payload(conn, payload)

    cursor = conn.execute(
        """
        INSERT INTO paper_configurations (
            title,
            academic_session,
            class_id,
            subject_id,
            curriculum_id,
            pattern_id,
            total_marks,
            time_allowed_minutes,
            difficulty_level,
            mcq_count,
            short_question_count,
            long_question_count,
            instructions,
            custom_instructions,
            selected_chapter_ids,
            template_id,
            template_version_number,
            target_a4_pages,
            status
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft');
        """,
        (
            data["title"],
            data["academic_session"],
            data["class_id"],
            data["subject_id"],
            data["curriculum_id"],
            data["pattern_id"],
            data["total_marks"],
            data["time_allowed_minutes"],
            data["difficulty_level"],
            data["mcq_count"],
            data["short_question_count"],
            data["long_question_count"],
            data["instructions"],
            data["custom_instructions"],
            data["selected_chapter_ids_json"],
            data["template_id"],
            data["template_version_number"],
            data["target_a4_pages"],
        ),
    )
    conn.commit()
    return get_paper_configuration(conn, int(cursor.lastrowid))


def update_paper_configuration(
    conn: sqlite3.Connection, config_id: int, payload: Any
) -> dict[str, Any]:
    """Update an existing draft examination paper configuration in place."""
    existing = conn.execute(
        "SELECT id FROM paper_configurations WHERE id = ?;", (config_id,)
    ).fetchone()
    if existing is None:
        raise NotFoundError(f"Paper configuration {config_id} was not found.")

    data = _validate_configuration_payload(conn, payload)
    conn.execute(
        """
        UPDATE paper_configurations
        SET title = ?,
            academic_session = ?,
            class_id = ?,
            subject_id = ?,
            curriculum_id = ?,
            pattern_id = ?,
            total_marks = ?,
            time_allowed_minutes = ?,
            difficulty_level = ?,
            mcq_count = ?,
            short_question_count = ?,
            long_question_count = ?,
            instructions = ?,
            custom_instructions = ?,
            selected_chapter_ids = ?,
            template_id = ?,
            template_version_number = ?,
            target_a4_pages = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?;
        """,
        (
            data["title"],
            data["academic_session"],
            data["class_id"],
            data["subject_id"],
            data["curriculum_id"],
            data["pattern_id"],
            data["total_marks"],
            data["time_allowed_minutes"],
            data["difficulty_level"],
            data["mcq_count"],
            data["short_question_count"],
            data["long_question_count"],
            data["instructions"],
            data["custom_instructions"],
            data["selected_chapter_ids_json"],
            data["template_id"],
            data["template_version_number"],
            data["target_a4_pages"],
            config_id,
        ),
    )
    conn.commit()
    return get_paper_configuration(conn, config_id)


def list_paper_configurations(
    conn: sqlite3.Connection, *, limit: int | None = None
) -> list[dict[str, Any]]:
    """Return saved paper configurations ordered newest-first."""
    if limit is not None:
        rows = conn.execute(
            f"{_CONFIGURATION_SELECT_SQL} ORDER BY pc.created_at DESC, pc.id DESC LIMIT ?;",
            (limit,),
        ).fetchall()
    else:
        rows = conn.execute(
            f"{_CONFIGURATION_SELECT_SQL} ORDER BY pc.created_at DESC, pc.id DESC;"
        ).fetchall()
    return [_serialize_configuration_row(row) for row in rows]


def get_paper_configuration(
    conn: sqlite3.Connection, config_id: int
) -> dict[str, Any]:
    """Return a single paper configuration by ID or raise NotFoundError."""
    row = conn.execute(
        f"{_CONFIGURATION_SELECT_SQL} WHERE pc.id = ?;",
        (config_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"Paper configuration with id {config_id} was not found.")
    item = _serialize_configuration_row(row)
    chap_ids = item.get("selected_chapter_ids") or []
    if chap_ids:
        placeholders = ",".join("?" for _ in chap_ids)
        chap_rows = conn.execute(
            f"""
            SELECT id, chapter_number, chapter_title
            FROM document_chapters
            WHERE id IN ({placeholders})
            ORDER BY id ASC;
            """,
            tuple(chap_ids),
        ).fetchall()
        by_id = {
            int(r["id"]): (
                f"{r['chapter_number']}: {r['chapter_title']}"
                if r["chapter_number"]
                else str(r["chapter_title"] or f"Chapter #{r['id']}")
            )
            for r in chap_rows
        }
        item["selected_chapters"] = [by_id.get(cid, f"Chapter #{cid}") for cid in chap_ids]
    else:
        item["selected_chapters"] = []
    return item


def associate_configuration_template(
    conn: sqlite3.Connection, config_id: int, template_id: int | None
) -> dict[str, Any]:
    """Associate an active template (and pin its current version) or clear it from a configuration."""
    get_paper_configuration(conn, config_id)
    if template_id is None:
        conn.execute(
            """
            UPDATE paper_configurations
            SET template_id = NULL,
                template_version_number = NULL,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?;
            """,
            (config_id,),
        )
    else:
        tpl = validate_selected_template(conn, template_id, require_active=True)
        conn.execute(
            """
            UPDATE paper_configurations
            SET template_id = ?,
                template_version_number = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?;
            """,
            (tpl["id"], int(tpl["current_version"]), config_id),
        )
    conn.commit()
    return get_paper_configuration(conn, config_id)


def delete_paper_configuration(
    conn: sqlite3.Connection, config_id: int
) -> dict[str, Any]:
    """Delete a saved paper configuration by ID or raise NotFoundError."""
    existing = get_paper_configuration(conn, config_id)
    conn.execute("DELETE FROM paper_configurations WHERE id = ?;", (config_id,))
    conn.commit()
    return {"id": existing["id"], "title": existing["title"]}
