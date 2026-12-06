"""Centralized subject metadata and admin-confirmed class-subject mapping service (Phase 8.1)."""

from __future__ import annotations

import copy
import json
import sqlite3
from collections.abc import Mapping
from typing import Any

from app.services.class_service import get_class_by_id
from app.services.exceptions import NotFoundError, ValidationError

SUPPORTED_TEXT_DIRECTIONS: tuple[str, ...] = ("ltr", "rtl")
SUPPORTED_CANONICAL_QUESTION_TYPES: tuple[str, ...] = (
    "mcq",
    "short",
    "long",
    "numerical",
    "definition",
    "fill_in_blank",
)
SUPPORTED_PATTERN_CODES: tuple[str, ...] = ("SCHOOL", "BOARD")

# Single centralized registry of school subjects and sensible metadata defaults.
# Note: Only subjects live here; class_subjects mappings require explicit admin confirmation
# (except the confirmed Class 9 -> Mathematics baseline in seed_reference_data).
DEFAULT_SUBJECT_DEFINITIONS: tuple[dict[str, Any], ...] = (
    {
        "name": "Mathematics",
        "code": "MATH",
        "display_name": "Mathematics",
        "default_language": "English",
        "text_direction": "ltr",
        "supported_question_types": [
            "mcq",
            "short",
            "long",
            "numerical",
            "definition",
            "fill_in_blank",
        ],
        "available_pattern_codes": ["SCHOOL", "BOARD"],
        "validation_rules": {
            "require_topic_grounding": True,
            "allow_formula_expressions": True,
            "suggested_subtypes": ["numerical", "definition", "problem_solving"],
        },
        "formatting_defaults": {
            "working_space": True,
            "formula_friendly": True,
            "numerical_spacing": True,
        },
    },
    {
        "name": "English",
        "code": "ENG",
        "display_name": "English",
        "default_language": "English",
        "text_direction": "ltr",
        "supported_question_types": [
            "mcq",
            "short",
            "long",
            "fill_in_blank",
            "definition",
        ],
        "available_pattern_codes": ["SCHOOL", "BOARD"],
        "validation_rules": {
            "require_topic_grounding": True,
            "suggested_subtypes": [
                "comprehension",
                "grammar",
                "essay",
                "letter_application",
                "translation",
            ],
        },
        "formatting_defaults": {
            "comprehension_layout": True,
            "grammar_section": True,
            "writing_space": True,
        },
    },
    {
        "name": "Urdu",
        "code": "URD",
        "display_name": "Urdu",
        "default_language": "Urdu",
        "text_direction": "rtl",
        "supported_question_types": [
            "mcq",
            "short",
            "long",
            "fill_in_blank",
            "definition",
        ],
        "available_pattern_codes": ["SCHOOL", "BOARD"],
        "validation_rules": {
            "require_topic_grounding": True,
            "suggested_subtypes": [
                "comprehension",
                "grammar",
                "essay",
                "letter_application",
                "tashreeh",
                "translation",
            ],
        },
        "formatting_defaults": {
            "font_family": "urdu_nastaliq",
            "alignment": "right",
            "numbering_style": "urdu",
        },
    },
    {
        "name": "Islamiat",
        "code": "ISL",
        "display_name": "Islamiat",
        "default_language": "Urdu",
        "text_direction": "rtl",
        "supported_question_types": [
            "mcq",
            "short",
            "long",
            "fill_in_blank",
            "definition",
        ],
        "available_pattern_codes": ["SCHOOL", "BOARD"],
        "validation_rules": {
            "require_topic_grounding": True,
            "suggested_subtypes": [
                "translation",
                "ayat_hadith",
                "short_notes",
                "long_notes",
            ],
        },
        "formatting_defaults": {
            "font_family": "urdu_nastaliq",
            "alignment": "right",
            "numbering_style": "urdu",
        },
    },
    {
        "name": "Waqfiyat-e-Aamma",
        "code": "WQA",
        "display_name": "Waqfiyat-e-Aamma",
        "default_language": "Urdu",
        "text_direction": "rtl",
        "supported_question_types": [
            "mcq",
            "short",
            "long",
            "fill_in_blank",
            "definition",
        ],
        "available_pattern_codes": ["SCHOOL", "BOARD"],
        "validation_rules": {
            "require_topic_grounding": True,
            "suggested_subtypes": ["observation", "short_answer", "fill_in_blank"],
        },
        "formatting_defaults": {
            "font_family": "urdu_nastaliq",
            "alignment": "right",
        },
    },
    {
        "name": "Science",
        "code": "SCI",
        "display_name": "Science",
        "default_language": "English",
        "text_direction": "ltr",
        "supported_question_types": [
            "mcq",
            "short",
            "long",
            "numerical",
            "definition",
            "fill_in_blank",
        ],
        "available_pattern_codes": ["SCHOOL", "BOARD"],
        "validation_rules": {
            "require_topic_grounding": True,
            "suggested_subtypes": ["definition", "diagram_description", "reasoning", "numerical"],
        },
        "formatting_defaults": {
            "diagram_space": True,
            "definition_highlight": True,
            "table_support": True,
        },
    },
    {
        "name": "Social Studies",
        "code": "SST",
        "display_name": "Social Studies",
        "default_language": "English",
        "text_direction": "ltr",
        "supported_question_types": [
            "mcq",
            "short",
            "long",
            "definition",
            "fill_in_blank",
        ],
        "available_pattern_codes": ["SCHOOL", "BOARD"],
        "validation_rules": {
            "require_topic_grounding": True,
            "suggested_subtypes": ["timeline_fact", "civics_geography", "short_notes", "long_answer"],
        },
        "formatting_defaults": {
            "table_support": True,
        },
    },
    {
        "name": "Computer Science",
        "code": "CS",
        "display_name": "Computer Science",
        "default_language": "English",
        "text_direction": "ltr",
        "supported_question_types": [
            "mcq",
            "short",
            "long",
            "definition",
            "fill_in_blank",
        ],
        "available_pattern_codes": ["SCHOOL", "BOARD"],
        "validation_rules": {
            "require_topic_grounding": True,
            "suggested_subtypes": ["code_output", "algorithm_steps", "definition", "comparison_table"],
        },
        "formatting_defaults": {
            "code_block_support": True,
            "output_question_support": True,
            "table_support": True,
        },
    },
    {
        "name": "Other",
        "code": "OTHER",
        "display_name": "Other",
        "default_language": "English",
        "text_direction": "ltr",
        "supported_question_types": [
            "mcq",
            "short",
            "long",
            "numerical",
            "definition",
            "fill_in_blank",
        ],
        "available_pattern_codes": ["SCHOOL", "BOARD"],
        "validation_rules": {
            "require_topic_grounding": True,
        },
        "formatting_defaults": {},
    },
)

# Optional non-binding PCTB grade-level preview hints for the Settings UI only.
# These are NEVER written to class_subjects automatically without explicit admin save.
SUGGESTED_PCTB_GRADE_SUBJECT_CODES: dict[int, tuple[str, ...]] = {
    1: ("ENG", "URD", "ISL", "MATH", "WQA"),
    2: ("ENG", "URD", "ISL", "MATH", "WQA"),
    3: ("ENG", "URD", "ISL", "MATH", "WQA"),
    4: ("ENG", "URD", "ISL", "MATH", "SCI", "SST"),
    5: ("ENG", "URD", "ISL", "MATH", "SCI", "SST"),
    6: ("ENG", "URD", "ISL", "MATH", "SCI", "SST", "CS"),
    7: ("ENG", "URD", "ISL", "MATH", "SCI", "SST", "CS"),
    8: ("ENG", "URD", "ISL", "MATH", "SCI", "SST", "CS"),
    9: ("ENG", "URD", "ISL", "MATH", "CS"),
}


def _safe_json_loads(raw: Any, fallback: Any) -> Any:
    if isinstance(raw, (list, dict)):
        return copy.deepcopy(raw)
    if not isinstance(raw, str) or not raw.strip():
        return copy.deepcopy(fallback)
    try:
        parsed = json.loads(raw)
        if type(parsed) is type(fallback):
            return parsed
    except (TypeError, ValueError):
        pass
    return copy.deepcopy(fallback)


def _deserialize_subject_row(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    supported_types = _safe_json_loads(
        data.pop("supported_question_types_json", None), ["mcq", "short", "long"]
    )
    pattern_codes = _safe_json_loads(
        data.pop("available_pattern_codes_json", None), ["SCHOOL", "BOARD"]
    )
    validation_rules = _safe_json_loads(
        data.pop("validation_rules_json", None), {}
    )
    formatting_defaults = _safe_json_loads(
        data.pop("formatting_defaults_json", None), {}
    )
    return {
        "id": int(data["id"]),
        "name": data["name"],
        "code": data["code"],
        "is_active": int(data["is_active"]),
        "display_name": data.get("display_name") or data["name"],
        "default_language": data.get("default_language") or "English",
        "text_direction": data.get("text_direction") or "ltr",
        "supported_question_types": supported_types,
        "available_pattern_codes": pattern_codes,
        "validation_rules": validation_rules,
        "formatting_defaults": formatting_defaults,
        "created_at": data.get("created_at"),
        "updated_at": data.get("updated_at"),
    }


def list_subject_configurations(
    conn: sqlite3.Connection, *, include_inactive: bool = False
) -> list[dict[str, Any]]:
    """Return all subjects enriched with centralized subject_configurations metadata."""
    where_clause = "" if include_inactive else "WHERE s.is_active = 1"
    rows = conn.execute(
        f"""
        SELECT
            s.id,
            s.name,
            s.code,
            s.is_active,
            s.created_at,
            COALESCE(sc.updated_at, s.updated_at) AS updated_at,
            COALESCE(sc.display_name, s.name) AS display_name,
            COALESCE(sc.default_language, 'English') AS default_language,
            COALESCE(sc.text_direction, 'ltr') AS text_direction,
            COALESCE(sc.supported_question_types_json, '["mcq","short","long"]') AS supported_question_types_json,
            COALESCE(sc.available_pattern_codes_json, '["SCHOOL","BOARD"]') AS available_pattern_codes_json,
            COALESCE(sc.validation_rules_json, '{{}}') AS validation_rules_json,
            COALESCE(sc.formatting_defaults_json, '{{}}') AS formatting_defaults_json
        FROM subjects AS s
        LEFT JOIN subject_configurations AS sc
            ON sc.subject_id = s.id
        {where_clause}
        ORDER BY
            CASE WHEN s.code = 'OTHER' THEN 1 ELSE 0 END ASC,
            s.name ASC;
        """
    ).fetchall()
    return [_deserialize_subject_row(row) for row in rows]


def get_subject_configuration(
    conn: sqlite3.Connection, subject_id: int
) -> dict[str, Any]:
    """Return one subject with centralized metadata or raise NotFoundError."""
    row = conn.execute(
        """
        SELECT
            s.id,
            s.name,
            s.code,
            s.is_active,
            s.created_at,
            COALESCE(sc.updated_at, s.updated_at) AS updated_at,
            COALESCE(sc.display_name, s.name) AS display_name,
            COALESCE(sc.default_language, 'English') AS default_language,
            COALESCE(sc.text_direction, 'ltr') AS text_direction,
            COALESCE(sc.supported_question_types_json, '["mcq","short","long"]') AS supported_question_types_json,
            COALESCE(sc.available_pattern_codes_json, '["SCHOOL","BOARD"]') AS available_pattern_codes_json,
            COALESCE(sc.validation_rules_json, '{}') AS validation_rules_json,
            COALESCE(sc.formatting_defaults_json, '{}') AS formatting_defaults_json
        FROM subjects AS s
        LEFT JOIN subject_configurations AS sc
            ON sc.subject_id = s.id
        WHERE s.id = ?;
        """,
        (subject_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"Subject with id {subject_id} was not found.")
    return _deserialize_subject_row(row)


def _validate_string_list(
    raw: Any,
    field_name: str,
    allowed_values: tuple[str, ...],
    errors: dict[str, str],
) -> list[str]:
    if not isinstance(raw, list) or not raw:
        errors[field_name] = f"{field_name} must be a non-empty list."
        return []
    cleaned: list[str] = []
    for item in raw:
        if not isinstance(item, str) or item not in allowed_values:
            errors[field_name] = (
                f"{field_name} contains unsupported value '{item}'. "
                f"Allowed: {', '.join(allowed_values)}."
            )
            return []
        if item not in cleaned:
            cleaned.append(item)
    return cleaned


def update_subject_configuration(
    conn: sqlite3.Connection, subject_id: int, payload: Mapping[str, Any]
) -> dict[str, Any]:
    """Validate and update centralized metadata/active status for an existing subject."""
    if not isinstance(payload, Mapping):
        raise ValidationError("Request body must be a JSON object.")

    existing = get_subject_configuration(conn, subject_id)
    errors: dict[str, str] = {}

    display_name = existing["display_name"]
    if "display_name" in payload:
        raw_display = payload["display_name"]
        if not isinstance(raw_display, str) or not raw_display.strip():
            errors["display_name"] = "display_name must be a non-empty string."
        elif len(raw_display.strip()) > 100:
            errors["display_name"] = "display_name must be 100 characters or fewer."
        else:
            display_name = raw_display.strip()

    default_language = existing["default_language"]
    if "default_language" in payload:
        raw_lang = payload["default_language"]
        if not isinstance(raw_lang, str) or not raw_lang.strip():
            errors["default_language"] = "default_language must be a non-empty string."
        elif len(raw_lang.strip()) > 40:
            errors["default_language"] = "default_language must be 40 characters or fewer."
        else:
            default_language = raw_lang.strip()

    text_direction = existing["text_direction"]
    if "text_direction" in payload:
        raw_dir = payload["text_direction"]
        if not isinstance(raw_dir, str) or raw_dir.strip().lower() not in SUPPORTED_TEXT_DIRECTIONS:
            errors["text_direction"] = "text_direction must be 'ltr' or 'rtl'."
        else:
            text_direction = raw_dir.strip().lower()

    is_active = existing["is_active"]
    if "is_active" in payload:
        raw_active = payload["is_active"]
        if isinstance(raw_active, bool):
            is_active = 1 if raw_active else 0
        elif isinstance(raw_active, int) and raw_active in (0, 1):
            is_active = int(raw_active)
        else:
            errors["is_active"] = "is_active must be boolean or 0/1."

    supported_question_types = existing["supported_question_types"]
    if "supported_question_types" in payload:
        supported_question_types = _validate_string_list(
            payload["supported_question_types"],
            "supported_question_types",
            SUPPORTED_CANONICAL_QUESTION_TYPES,
            errors,
        )

    available_pattern_codes = existing["available_pattern_codes"]
    if "available_pattern_codes" in payload:
        available_pattern_codes = _validate_string_list(
            payload["available_pattern_codes"],
            "available_pattern_codes",
            SUPPORTED_PATTERN_CODES,
            errors,
        )

    validation_rules = existing["validation_rules"]
    if "validation_rules" in payload:
        if not isinstance(payload["validation_rules"], Mapping):
            errors["validation_rules"] = "validation_rules must be a JSON object."
        else:
            validation_rules = dict(payload["validation_rules"])

    formatting_defaults = existing["formatting_defaults"]
    if "formatting_defaults" in payload:
        if not isinstance(payload["formatting_defaults"], Mapping):
            errors["formatting_defaults"] = "formatting_defaults must be a JSON object."
        else:
            formatting_defaults = dict(payload["formatting_defaults"])

    if errors:
        raise ValidationError("Invalid subject configuration payload.", details=errors)

    with conn:
        conn.execute(
            """
            UPDATE subjects
            SET is_active = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?;
            """,
            (is_active, subject_id),
        )
        conn.execute(
            """
            INSERT INTO subject_configurations (
                subject_id,
                display_name,
                default_language,
                text_direction,
                supported_question_types_json,
                available_pattern_codes_json,
                validation_rules_json,
                formatting_defaults_json,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(subject_id) DO UPDATE SET
                display_name = excluded.display_name,
                default_language = excluded.default_language,
                text_direction = excluded.text_direction,
                supported_question_types_json = excluded.supported_question_types_json,
                available_pattern_codes_json = excluded.available_pattern_codes_json,
                validation_rules_json = excluded.validation_rules_json,
                formatting_defaults_json = excluded.formatting_defaults_json,
                updated_at = CURRENT_TIMESTAMP;
            """,
            (
                subject_id,
                display_name,
                default_language,
                text_direction,
                json.dumps(supported_question_types),
                json.dumps(available_pattern_codes),
                json.dumps(validation_rules),
                json.dumps(formatting_defaults),
            ),
        )

    return get_subject_configuration(conn, subject_id)


def list_class_subject_matrix(conn: sqlite3.Connection) -> dict[str, Any]:
    """Return classes, centralized subjects, active mappings, and non-binding PCTB hints."""
    classes = [
        dict(row)
        for row in conn.execute(
            """
            SELECT id, name, grade_level, is_active
            FROM classes
            WHERE is_active = 1
            ORDER BY grade_level ASC;
            """
        ).fetchall()
    ]
    subjects = list_subject_configurations(conn, include_inactive=True)
    active_rows = conn.execute(
        """
        SELECT class_id, subject_id
        FROM class_subjects
        WHERE is_active = 1;
        """
    ).fetchall()
    assigned_by_class: dict[int, set[int]] = {}
    for row in active_rows:
        assigned_by_class.setdefault(int(row["class_id"]), set()).add(int(row["subject_id"]))

    code_to_id = {sub["code"]: sub["id"] for sub in subjects}
    class_items: list[dict[str, Any]] = []
    for cls in classes:
        cls_id = int(cls["id"])
        grade = int(cls["grade_level"])
        assigned_ids = sorted(assigned_by_class.get(cls_id, set()))
        suggested_codes = SUGGESTED_PCTB_GRADE_SUBJECT_CODES.get(grade, ())
        suggested_ids = [code_to_id[code] for code in suggested_codes if code in code_to_id]
        class_items.append(
            {
                "class_id": cls_id,
                "class_name": cls["name"],
                "grade_level": grade,
                "assigned_subject_ids": assigned_ids,
                "suggested_subject_ids": suggested_ids,
            }
        )

    return {
        "classes": class_items,
        "subjects": subjects,
    }


def set_class_subject_mappings(
    conn: sqlite3.Connection, class_id: int, subject_ids: Any
) -> dict[str, Any]:
    """Admin-confirm active subjects for a class without deleting FK-referenced rows."""
    cls = get_class_by_id(conn, class_id)
    if not isinstance(subject_ids, list):
        raise ValidationError(
            "subject_ids must be a list of positive integers.",
            details={"subject_ids": "Provide a JSON array of subject IDs."},
        )

    cleaned_ids: list[int] = []
    for item in subject_ids:
        if isinstance(item, bool) or not isinstance(item, int) or item <= 0:
            raise ValidationError(
                "All subject_ids entries must be positive integers.",
                details={"subject_ids": f"Invalid subject id '{item}'."},
            )
        if item not in cleaned_ids:
            cleaned_ids.append(item)

    if cleaned_ids:
        placeholders = ",".join("?" for _ in cleaned_ids)
        rows = conn.execute(
            f"SELECT id, is_active FROM subjects WHERE id IN ({placeholders});",
            tuple(cleaned_ids),
        ).fetchall()
        found_map = {int(r["id"]): int(r["is_active"]) for r in rows}
        missing = [sid for sid in cleaned_ids if sid not in found_map]
        if missing:
            raise ValidationError(
                f"Unknown subject ID(s): {', '.join(str(m) for m in missing)}.",
                details={"subject_ids": "One or more subject IDs do not exist."},
            )
        inactive = [sid for sid in cleaned_ids if found_map[sid] != 1]
        if inactive:
            raise ValidationError(
                f"Inactive subject(s) cannot be assigned: {', '.join(str(i) for i in inactive)}.",
                details={"subject_ids": "Activate the subject before assigning it to a class."},
            )

    selected_set = set(cleaned_ids)
    with conn:
        # Deactivate unselected rows cleanly instead of DELETE to preserve FK integrity
        # with existing documents and paper_configurations (ON DELETE RESTRICT).
        existing_rows = conn.execute(
            "SELECT subject_id FROM class_subjects WHERE class_id = ?;",
            (class_id,),
        ).fetchall()
        for row in existing_rows:
            sid = int(row["subject_id"])
            if sid not in selected_set:
                conn.execute(
                    "UPDATE class_subjects SET is_active = 0 WHERE class_id = ? AND subject_id = ?;",
                    (class_id, sid),
                )

        for sid in cleaned_ids:
            conn.execute(
                """
                INSERT INTO class_subjects (class_id, subject_id, is_active)
                VALUES (?, ?, 1)
                ON CONFLICT(class_id, subject_id) DO UPDATE SET is_active = 1;
                """,
                (class_id, sid),
            )

    from app.services.class_service import list_subjects_for_class

    assigned_subjects = list_subjects_for_class(conn, class_id)
    return {
        "class_id": cls["id"],
        "class_name": cls["name"],
        "assigned_subject_ids": [int(s["id"]) for s in assigned_subjects],
        "subjects": assigned_subjects,
    }
