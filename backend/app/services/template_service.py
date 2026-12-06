"""Examination template CRUD, duplication, system protection, and version management (Phase 7.2)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from typing import Any

from app.services.class_service import record_exists
from app.services.exceptions import ApiError, NotFoundError, ValidationError
from app.services.template_schema import (
    SUPPORTED_ALIGNMENTS,
    SUPPORTED_DIRECTIONS,
    SUPPORTED_FONT_FAMILIES,
    SUPPORTED_LONG_LAYOUTS,
    SUPPORTED_MCQ_LAYOUTS,
    SUPPORTED_NUMBERING_STYLES,
    SUPPORTED_NUMERICAL_LAYOUTS,
    SUPPORTED_ORIENTATIONS,
    SUPPORTED_PAGE_SIZES,
    SUPPORTED_SHORT_LAYOUTS,
    TEMPLATE_CATEGORIES,
    build_default_template_config,
    validate_safe_text,
    validate_template_configuration,
)

_TEMPLATE_SELECT_SQL = """
    SELECT
        pt.id,
        pt.system_code,
        pt.name,
        pt.description,
        pt.category,
        pt.examination_pattern_id,
        ep.name AS examination_pattern_name,
        ep.code AS examination_pattern_code,
        pt.class_id,
        c.name AS class_name,
        pt.subject_id,
        s.name AS subject_name,
        s.code AS subject_code,
        pt.is_system,
        pt.is_active,
        pt.current_version,
        pt.created_at,
        pt.updated_at,
        tv.configuration_json AS current_configuration_json,
        tv.change_note AS current_change_note
    FROM paper_templates AS pt
    LEFT JOIN examination_patterns AS ep ON ep.id = pt.examination_pattern_id
    LEFT JOIN classes AS c ON c.id = pt.class_id
    LEFT JOIN subjects AS s ON s.id = pt.subject_id
    LEFT JOIN template_versions AS tv
        ON tv.template_id = pt.id AND tv.version_number = pt.current_version
"""


def _serialize_template_row(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    raw_json = item.pop("current_configuration_json", None) or "{}"
    try:
        item["configuration"] = json.loads(raw_json)
    except (TypeError, json.JSONDecodeError):
        item["configuration"] = build_default_template_config()
    item["change_note"] = item.pop("current_change_note", "") or ""
    item["is_system"] = bool(item.get("is_system"))
    item["is_active"] = bool(item.get("is_active"))
    return item


def get_template_metadata_options(conn: sqlite3.Connection | None = None) -> dict[str, Any]:
    """Return supported categories, layout enums, typography/page options, reference scopes, and defaults."""
    subjects: list[dict[str, Any]] = []
    classes: list[dict[str, Any]] = []
    patterns: list[dict[str, Any]] = []
    if conn is not None:
        subjects = [
            dict(r)
            for r in conn.execute(
                "SELECT id, name, code FROM subjects WHERE is_active = 1 ORDER BY id ASC;"
            ).fetchall()
        ]
        classes = [
            dict(r)
            for r in conn.execute(
                "SELECT id, name, grade_level FROM classes WHERE is_active = 1 ORDER BY grade_level ASC;"
            ).fetchall()
        ]
        patterns = [
            dict(r)
            for r in conn.execute(
                "SELECT id, name, code FROM examination_patterns WHERE is_active = 1 ORDER BY id ASC;"
            ).fetchall()
        ]

    return {
        "categories": list(TEMPLATE_CATEGORIES),
        "subjects": subjects,
        "classes": classes,
        "examination_patterns": patterns,
        "page_sizes": list(SUPPORTED_PAGE_SIZES),
        "orientations": list(SUPPORTED_ORIENTATIONS),
        "font_families": list(SUPPORTED_FONT_FAMILIES),
        "numbering_styles": list(SUPPORTED_NUMBERING_STYLES),
        "mcq_layouts": list(SUPPORTED_MCQ_LAYOUTS),
        "short_question_layouts": list(SUPPORTED_SHORT_LAYOUTS),
        "long_question_layouts": list(SUPPORTED_LONG_LAYOUTS),
        "numerical_layouts": list(SUPPORTED_NUMERICAL_LAYOUTS),
        "directions": list(SUPPORTED_DIRECTIONS),
        "alignments": list(SUPPORTED_ALIGNMENTS),
        "default_configuration": build_default_template_config(),
    }


def _parse_optional_fk_id(
    conn: sqlite3.Connection,
    value: Any,
    field: str,
    table: str,
    errors: dict[str, str],
) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        errors[field] = f"{field} must be a positive integer."
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        errors[field] = f"{field} must be a positive integer."
        return None
    if parsed <= 0:
        errors[field] = f"{field} must be greater than 0."
        return None
    if not record_exists(conn, table, parsed):
        errors[field] = f"Referenced {field} ({parsed}) does not exist."
        return None
    return parsed


def _parse_filter_bool(raw: str | None) -> int | None:
    if raw is None or raw == "":
        return None
    lowered = str(raw).strip().lower()
    if lowered in {"1", "true", "yes"}:
        return 1
    if lowered in {"0", "false", "no"}:
        return 0
    raise ValidationError(f"Invalid boolean filter value '{raw}'.")


def _parse_filter_int(raw: str | None, field: str) -> int | None:
    if raw is None or raw == "":
        return None
    try:
        val = int(str(raw).strip())
    except ValueError as exc:
        raise ValidationError(f"{field} filter must be an integer.") from exc
    if val <= 0:
        raise ValidationError(f"{field} filter must be positive.")
    return val


def list_templates(
    conn: sqlite3.Connection, filters: Mapping[str, Any] | None = None
) -> list[dict[str, Any]]:
    """List templates with optional search, category, subject, pattern, class, and status filters."""
    flt = filters or {}
    clauses: list[str] = []
    params: list[Any] = []

    search = str(flt.get("search") or "").strip()
    if search:
        like_term = f"%{search}%"
        clauses.append("(pt.name LIKE ? OR pt.description LIKE ? OR pt.category LIKE ?)")
        params.extend([like_term, like_term, like_term])

    category = str(flt.get("category") or "").strip()
    if category:
        clauses.append("pt.category = ?")
        params.append(category)

    pattern_id = _parse_filter_int(flt.get("pattern_id"), "pattern_id")
    if pattern_id is not None:
        clauses.append("pt.examination_pattern_id = ?")
        params.append(pattern_id)

    class_id = _parse_filter_int(flt.get("class_id"), "class_id")
    if class_id is not None:
        clauses.append("pt.class_id = ?")
        params.append(class_id)

    subject_id = _parse_filter_int(flt.get("subject_id"), "subject_id")
    if subject_id is not None:
        clauses.append("pt.subject_id = ?")
        params.append(subject_id)

    is_system = _parse_filter_bool(flt.get("is_system"))
    if is_system is not None:
        clauses.append("pt.is_system = ?")
        params.append(is_system)

    is_active = _parse_filter_bool(flt.get("is_active"))
    if is_active is not None:
        clauses.append("pt.is_active = ?")
        params.append(is_active)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = (
        f"{_TEMPLATE_SELECT_SQL} {where_sql} "
        "ORDER BY pt.is_system DESC, pt.is_active DESC, pt.updated_at DESC, pt.id DESC;"
    )
    rows = conn.execute(sql, params).fetchall()
    return [_serialize_template_row(row) for row in rows]


def get_template(conn: sqlite3.Connection, template_id: int) -> dict[str, Any]:
    """Return a single template with its current version configuration or raise NotFoundError."""
    row = conn.execute(
        f"{_TEMPLATE_SELECT_SQL} WHERE pt.id = ?;",
        (template_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"Template with id {template_id} was not found.")
    return _serialize_template_row(row)


def validate_selected_template(
    conn: sqlite3.Connection,
    template_id: int,
    *,
    require_active: bool = True,
) -> dict[str, Any]:
    """Ensure a template exists and (optionally) is active before binding to a paper or config."""
    tpl = get_template(conn, template_id)
    if require_active and not tpl["is_active"]:
        raise ValidationError(
            f"Template '{tpl['name']}' (id={template_id}) is inactive and cannot be selected.",
            details={"template_id": "Selected template is inactive."},
        )
    return tpl


def _assert_unique_template_name(
    conn: sqlite3.Connection, name: str, *, exclude_id: int | None = None
) -> None:
    if exclude_id is None:
        row = conn.execute(
            "SELECT id FROM paper_templates WHERE LOWER(name) = LOWER(?);",
            (name,),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT id FROM paper_templates WHERE LOWER(name) = LOWER(?) AND id != ?;",
            (name, exclude_id),
        ).fetchone()
    if row is not None:
        raise ApiError(
            f"A template named '{name}' already exists. Choose a distinct template name.",
            status_code=409,
            error="Conflict",
            details={"name": "Template name must be unique."},
        )


def _validate_template_metadata(
    conn: sqlite3.Connection, payload: Mapping[str, Any]
) -> dict[str, Any]:
    errors: dict[str, str] = {}
    name = validate_safe_text(
        payload.get("name"), "name", errors, max_length=120, allow_empty=False
    )
    description = (
        validate_safe_text(
            payload.get("description", ""),
            "description",
            errors,
            max_length=500,
            allow_empty=True,
        )
        or ""
    )
    category = validate_safe_text(
        payload.get("category"), "category", errors, max_length=80, allow_empty=False
    )
    change_note = (
        validate_safe_text(
            payload.get("change_note", ""),
            "change_note",
            errors,
            max_length=250,
            allow_empty=True,
        )
        or ""
    )

    pattern_id = _parse_optional_fk_id(
        conn,
        payload.get("examination_pattern_id"),
        "examination_pattern_id",
        "examination_patterns",
        errors,
    )
    class_id = _parse_optional_fk_id(
        conn, payload.get("class_id"), "class_id", "classes", errors
    )
    subject_id = _parse_optional_fk_id(
        conn, payload.get("subject_id"), "subject_id", "subjects", errors
    )

    raw_is_active = payload.get("is_active", True)
    if not isinstance(raw_is_active, bool):
        errors["is_active"] = "is_active must be a boolean."
        is_active = True
    else:
        is_active = raw_is_active

    if errors:
        raise ValidationError(
            "Invalid template metadata: " + "; ".join(f"{k}: {v}" for k, v in errors.items()),
            details=errors,
        )

    raw_config = payload.get("configuration")
    validated_config = (
        validate_template_configuration(raw_config)
        if raw_config is not None
        else build_default_template_config()
    )

    return {
        "name": name,
        "description": description,
        "category": category,
        "examination_pattern_id": pattern_id,
        "class_id": class_id,
        "subject_id": subject_id,
        "is_active": is_active,
        "change_note": change_note,
        "configuration": validated_config,
    }


def create_template(conn: sqlite3.Connection, payload: Any) -> dict[str, Any]:
    """Validate and create a new custom examination template with initial version 1."""
    if not isinstance(payload, Mapping):
        raise ValidationError("Request body must be a JSON object.")

    parsed = _validate_template_metadata(conn, payload)
    _assert_unique_template_name(conn, parsed["name"])

    cursor = conn.execute(
        """
        INSERT INTO paper_templates (
            system_code,
            name,
            description,
            category,
            examination_pattern_id,
            class_id,
            subject_id,
            is_system,
            is_active,
            current_version
        )
        VALUES (NULL, ?, ?, ?, ?, ?, ?, 0, ?, 1);
        """,
        (
            parsed["name"],
            parsed["description"],
            parsed["category"],
            parsed["examination_pattern_id"],
            parsed["class_id"],
            parsed["subject_id"],
            1 if parsed["is_active"] else 0,
        ),
    )
    template_id = int(cursor.lastrowid)
    conn.execute(
        """
        INSERT INTO template_versions (
            template_id,
            version_number,
            configuration_json,
            change_note
        )
        VALUES (?, 1, ?, ?);
        """,
        (
            template_id,
            json.dumps(parsed["configuration"]),
            parsed["change_note"] or "Initial custom template",
        ),
    )
    conn.commit()
    return get_template(conn, template_id)


def update_template(
    conn: sqlite3.Connection, template_id: int, payload: Any
) -> dict[str, Any]:
    """Update a custom template, creating an immutable next version record."""
    if not isinstance(payload, Mapping):
        raise ValidationError("Request body must be a JSON object.")

    existing = get_template(conn, template_id)
    if existing["is_system"]:
        raise ApiError(
            "System templates are protected and cannot be modified directly. Duplicate it into a custom template first.",
            status_code=403,
            error="System Template Protected",
        )

    parsed = _validate_template_metadata(conn, payload)
    _assert_unique_template_name(conn, parsed["name"], exclude_id=template_id)

    next_version = int(existing["current_version"]) + 1
    conn.execute(
        """
        UPDATE paper_templates
        SET
            name = ?,
            description = ?,
            category = ?,
            examination_pattern_id = ?,
            class_id = ?,
            subject_id = ?,
            is_active = ?,
            current_version = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?;
        """,
        (
            parsed["name"],
            parsed["description"],
            parsed["category"],
            parsed["examination_pattern_id"],
            parsed["class_id"],
            parsed["subject_id"],
            1 if parsed["is_active"] else 0,
            next_version,
            template_id,
        ),
    )
    conn.execute(
        """
        INSERT INTO template_versions (
            template_id,
            version_number,
            configuration_json,
            change_note
        )
        VALUES (?, ?, ?, ?);
        """,
        (
            template_id,
            next_version,
            json.dumps(parsed["configuration"]),
            parsed["change_note"] or f"Updated template to version {next_version}",
        ),
    )
    conn.commit()
    return get_template(conn, template_id)


def _generate_unique_copy_name(conn: sqlite3.Connection, base_name: str) -> str:
    candidate = f"{base_name} (Copy)"
    idx = 2
    while conn.execute(
        "SELECT 1 FROM paper_templates WHERE LOWER(name) = LOWER(?);",
        (candidate,),
    ).fetchone() is not None:
        candidate = f"{base_name} (Copy {idx})"
        idx += 1
    return candidate[:120]


def duplicate_template(
    conn: sqlite3.Connection, template_id: int, payload: Any = None
) -> dict[str, Any]:
    """Clone a system or custom template into a fresh editable custom template (version 1)."""
    source = get_template(conn, template_id)
    custom_name: str | None = None
    if isinstance(payload, Mapping) and payload.get("name") is not None:
        errors: dict[str, str] = {}
        custom_name = validate_safe_text(
            payload.get("name"), "name", errors, max_length=120, allow_empty=False
        )
        if errors:
            raise ValidationError("Invalid copy template name.", details=errors)
        _assert_unique_template_name(conn, custom_name)
    else:
        custom_name = _generate_unique_copy_name(conn, source["name"])

    cursor = conn.execute(
        """
        INSERT INTO paper_templates (
            system_code,
            name,
            description,
            category,
            examination_pattern_id,
            class_id,
            subject_id,
            is_system,
            is_active,
            current_version
        )
        VALUES (NULL, ?, ?, ?, ?, ?, ?, 0, 1, 1);
        """,
        (
            custom_name,
            source["description"],
            source["category"],
            source["examination_pattern_id"],
            source["class_id"],
            source["subject_id"],
        ),
    )
    new_id = int(cursor.lastrowid)
    conn.execute(
        """
        INSERT INTO template_versions (
            template_id,
            version_number,
            configuration_json,
            change_note
        )
        VALUES (?, 1, ?, ?);
        """,
        (
            new_id,
            json.dumps(source["configuration"]),
            f"Duplicated from '{source['name']}' (v{source['current_version']})",
        ),
    )
    conn.commit()
    return get_template(conn, new_id)


def set_template_active_state(
    conn: sqlite3.Connection, template_id: int, *, is_active: bool
) -> dict[str, Any]:
    """Activate or deactivate a template safely."""
    get_template(conn, template_id)
    conn.execute(
        """
        UPDATE paper_templates
        SET is_active = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = ?;
        """,
        (1 if is_active else 0, template_id),
    )
    conn.commit()
    return get_template(conn, template_id)


def delete_template(conn: sqlite3.Connection, template_id: int) -> dict[str, Any]:
    """Delete an unreferenced custom template; protect system templates and referenced templates."""
    existing = get_template(conn, template_id)
    if existing["is_system"]:
        raise ApiError(
            "System templates are protected and cannot be deleted.",
            status_code=403,
            error="System Template Protected",
        )

    ref_row = conn.execute(
        "SELECT COUNT(*) AS cnt FROM paper_configurations WHERE template_id = ?;",
        (template_id,),
    ).fetchone()
    ref_count = int(ref_row["cnt"]) if ref_row else 0
    if ref_count > 0:
        raise ApiError(
            f"Template '{existing['name']}' is referenced by {ref_count} paper configuration(s). Clear or reassign those configurations or deactivate the template instead.",
            status_code=409,
            error="Template Referenced",
            details={"referenced_configurations": ref_count},
        )

    conn.execute("DELETE FROM paper_templates WHERE id = ?;", (template_id,))
    conn.commit()
    return {"id": existing["id"], "name": existing["name"]}


def list_template_versions(
    conn: sqlite3.Connection, template_id: int
) -> list[dict[str, Any]]:
    """Return immutable version history for a template, newest first."""
    tpl = get_template(conn, template_id)
    current_ver = int(tpl["current_version"])
    rows = conn.execute(
        """
        SELECT id, template_id, version_number, configuration_json, change_note, created_at
        FROM template_versions
        WHERE template_id = ?
        ORDER BY version_number DESC;
        """,
        (template_id,),
    ).fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        try:
            item["configuration"] = json.loads(item.pop("configuration_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            item["configuration"] = {}
        item["is_current"] = int(item["version_number"]) == current_ver
        out.append(item)
    return out


def restore_template_version(
    conn: sqlite3.Connection, template_id: int, version_number: int
) -> dict[str, Any]:
    """Restore a historical version by appending a new immutable version without mutating past versions."""
    existing = get_template(conn, template_id)
    if existing["is_system"]:
        raise ApiError(
            "System templates cannot be modified.",
            status_code=403,
            error="System Template Protected",
        )

    row = conn.execute(
        """
        SELECT configuration_json
        FROM template_versions
        WHERE template_id = ? AND version_number = ?;
        """,
        (template_id, version_number),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"Version {version_number} for template id {template_id} was not found."
        )

    validated_cfg = validate_template_configuration(json.loads(row["configuration_json"]))
    next_version = int(existing["current_version"]) + 1
    conn.execute(
        """
        UPDATE paper_templates
        SET current_version = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = ?;
        """,
        (next_version, template_id),
    )
    conn.execute(
        """
        INSERT INTO template_versions (
            template_id,
            version_number,
            configuration_json,
            change_note
        )
        VALUES (?, ?, ?, ?);
        """,
        (
            template_id,
            next_version,
            json.dumps(validated_cfg),
            f"Restored from version {version_number}",
        ),
    )
    conn.commit()
    return get_template(conn, template_id)
