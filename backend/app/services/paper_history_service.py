"""Permanent SQLite persistence, revision history, and restoration service for generated papers (Phase 8.2)."""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from app.services.exceptions import ApiError, NotFoundError, ValidationError
from app.services.paper_validation_service import (
    compute_export_readiness,
    evaluate_paper_content,
)
from app.services.subject_config_service import get_subject_configuration

SUPPORTED_PAPER_STATUSES: tuple[str, ...] = (
    "draft_review",
    "needs_fixes",
    "ready_for_export",
)
SUPPORTED_CHANGE_SOURCES: tuple[str, ...] = (
    "ai_generation",
    "manual_edit",
    "question_added",
    "question_deleted",
    "ai_regeneration",
    "revision_restore",
)
CLIENT_WRITABLE_CHANGE_SOURCES: tuple[str, ...] = (
    "manual_edit",
    "question_added",
    "question_deleted",
    "ai_regeneration",
)


@contextmanager
def _write_transaction(conn: sqlite3.Connection) -> Iterator[None]:
    """Ensure atomic write execution with BEGIN IMMEDIATE or nested SAVEPOINT."""
    if conn.in_transaction:
        sp_name = f"sp_{uuid.uuid4().hex[:10]}"
        conn.execute(f"SAVEPOINT {sp_name};")
        try:
            yield
            conn.execute(f"RELEASE SAVEPOINT {sp_name};")
        except Exception:
            conn.execute(f"ROLLBACK TO SAVEPOINT {sp_name};")
            conn.execute(f"RELEASE SAVEPOINT {sp_name};")
            raise
    else:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            yield
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def _validate_positive_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValidationError(
            f"{field_name} must be a positive integer.",
            details={field_name: "Provide a positive integer value."},
        )
    return int(value)


def _validate_optional_positive_int(value: Any, field_name: str) -> int | None:
    if value is None:
        return None
    return _validate_positive_int(value, field_name)


def _table_has_column(
    conn: sqlite3.Connection, table_name: str, column_name: str
) -> bool:
    cols = {
        row["name"]
        for row in conn.execute(f"PRAGMA table_info({table_name});").fetchall()
    }
    return column_name in cols


def validate_target_a4_pages(
    value: Any, field_name: str = "target_a4_pages"
) -> int | None:
    """Validate optional A4 page count target (None for automatic pagination, or integer 1..6)."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1 or value > 6:
        raise ValidationError(
            f"{field_name} must be null (Automatic Pagination) or an integer between 1 and 6.",
            details={field_name: "Select Automatic Pagination or 1 to 6 A4 pages."},
        )
    return int(value)


def _validate_student_paper_json(raw_paper: Any) -> dict[str, Any]:
    """Validate student paper object and enforce strict isolation from answer keys."""
    if isinstance(raw_paper, str):
        try:
            raw_paper = json.loads(raw_paper)
        except ValueError as exc:
            raise ValidationError(
                "paper_json must be valid JSON.",
                details={"paper": "Malformed JSON payload."},
            ) from exc

    if not isinstance(raw_paper, Mapping):
        raise ValidationError(
            "Student paper payload must be a JSON object.",
            details={"paper": "Expected a structured examination paper object."},
        )

    paper = json.loads(json.dumps(dict(raw_paper)))
    questions = paper.get("questions")
    if not isinstance(questions, list):
        raise ValidationError(
            "Student paper payload must contain a 'questions' array.",
            details={"paper": "Missing or invalid 'questions' array."},
        )

    for idx, question in enumerate(questions):
        if not isinstance(question, Mapping):
            raise ValidationError(
                f"Question entry at index {idx} must be a JSON object.",
                details={"paper": "Each question must be an object."},
            )
        if "correct_answer" in question:
            raise ValidationError(
                "Student paper JSON cannot store 'correct_answer'; keep answer keys isolated.",
                details={"paper": f"Question index {idx} contains isolated answer key field."},
            )
        subquestions = question.get("subquestions")
        if isinstance(subquestions, list):
            for sub_idx, sub in enumerate(subquestions):
                if isinstance(sub, Mapping) and "correct_answer" in sub:
                    raise ValidationError(
                        "Student paper subquestion cannot store 'correct_answer'.",
                        details={
                            "paper": f"Question {idx} subquestion {sub_idx} contains answer key field."
                        },
                    )

    return paper


def _validate_answer_key_json(raw_answer_key: Any) -> list[dict[str, Any]]:
    """Validate isolated answer key list before persisting."""
    if isinstance(raw_answer_key, str):
        try:
            raw_answer_key = json.loads(raw_answer_key)
        except ValueError as exc:
            raise ValidationError(
                "answer_key_json must be valid JSON.",
                details={"answer_key": "Malformed JSON array."},
            ) from exc

    if not isinstance(raw_answer_key, list):
        raise ValidationError(
            "answer_key payload must be a JSON array.",
            details={"answer_key": "Expected a list of answer key entries."},
        )

    cleaned: list[dict[str, Any]] = []
    for idx, entry in enumerate(raw_answer_key):
        if not isinstance(entry, Mapping):
            raise ValidationError(
                f"Answer key entry at index {idx} must be a JSON object.",
                details={"answer_key": "Each answer key entry must be an object."},
            )
        cleaned.append(json.loads(json.dumps(dict(entry))))
    return cleaned


def _validate_optional_json_object(raw_obj: Any, field_name: str) -> dict[str, Any] | None:
    if raw_obj is None:
        return None
    if isinstance(raw_obj, str):
        try:
            raw_obj = json.loads(raw_obj)
        except ValueError as exc:
            raise ValidationError(
                f"{field_name} must be valid JSON.",
                details={field_name: "Malformed JSON object."},
            ) from exc
    if not isinstance(raw_obj, Mapping):
        raise ValidationError(
            f"{field_name} must be a JSON object or null.",
            details={field_name: "Expected a JSON object."},
        )
    return json.loads(json.dumps(dict(raw_obj)))


def _validate_warning_ids(raw_ids: Any) -> list[str]:
    if raw_ids is None:
        return []
    if isinstance(raw_ids, str):
        try:
            raw_ids = json.loads(raw_ids)
        except ValueError as exc:
            raise ValidationError(
                "acknowledged_warning_ids must be a valid JSON array.",
                details={"acknowledged_warning_ids": "Malformed JSON array."},
            ) from exc
    if not isinstance(raw_ids, list):
        raise ValidationError(
            "acknowledged_warning_ids must be a JSON array of strings.",
            details={"acknowledged_warning_ids": "Expected an array of strings."},
        )
    out: list[str] = []
    for item in raw_ids:
        if not isinstance(item, str) or not item.strip():
            raise ValidationError(
                "All acknowledged_warning_ids entries must be non-empty strings.",
                details={"acknowledged_warning_ids": "Invalid warning identifier."},
            )
        val = item.strip()
        if val not in out:
            out.append(val)
    return out


def _safe_json_loads(raw: Any, fallback: Any) -> Any:
    if raw is None:
        return fallback
    if not isinstance(raw, str) or not raw.strip():
        return fallback
    try:
        return json.loads(raw)
    except ValueError:
        return fallback


def _serialize_paper_metadata(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    return {
        "id": int(data["id"]),
        "paper_uid": data["paper_uid"],
        "generation_id": data.get("generation_id"),
        "configuration_id": (
            int(data["configuration_id"]) if data.get("configuration_id") is not None else None
        ),
        "class_id": int(data["class_id"]) if data.get("class_id") is not None else None,
        "class_name": data.get("class_name"),
        "subject_id": int(data["subject_id"]) if data.get("subject_id") is not None else None,
        "subject_name": data.get("subject_name"),
        "subject_code": data.get("subject_code"),
        "curriculum_id": (
            int(data["curriculum_id"]) if data.get("curriculum_id") is not None else None
        ),
        "curriculum_name": data.get("curriculum_name"),
        "examination_pattern_id": (
            int(data["examination_pattern_id"])
            if data.get("examination_pattern_id") is not None
            else None
        ),
        "pattern_name": data.get("pattern_name"),
        "template_id": int(data["template_id"]) if data.get("template_id") is not None else None,
        "template_name": data.get("template_name"),
        "template_version_number": (
            int(data["template_version_number"])
            if data.get("template_version_number") is not None
            else None
        ),
        "title": data["title"],
        "academic_session": data.get("academic_session") or "",
        "total_marks": int(data["total_marks"]) if data.get("total_marks") is not None else None,
        "time_allowed": int(data["time_allowed"]),
        "target_a4_pages": (
            int(data["target_a4_pages"])
            if data.get("target_a4_pages") is not None
            else None
        ),
        "current_revision_number": int(data["current_revision_number"]),
        "status": data["status"],
        "is_export_ready": bool(data["is_export_ready"]),
        "created_at": data["created_at"],
        "updated_at": data["updated_at"],
    }


def _serialize_revision_row(
    row: sqlite3.Row, *, include_content: bool = True
) -> dict[str, Any]:
    data = dict(row)
    item: dict[str, Any] = {
        "id": int(data["id"]),
        "paper_id": int(data["paper_id"]),
        "revision_number": int(data["revision_number"]),
        "change_source": data["change_source"],
        "change_note": data.get("change_note") or "",
        "acknowledged_warning_ids": _safe_json_loads(
            data.get("acknowledged_warning_ids_json"), []
        ),
        "created_at": data["created_at"],
    }
    if include_content:
        paper_obj = _safe_json_loads(data.get("paper_json"), {})
        item["paper"] = paper_obj
        item["target_a4_pages"] = (
            int(paper_obj["target_a4_pages"])
            if isinstance(paper_obj, dict) and paper_obj.get("target_a4_pages") is not None
            else None
        )
        item["answer_key"] = _safe_json_loads(data.get("answer_key_json"), [])
        item["blueprint"] = _safe_json_loads(data.get("blueprint_json"), None)
        item["validation_report"] = _safe_json_loads(
            data.get("validation_report_json"), None
        )
    return item


_PAPER_SELECT_SQL = """
    SELECT
        gp.*,
        c.name AS class_name,
        COALESCE(sc.display_name, s.name) AS subject_name,
        s.code AS subject_code,
        cur.name AS curriculum_name,
        ep.name AS pattern_name,
        pt.name AS template_name
    FROM generated_papers AS gp
    LEFT JOIN classes AS c ON c.id = gp.class_id
    LEFT JOIN subjects AS s ON s.id = gp.subject_id
    LEFT JOIN subject_configurations AS sc ON sc.subject_id = s.id
    LEFT JOIN curricula AS cur ON cur.id = gp.curriculum_id
    LEFT JOIN examination_patterns AS ep ON ep.id = gp.examination_pattern_id
    LEFT JOIN paper_templates AS pt ON pt.id = gp.template_id
"""


def _fetch_paper_row(conn: sqlite3.Connection, paper_id: int) -> sqlite3.Row:
    row = conn.execute(
        f"{_PAPER_SELECT_SQL} WHERE gp.id = ?;",
        (paper_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"Generated paper with id {paper_id} was not found.")
    return row


def _resolve_pattern_id(
    conn: sqlite3.Connection,
    *,
    pattern_id: int | None,
    pattern_name: str | None,
) -> int | None:
    if pattern_id is not None:
        return pattern_id
    if not pattern_name:
        return None
    row = conn.execute(
        """
        SELECT id
        FROM examination_patterns
        WHERE LOWER(name) = LOWER(?) OR LOWER(code) = LOWER(?);
        """,
        (pattern_name.strip(), pattern_name.strip()),
    ).fetchone()
    return int(row["id"]) if row else None


def _resolve_default_session(conn: sqlite3.Connection, supplied: str | None) -> str:
    if isinstance(supplied, str) and supplied.strip():
        return supplied.strip()[:50]
    row = conn.execute(
        "SELECT default_academic_session FROM school_settings WHERE id = 1;"
    ).fetchone()
    if row and row["default_academic_session"]:
        return str(row["default_academic_session"])
    return ""


def create_generated_paper_record(
    conn: sqlite3.Connection,
    *,
    title: str,
    total_marks: int | None,
    time_allowed: int,
    student_paper: Any,
    answer_key: Any,
    generation_id: str | None = None,
    configuration_id: int | None = None,
    class_id: int | None = None,
    subject_id: int | None = None,
    curriculum_id: int | None = None,
    examination_pattern_id: int | None = None,
    examination_pattern_name: str | None = None,
    template_id: int | None = None,
    template_version_number: int | None = None,
    academic_session: str | None = None,
    target_a4_pages: int | None = None,
    blueprint: Any = None,
    validation_report: Any = None,
    acknowledged_warning_ids: Any = None,
    change_note: str = "Initial AI-generated examination paper",
    status: str = "draft_review",
    is_export_ready: bool = False,
) -> dict[str, Any]:
    """Atomically persist a newly generated paper and its immutable Revision 1."""
    clean_title = str(title or "").strip()
    if not clean_title:
        raise ValidationError("title is required to save a generated paper.")

    clean_marks = (
        _validate_positive_int(total_marks, "total_marks")
        if total_marks is not None
        else None
    )
    clean_time = _validate_positive_int(time_allowed, "time_allowed")
    clean_status = status if status in SUPPORTED_PAPER_STATUSES else "draft_review"

    clean_paper = _validate_student_paper_json(student_paper)
    clean_answer_key = _validate_answer_key_json(answer_key)
    clean_blueprint = _validate_optional_json_object(blueprint, "blueprint")
    clean_validation = _validate_optional_json_object(
        validation_report, "validation_report"
    )
    clean_warning_ids = _validate_warning_ids(acknowledged_warning_ids)

    clean_config_id = _validate_optional_positive_int(
        configuration_id, "configuration_id"
    )
    clean_class_id = _validate_optional_positive_int(class_id, "class_id")
    clean_subject_id = _validate_optional_positive_int(subject_id, "subject_id")
    clean_curriculum_id = _validate_optional_positive_int(
        curriculum_id, "curriculum_id"
    )
    clean_pattern_id = _resolve_pattern_id(
        conn,
        pattern_id=_validate_optional_positive_int(
            examination_pattern_id, "examination_pattern_id"
        ),
        pattern_name=examination_pattern_name,
    )
    clean_template_id = _validate_optional_positive_int(template_id, "template_id")
    clean_tpl_ver = _validate_optional_positive_int(
        template_version_number, "template_version_number"
    )
    clean_session = _resolve_default_session(conn, academic_session)
    raw_pages = (
        target_a4_pages
        if target_a4_pages is not None
        else clean_paper.get("target_a4_pages")
    )
    clean_target_a4_pages = validate_target_a4_pages(raw_pages, "target_a4_pages")
    clean_paper["target_a4_pages"] = clean_target_a4_pages
    clean_note = str(change_note or "Initial AI-generated examination paper").strip()[:300]
    paper_uid = f"pap_{uuid.uuid4().hex}"

    paper_json_str = json.dumps(clean_paper)
    answer_key_json_str = json.dumps(clean_answer_key)
    blueprint_json_str = (
        json.dumps(clean_blueprint) if clean_blueprint is not None else None
    )
    validation_json_str = (
        json.dumps(clean_validation) if clean_validation is not None else None
    )
    ack_json_str = json.dumps(clean_warning_ids)

    with _write_transaction(conn):
        has_target_col = _table_has_column(conn, "generated_papers", "target_a4_pages")
        if has_target_col:
            cursor = conn.execute(
                """
                INSERT INTO generated_papers (
                    paper_uid,
                    generation_id,
                    configuration_id,
                    class_id,
                    subject_id,
                    curriculum_id,
                    examination_pattern_id,
                    template_id,
                    template_version_number,
                    title,
                    academic_session,
                    total_marks,
                    time_allowed,
                    target_a4_pages,
                    current_revision_number,
                    status,
                    is_export_ready
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?);
                """,
                (
                    paper_uid,
                    generation_id,
                    clean_config_id,
                    clean_class_id,
                    clean_subject_id,
                    clean_curriculum_id,
                    clean_pattern_id,
                    clean_template_id,
                    clean_tpl_ver,
                    clean_title[:200],
                    clean_session,
                    clean_marks,
                    clean_time,
                    clean_target_a4_pages,
                    clean_status,
                    1 if is_export_ready else 0,
                ),
            )
        else:
            cursor = conn.execute(
                """
                INSERT INTO generated_papers (
                    paper_uid,
                    generation_id,
                    configuration_id,
                    class_id,
                    subject_id,
                    curriculum_id,
                    examination_pattern_id,
                    template_id,
                    template_version_number,
                    title,
                    academic_session,
                    total_marks,
                    time_allowed,
                    current_revision_number,
                    status,
                    is_export_ready
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?);
                """,
                (
                    paper_uid,
                    generation_id,
                    clean_config_id,
                    clean_class_id,
                    clean_subject_id,
                    clean_curriculum_id,
                    clean_pattern_id,
                    clean_template_id,
                    clean_tpl_ver,
                    clean_title[:200],
                    clean_session,
                    clean_marks,
                    clean_time,
                    clean_status,
                    1 if is_export_ready else 0,
                ),
            )
        paper_id = int(cursor.lastrowid)
        conn.execute(
            """
            INSERT INTO paper_revisions (
                paper_id,
                revision_number,
                change_source,
                change_note,
                paper_json,
                answer_key_json,
                blueprint_json,
                validation_report_json,
                acknowledged_warning_ids_json
            )
            VALUES (?, 1, 'ai_generation', ?, ?, ?, ?, ?, ?);
            """,
            (
                paper_id,
                clean_note,
                paper_json_str,
                answer_key_json_str,
                blueprint_json_str,
                validation_json_str,
                ack_json_str,
            ),
        )

    return get_paper(conn, paper_id)


def list_papers(
    conn: sqlite3.Connection,
    *,
    filters: Mapping[str, Any] | None = None,
    page: int = 1,
    per_page: int = 20,
) -> dict[str, Any]:
    """List saved papers with pagination and optional metadata filters."""
    flt = filters or {}
    if isinstance(page, bool) or not isinstance(page, int) or page < 1:
        raise ValidationError("page must be an integer >= 1.")
    if (
        isinstance(per_page, bool)
        or not isinstance(per_page, int)
        or per_page < 1
        or per_page > 100
    ):
        raise ValidationError("per_page must be an integer between 1 and 100.")

    clauses: list[str] = []
    params: list[Any] = []

    for filter_key, col_name in (
        ("class_id", "gp.class_id"),
        ("subject_id", "gp.subject_id"),
        ("curriculum_id", "gp.curriculum_id"),
        ("configuration_id", "gp.configuration_id"),
    ):
        raw_val = flt.get(filter_key)
        if raw_val not in (None, ""):
            try:
                int_val = int(str(raw_val).strip())
            except ValueError as exc:
                raise ValidationError(f"{filter_key} filter must be an integer.") from exc
            if int_val <= 0:
                raise ValidationError(f"{filter_key} filter must be positive.")
            clauses.append(f"{col_name} = ?")
            params.append(int_val)

    status = str(flt.get("status") or "").strip()
    if status:
        if status not in SUPPORTED_PAPER_STATUSES:
            raise ValidationError(
                f"status filter must be one of: {', '.join(SUPPORTED_PAPER_STATUSES)}."
            )
        clauses.append("gp.status = ?")
        params.append(status)

    search = str(flt.get("search") or "").strip()
    if search:
        like_term = f"%{search}%"
        clauses.append("(gp.title LIKE ? OR gp.paper_uid LIKE ? OR gp.academic_session LIKE ?)")
        params.extend([like_term, like_term, like_term])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    total = int(
        conn.execute(
            f"SELECT COUNT(*) AS cnt FROM generated_papers AS gp {where_sql};",
            params,
        ).fetchone()["cnt"]
    )

    offset = (page - 1) * per_page
    rows = conn.execute(
        f"""
        {_PAPER_SELECT_SQL}
        {where_sql}
        ORDER BY gp.updated_at DESC, gp.id DESC
        LIMIT ? OFFSET ?;
        """,
        [*params, per_page, offset],
    ).fetchall()

    return {
        "items": [_serialize_paper_metadata(row) for row in rows],
        "pagination": {
            "page": page,
            "per_page": per_page,
            "total": total,
            "total_pages": max(1, (total + per_page - 1) // per_page),
        },
    }


def get_paper(
    conn: sqlite3.Connection,
    paper_id: int,
    *,
    revision_number: int | None = None,
) -> dict[str, Any]:
    """Return paper metadata alongside its current (or requested) revision snapshot."""
    paper_id = _validate_positive_int(paper_id, "paper_id")
    paper_row = _fetch_paper_row(conn, paper_id)
    meta = _serialize_paper_metadata(paper_row)

    target_rev = (
        _validate_positive_int(revision_number, "revision_number")
        if revision_number is not None
        else meta["current_revision_number"]
    )
    rev = get_paper_revision(conn, paper_id, target_rev)
    return {
        **meta,
        "paper": rev["paper"],
        "answer_key": rev["answer_key"],
        "blueprint": rev["blueprint"],
        "validation_report": rev["validation_report"],
        "acknowledged_warning_ids": rev["acknowledged_warning_ids"],
        "current_revision": rev,
    }


def list_paper_revisions(conn: sqlite3.Connection, paper_id: int) -> list[dict[str, Any]]:
    """Return revision summaries ordered newest first without mutating history."""
    paper_id = _validate_positive_int(paper_id, "paper_id")
    _fetch_paper_row(conn, paper_id)
    rows = conn.execute(
        """
        SELECT
            id,
            paper_id,
            revision_number,
            change_source,
            change_note,
            acknowledged_warning_ids_json,
            created_at
        FROM paper_revisions
        WHERE paper_id = ?
        ORDER BY revision_number DESC;
        """,
        (paper_id,),
    ).fetchall()
    return [_serialize_revision_row(row, include_content=False) for row in rows]


def get_paper_revision(
    conn: sqlite3.Connection, paper_id: int, revision_number: int
) -> dict[str, Any]:
    """Retrieve one full revision snapshot for a paper or raise NotFoundError."""
    paper_id = _validate_positive_int(paper_id, "paper_id")
    revision_number = _validate_positive_int(revision_number, "revision_number")
    _fetch_paper_row(conn, paper_id)

    row = conn.execute(
        """
        SELECT *
        FROM paper_revisions
        WHERE paper_id = ? AND revision_number = ?;
        """,
        (paper_id, revision_number),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"Revision {revision_number} for paper id {paper_id} was not found."
        )
    return _serialize_revision_row(row, include_content=True)


def compare_paper_revisions(
    conn: sqlite3.Connection,
    paper_id: int,
    from_revision: int,
    to_revision: int,
) -> dict[str, Any]:
    """Compare two historical revisions deterministically by stable question_id."""
    paper_id = _validate_positive_int(paper_id, "paper_id")
    from_rev_num = _validate_positive_int(from_revision, "from")
    to_rev_num = _validate_positive_int(to_revision, "to")

    from_rev = get_paper_revision(conn, paper_id, from_rev_num)
    to_rev = get_paper_revision(conn, paper_id, to_rev_num)

    from_paper = from_rev["paper"] or {}
    to_paper = to_rev["paper"] or {}
    from_qs = [q for q in (from_paper.get("questions") or []) if isinstance(q, Mapping)]
    to_qs = [q for q in (to_paper.get("questions") or []) if isinstance(q, Mapping)]

    from_by_id = {str(q.get("question_id") or ""): q for q in from_qs if q.get("question_id")}
    to_by_id = {str(q.get("question_id") or ""): q for q in to_qs if q.get("question_id")}

    ak_from = {
        str(a.get("question_id") or ""): a
        for a in (from_rev.get("answer_key") or [])
        if isinstance(a, Mapping) and a.get("question_id")
    }
    ak_to = {
        str(a.get("question_id") or ""): a
        for a in (to_rev.get("answer_key") or [])
        if isinstance(a, Mapping) and a.get("question_id")
    }

    added_questions = [to_by_id[qid] for qid in to_by_id if qid not in from_by_id]
    deleted_questions = [from_by_id[qid] for qid in from_by_id if qid not in to_by_id]

    modified_questions: list[dict[str, Any]] = []
    changed_marks: list[dict[str, Any]] = []
    reordered_questions: list[dict[str, Any]] = []

    compare_fields = (
        "question_text",
        "question_type",
        "marks",
        "difficulty_level",
        "options",
        "subquestions",
        "section_id",
        "chapter",
        "topic",
    )

    for qid, old_q in from_by_id.items():
        if qid not in to_by_id:
            continue
        new_q = to_by_id[qid]
        diffs: dict[str, dict[str, Any]] = {}
        for field in compare_fields:
            if old_q.get(field) != new_q.get(field):
                diffs[field] = {"from": old_q.get(field), "to": new_q.get(field)}
        if diffs:
            modified_questions.append(
                {
                    "question_id": qid,
                    "from_number": old_q.get("question_number"),
                    "to_number": new_q.get("question_number"),
                    "changes": diffs,
                }
            )
        if old_q.get("marks") != new_q.get("marks"):
            changed_marks.append(
                {
                    "question_id": qid,
                    "from_marks": old_q.get("marks"),
                    "to_marks": new_q.get("marks"),
                }
            )
        if old_q.get("question_number") != new_q.get("question_number"):
            reordered_questions.append(
                {
                    "question_id": qid,
                    "from_number": old_q.get("question_number"),
                    "to_number": new_q.get("question_number"),
                }
            )

    changed_answer_keys: list[dict[str, Any]] = []
    all_ak_qids = list(dict.fromkeys([*ak_from.keys(), *ak_to.keys()]))
    for qid in all_ak_qids:
        old_ak = ak_from.get(qid)
        new_ak = ak_to.get(qid)
        old_ans = old_ak.get("correct_answer") if old_ak else None
        new_ans = new_ak.get("correct_answer") if new_ak else None
        old_subs = old_ak.get("subquestion_answers") if old_ak else []
        new_subs = new_ak.get("subquestion_answers") if new_ak else []
        if old_ans != new_ans or (old_subs or []) != (new_subs or []):
            changed_answer_keys.append(
                {
                    "question_id": qid,
                    "from_answer": old_ans,
                    "to_answer": new_ans,
                    "from_subquestion_answers": old_subs or [],
                    "to_subquestion_answers": new_subs or [],
                }
            )

    return {
        "paper_id": paper_id,
        "from_revision": from_rev_num,
        "to_revision": to_rev_num,
        "title_changed": from_paper.get("examination_title") != to_paper.get("examination_title"),
        "from_title": from_paper.get("examination_title"),
        "to_title": to_paper.get("examination_title"),
        "total_marks_from": from_paper.get("total_marks"),
        "total_marks_to": to_paper.get("total_marks"),
        "added_questions": added_questions,
        "deleted_questions": deleted_questions,
        "modified_questions": modified_questions,
        "changed_marks": changed_marks,
        "changed_answer_keys": changed_answer_keys,
        "reordered_questions": reordered_questions,
        "summary": {
            "added": len(added_questions),
            "deleted": len(deleted_questions),
            "modified": len(modified_questions),
            "marks_changed": len(changed_marks),
            "answer_keys_changed": len(changed_answer_keys),
            "reordered": len(reordered_questions),
        },
    }


def create_paper_revision(
    conn: sqlite3.Connection,
    paper_id: int,
    payload: Mapping[str, Any],
    *,
    expected_revision_number: int | None = None,
    modified_question_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Append a new sequential revision and advance current_revision_number safely.

    Never overwrites or deletes historical revisions (including Revision 1) and ignores
    any client-supplied revision_number or current_revision_number fields.
    """
    paper_id = _validate_positive_int(paper_id, "paper_id")
    if not isinstance(payload, Mapping):
        raise ValidationError("Request body must be a JSON object.")

    if expected_revision_number is None and payload.get("expected_revision_number") is not None:
        expected_revision_number = _validate_positive_int(
            payload["expected_revision_number"], "expected_revision_number"
        )
    elif expected_revision_number is not None:
        expected_revision_number = _validate_positive_int(
            expected_revision_number, "expected_revision_number"
        )

    if "paper" not in payload:
        raise ValidationError(
            "Request body must contain 'paper'.",
            details={"paper": "Student paper JSON object is required."},
        )

    raw_source = str(payload.get("change_source") or "manual_edit").strip()
    if raw_source not in CLIENT_WRITABLE_CHANGE_SOURCES:
        raise ValidationError(
            f"change_source must be one of: {', '.join(CLIENT_WRITABLE_CHANGE_SOURCES)}.",
            details={"change_source": "Unsupported revision change source."},
        )

    change_note = str(payload.get("change_note") or "").strip()[:300]
    clean_paper = _validate_student_paper_json(payload["paper"])

    # If answer_key omitted, carry forward current revision's answer_key safely inside transaction
    has_answer_key = "answer_key" in payload and payload["answer_key"] is not None
    clean_answer_key = (
        _validate_answer_key_json(payload["answer_key"]) if has_answer_key else None
    )
    clean_validation = (
        _validate_optional_json_object(payload.get("validation_report"), "validation_report")
        if "validation_report" in payload
        else None
    )
    clean_warning_ids = (
        _validate_warning_ids(payload.get("acknowledged_warning_ids"))
        if "acknowledged_warning_ids" in payload
        else None
    )

    new_title: str | None = None
    if "title" in payload and payload["title"] is not None:
        t = str(payload["title"]).strip()
        if not t:
            raise ValidationError(
                "title cannot be empty.", details={"title": "Provide a non-empty title."}
            )
        new_title = t[:200]

    new_total_marks: int | None = None
    if "total_marks" in payload and payload["total_marks"] is not None:
        new_total_marks = _validate_positive_int(payload["total_marks"], "total_marks")

    new_time_allowed: int | None = None
    if "time_allowed" in payload and payload["time_allowed"] is not None:
        new_time_allowed = _validate_positive_int(payload["time_allowed"], "time_allowed")

    has_target_pages = "target_a4_pages" in payload
    requested_target_pages = (
        validate_target_a4_pages(payload["target_a4_pages"], "target_a4_pages")
        if has_target_pages
        else None
    )

    with _write_transaction(conn):
        paper_row = conn.execute(
            "SELECT * FROM generated_papers WHERE id = ?;",
            (paper_id,),
        ).fetchone()
        if paper_row is None:
            raise NotFoundError(f"Generated paper with id {paper_id} was not found.")

        current_rev = int(paper_row["current_revision_number"])
        if expected_revision_number is not None and current_rev != expected_revision_number:
            raise ApiError(
                f"Paper was modified concurrently (expected revision {expected_revision_number}, current is {current_rev}). Refresh before saving.",
                status_code=409,
                error="Stale Revision Conflict",
                details={
                    "expected_revision_number": expected_revision_number,
                    "current_revision_number": current_rev,
                },
            )

        cur_rev_row = conn.execute(
            """
            SELECT answer_key_json, blueprint_json, validation_report_json, acknowledged_warning_ids_json
            FROM paper_revisions
            WHERE paper_id = ? AND revision_number = ?;
            """,
            (paper_id, current_rev),
        ).fetchone()

        max_rev_row = conn.execute(
            "SELECT COALESCE(MAX(revision_number), 0) AS max_rev FROM paper_revisions WHERE paper_id = ?;",
            (paper_id,),
        ).fetchone()
        next_rev = int(max_rev_row["max_rev"]) + 1

        if clean_answer_key is None:
            ans_str = cur_rev_row["answer_key_json"] if cur_rev_row else "[]"
        else:
            ans_str = json.dumps(clean_answer_key)

        blueprint_str = (
            cur_rev_row["blueprint_json"] if cur_rev_row else None
        )
        if "blueprint" in payload:
            bp_obj = _validate_optional_json_object(payload.get("blueprint"), "blueprint")
            blueprint_str = json.dumps(bp_obj) if bp_obj is not None else None

        prior_acks = (
            clean_warning_ids
            if clean_warning_ids is not None
            else _safe_json_loads(
                cur_rev_row["acknowledged_warning_ids_json"] if cur_rev_row else "[]",
                [],
            )
        )

        final_title = new_title if new_title is not None else paper_row["title"]
        existing_marks = (
            int(paper_row["total_marks"])
            if paper_row["total_marks"] is not None
            else None
        )
        final_marks = (
            new_total_marks
            if new_total_marks is not None
            else existing_marks
        )
        final_time = (
            new_time_allowed
            if new_time_allowed is not None
            else int(paper_row["time_allowed"])
        )
        if has_target_pages:
            final_target_a4_pages = requested_target_pages
        elif "target_a4_pages" in clean_paper:
            final_target_a4_pages = validate_target_a4_pages(
                clean_paper.get("target_a4_pages"), "target_a4_pages"
            )
        else:
            raw_gp_pages = paper_row["target_a4_pages"] if "target_a4_pages" in paper_row.keys() else None
            final_target_a4_pages = int(raw_gp_pages) if raw_gp_pages is not None else None
        clean_paper["target_a4_pages"] = final_target_a4_pages

        subject_cfg = None
        if paper_row["subject_id"] is not None:
            try:
                subject_cfg = get_subject_configuration(conn, int(paper_row["subject_id"]))
            except NotFoundError:
                subject_cfg = None

        # Run validation first; selectively carry forward acknowledgements only for untouched questions
        recalc_report, readiness = evaluate_paper_content(
            clean_paper,
            _safe_json_loads(ans_str, []),
            paper_id=paper_id,
            revision_number=next_rev,
            blueprint=_safe_json_loads(blueprint_str, None),
            subject_config=subject_cfg,
            paper_meta={**dict(paper_row), "title": final_title, "total_marks": final_marks},
            acknowledged_warning_ids=prior_acks if not modified_question_ids else [],
        )
        if modified_question_ids and clean_warning_ids is None and prior_acks:
            mod_set = {str(q).strip() for q in modified_question_ids if str(q).strip()}
            prior_set = {str(a) for a in prior_acks}
            kept_acks: list[str] = []
            for iss in recalc_report.get("issues") or []:
                iid = str(iss.get("issue_id") or "")
                affected = [str(q) for q in (iss.get("affected_question_ids") or []) if str(q).strip()]
                if (
                    iss.get("severity") == "warning"
                    and iid in prior_set
                    and affected
                    and not (set(affected) & mod_set)
                ):
                    kept_acks.append(iid)
            final_acks = list(dict.fromkeys(kept_acks))
            readiness = compute_export_readiness(
                recalc_report.get("issues") or [],
                final_acks,
            )
            recalc_report["status"] = readiness["report_status"]
            recalc_report["export_ready"] = readiness["is_export_ready"]
            recalc_report["summary"] = readiness["summary"]
            recalc_report["acknowledged_warning_ids"] = final_acks
        else:
            final_acks = list(prior_acks)

        ack_str = json.dumps(final_acks)
        validation_str = json.dumps(recalc_report)

        conn.execute(
            """
            INSERT INTO paper_revisions (
                paper_id,
                revision_number,
                change_source,
                change_note,
                paper_json,
                answer_key_json,
                blueprint_json,
                validation_report_json,
                acknowledged_warning_ids_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                paper_id,
                next_rev,
                raw_source,
                change_note,
                json.dumps(clean_paper),
                ans_str,
                blueprint_str,
                validation_str,
                ack_str,
            ),
        )

        # Readiness and status are always backend-derived; client overrides are ignored.
        final_status = readiness["paper_status"]
        final_export_ready = 1 if readiness["is_export_ready"] else 0

        if _table_has_column(conn, "generated_papers", "target_a4_pages"):
            conn.execute(
                """
                UPDATE generated_papers
                SET current_revision_number = ?,
                    status = ?,
                    is_export_ready = ?,
                    title = ?,
                    total_marks = ?,
                    time_allowed = ?,
                    target_a4_pages = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?;
                """,
                (
                    next_rev,
                    final_status,
                    final_export_ready,
                    final_title,
                    final_marks,
                    final_time,
                    final_target_a4_pages,
                    paper_id,
                ),
            )
        else:
            conn.execute(
                """
                UPDATE generated_papers
                SET current_revision_number = ?,
                    status = ?,
                    is_export_ready = ?,
                    title = ?,
                    total_marks = ?,
                    time_allowed = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?;
                """,
                (
                    next_rev,
                    final_status,
                    final_export_ready,
                    final_title,
                    final_marks,
                    final_time,
                    paper_id,
                ),
            )

    return get_paper(conn, paper_id)


def restore_paper_revision(
    conn: sqlite3.Connection,
    paper_id: int,
    target_revision_number: int,
    *,
    change_note: str | None = None,
) -> dict[str, Any]:
    """Restore a prior revision non-destructively by creating a brand-new revision."""
    paper_id = _validate_positive_int(paper_id, "paper_id")
    target_revision_number = _validate_positive_int(
        target_revision_number, "revision_number"
    )

    note = (
        str(change_note).strip()[:300]
        if isinstance(change_note, str) and change_note.strip()
        else f"Restored from revision {target_revision_number}"
    )

    with _write_transaction(conn):
        paper_row = conn.execute(
            "SELECT * FROM generated_papers WHERE id = ?;",
            (paper_id,),
        ).fetchone()
        if paper_row is None:
            raise NotFoundError(f"Generated paper with id {paper_id} was not found.")

        source_rev = conn.execute(
            """
            SELECT
                paper_json,
                answer_key_json,
                blueprint_json,
                validation_report_json,
                acknowledged_warning_ids_json
            FROM paper_revisions
            WHERE paper_id = ? AND revision_number = ?;
            """,
            (paper_id, target_revision_number),
        ).fetchone()
        if source_rev is None:
            raise NotFoundError(
                f"Revision {target_revision_number} for paper id {paper_id} was not found."
            )

        max_rev_row = conn.execute(
            "SELECT COALESCE(MAX(revision_number), 0) AS max_rev FROM paper_revisions WHERE paper_id = ?;",
            (paper_id,),
        ).fetchone()
        next_rev = int(max_rev_row["max_rev"]) + 1

        subject_cfg = None
        if paper_row["subject_id"] is not None:
            try:
                subject_cfg = get_subject_configuration(conn, int(paper_row["subject_id"]))
            except NotFoundError:
                subject_cfg = None

        recalc_report, readiness = evaluate_paper_content(
            _safe_json_loads(source_rev["paper_json"], {}),
            _safe_json_loads(source_rev["answer_key_json"], []),
            paper_id=paper_id,
            revision_number=next_rev,
            blueprint=_safe_json_loads(source_rev["blueprint_json"], None),
            subject_config=subject_cfg,
            paper_meta=dict(paper_row),
            acknowledged_warning_ids=_safe_json_loads(
                source_rev["acknowledged_warning_ids_json"], []
            ),
        )

        conn.execute(
            """
            INSERT INTO paper_revisions (
                paper_id,
                revision_number,
                change_source,
                change_note,
                paper_json,
                answer_key_json,
                blueprint_json,
                validation_report_json,
                acknowledged_warning_ids_json
            )
            VALUES (?, ?, 'revision_restore', ?, ?, ?, ?, ?, ?);
            """,
            (
                paper_id,
                next_rev,
                note,
                source_rev["paper_json"],
                source_rev["answer_key_json"],
                source_rev["blueprint_json"],
                json.dumps(recalc_report),
                source_rev["acknowledged_warning_ids_json"],
            ),
        )
        restored_paper_obj = _safe_json_loads(source_rev["paper_json"], {})
        restored_target_a4_pages = (
            validate_target_a4_pages(restored_paper_obj.get("target_a4_pages"), "target_a4_pages")
            if isinstance(restored_paper_obj, Mapping)
            and "target_a4_pages" in restored_paper_obj
            else None
        )
        if _table_has_column(conn, "generated_papers", "target_a4_pages"):
            conn.execute(
                """
                UPDATE generated_papers
                SET current_revision_number = ?,
                    status = ?,
                    is_export_ready = ?,
                    target_a4_pages = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?;
                """,
                (
                    next_rev,
                    readiness["paper_status"],
                    1 if readiness["is_export_ready"] else 0,
                    restored_target_a4_pages,
                    paper_id,
                ),
            )
        else:
            conn.execute(
                """
                UPDATE generated_papers
                SET current_revision_number = ?,
                    status = ?,
                    is_export_ready = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?;
                """,
                (
                    next_rev,
                    readiness["paper_status"],
                    1 if readiness["is_export_ready"] else 0,
                    paper_id,
                ),
            )

    return get_paper(conn, paper_id)


def update_paper_status(
    conn: sqlite3.Connection,
    paper_id: int,
    *,
    status: str,
    is_export_ready: bool | None = None,
) -> dict[str, Any]:
    """Update top-level paper status while ensuring export readiness stays backend-derived."""
    paper_id = _validate_positive_int(paper_id, "paper_id")
    clean_status = str(status or "").strip()
    if clean_status not in SUPPORTED_PAPER_STATUSES:
        raise ValidationError(
            f"status must be one of: {', '.join(SUPPORTED_PAPER_STATUSES)}.",
            details={"status": "Unsupported paper status."},
        )

    with _write_transaction(conn):
        existing = conn.execute(
            "SELECT * FROM generated_papers WHERE id = ?;",
            (paper_id,),
        ).fetchone()
        if existing is None:
            raise NotFoundError(f"Generated paper with id {paper_id} was not found.")

        cur_rev = conn.execute(
            """
            SELECT paper_json, answer_key_json, blueprint_json, acknowledged_warning_ids_json
            FROM paper_revisions
            WHERE paper_id = ? AND revision_number = ?;
            """,
            (paper_id, int(existing["current_revision_number"])),
        ).fetchone()
        subject_cfg = None
        if existing["subject_id"] is not None:
            try:
                subject_cfg = get_subject_configuration(conn, int(existing["subject_id"]))
            except NotFoundError:
                subject_cfg = None
        _report, readiness = evaluate_paper_content(
            _safe_json_loads(cur_rev["paper_json"], {}) if cur_rev else {},
            _safe_json_loads(cur_rev["answer_key_json"], []) if cur_rev else [],
            paper_id=paper_id,
            revision_number=int(existing["current_revision_number"]),
            blueprint=_safe_json_loads(cur_rev["blueprint_json"], None) if cur_rev else None,
            subject_config=subject_cfg,
            paper_meta=dict(existing),
            acknowledged_warning_ids=(
                _safe_json_loads(cur_rev["acknowledged_warning_ids_json"], [])
                if cur_rev
                else []
            ),
        )
        if (clean_status == "ready_for_export" or is_export_ready is True) and not readiness["is_export_ready"]:
            raise ValidationError(
                "Paper cannot be marked ready_for_export until validation passes with zero errors and acknowledged warnings.",
                details={"readiness": readiness},
            )

        conn.execute(
            """
            UPDATE generated_papers
            SET status = ?,
                is_export_ready = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?;
            """,
            (
                clean_status,
                1 if readiness["is_export_ready"] and clean_status == "ready_for_export" else 0,
                paper_id,
            ),
        )

    return _serialize_paper_metadata(_fetch_paper_row(conn, paper_id))
