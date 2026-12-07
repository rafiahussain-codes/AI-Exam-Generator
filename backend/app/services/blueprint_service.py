"""Examination Blueprint & Business Rules Engine (Phase 6.5)."""

from __future__ import annotations

import json
import math
import sqlite3
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from app.services.configuration_service import ALLOWED_DIFFICULTIES, get_paper_configuration
from app.services.exam_output_validator import SUPPORTED_DIFFICULTIES, SUPPORTED_QUESTION_TYPES
from app.services.exceptions import ValidationError
from app.services.prompt_templates import DEFAULT_QUESTION_MARKS
from app.services.vector_store_service import DEFAULT_COLLECTION_NAME, get_chroma_client, get_or_create_collection

_TIE_BREAK_ORDER: tuple[str, ...] = ("Medium", "Easy", "Hard")


@dataclass(frozen=True)
class QuestionTypeSpec:
    """Question count and per-question marks requirement for one question type within a section."""

    question_type: str
    question_count: int
    marks_per_question: int | None


@dataclass(frozen=True)
class BlueprintSection:
    """Validated examination section blueprint supporting compulsory, optional, and mixed types."""

    section_id: str
    section_title: str
    instructions: str
    question_type_specs: list[QuestionTypeSpec]
    question_types: tuple[str, ...]
    total_questions: int
    questions_to_attempt: int
    is_compulsory: bool
    section_total_marks: int | None
    section_printed_marks: int | None
    chapter_constraints: list[str] = field(default_factory=list)

    def to_prompt_dict(self) -> dict[str, Any]:
        return {
            "section_id": self.section_id,
            "section_title": self.section_title,
            "instructions": self.instructions,
            "question_types": list(self.question_types),
            "question_type_specs": [
                {
                    "question_type": s.question_type,
                    "question_count": s.question_count,
                    "marks_per_question": s.marks_per_question,
                }
                for s in self.question_type_specs
            ],
            "total_questions": self.total_questions,
            "questions_to_attempt": self.questions_to_attempt,
            "is_compulsory": self.is_compulsory,
            "section_total_marks": self.section_total_marks,
            "section_printed_marks": self.section_printed_marks,
            "chapter_constraints": list(self.chapter_constraints),
        }


@dataclass(frozen=True)
class ExaminationBlueprint:
    """Authoritative pre-generation examination blueprint distinguishing saved vs supplied data."""

    source_mode: str
    config_id: int | None
    class_id: int | None
    class_name: str
    subject_id: int | None
    subject_name: str
    curriculum_id: int | None
    curriculum: str
    examination_pattern: str
    examination_title: str
    total_marks: int | None
    total_printed_marks: int | None
    duration_minutes: int
    difficulty_level: str
    difficulty_targets: dict[str, int] | None
    total_printed_questions: int
    total_questions_to_attempt: int
    sections: list[BlueprintSection]
    chapters_or_topics: list[str] = field(default_factory=list)
    selected_chapter_ids: list[int] = field(default_factory=list)
    instructions: str = ""
    custom_instructions: str = ""
    saved_configuration_fields: dict[str, Any] = field(default_factory=dict)
    supplied_blueprint_overrides: dict[str, Any] = field(default_factory=dict)
    chapter_validation_status: str = "unverified_no_chapters_table"
    warnings: list[str] = field(default_factory=list)
    marks_optional: bool = False


@dataclass(frozen=True)
class BlueprintValidationResult:
    """Result of comparing a Phase 6.4 validated exam JSON against an ExaminationBlueprint."""

    is_valid: bool
    errors: list[dict[str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    summary: dict[str, Any] = field(default_factory=dict)


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _resolve_difficulty_targets(
    difficulty_level: str,
    raw_dist: Any,
    total_printed_questions: int,
    errors: dict[str, str],
) -> dict[str, int] | None:
    """Resolve and validate difficulty counts across ALL printed questions using Largest Remainder rounding."""
    if raw_dist is None:
        if difficulty_level in SUPPORTED_DIFFICULTIES:
            return {
                d: (total_printed_questions if d == difficulty_level else 0)
                for d in SUPPORTED_DIFFICULTIES
            }
        return None

    if not isinstance(raw_dist, Mapping):
        errors["difficulty_distribution"] = "difficulty_distribution must be a mapping of Easy/Medium/Hard."
        return None

    unknown_keys = set(raw_dist.keys()) - set(SUPPORTED_DIFFICULTIES)
    if unknown_keys:
        errors["difficulty_distribution"] = f"Unsupported difficulty keys: {', '.join(sorted(unknown_keys))}."
        return None

    values: dict[str, float] = {}
    for d in SUPPORTED_DIFFICULTIES:
        val = raw_dist.get(d, 0)
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)) or float(val) < 0:
            errors["difficulty_distribution"] = f"difficulty_distribution.{d} must be a non-negative number."
            return None
        values[d] = float(val)

    # Contradiction check against strict single difficulty_level
    if difficulty_level in SUPPORTED_DIFFICULTIES:
        other_sum = sum(v for k, v in values.items() if k != difficulty_level)
        if other_sum > 0:
            errors["difficulty_distribution"] = (
                f"difficulty_distribution assigns non-zero questions to other difficulties while difficulty_level='{difficulty_level}'."
            )
            return None

    val_sum = sum(values.values())
    if val_sum <= 0:
        errors["difficulty_distribution"] = "difficulty_distribution values must sum to more than 0."
        return None

    # Exact integer count mode when all inputs are ints summing to total_printed_questions (when != 100 or matches counts)
    all_int = all(_is_strict_int(raw_dist.get(d, 0)) for d in SUPPORTED_DIFFICULTIES)
    if all_int and int(val_sum) == total_printed_questions and total_printed_questions != 100:
        return {d: int(values[d]) for d in SUPPORTED_DIFFICULTIES}

    # Percentage mode: sum must equal 100.0 -> Largest Remainder (Hamilton) rounding across ALL printed questions
    if abs(val_sum - 100.0) <= 1e-6:
        exact_quotas = {d: (values[d] / 100.0) * total_printed_questions for d in SUPPORTED_DIFFICULTIES}
        floored = {d: math.floor(exact_quotas[d]) for d in SUPPORTED_DIFFICULTIES}
        remainder_count = total_printed_questions - sum(floored.values())
        ranked = sorted(
            SUPPORTED_DIFFICULTIES,
            key=lambda d: (-(exact_quotas[d] - floored[d]), _TIE_BREAK_ORDER.index(d)),
        )
        for d in ranked[:remainder_count]:
            floored[d] += 1
        return floored

    errors["difficulty_distribution"] = (
        f"difficulty_distribution must either specify exact integer counts summing to {total_printed_questions} "
        f"or percentages summing to 100 (got {val_sum})."
    )
    return None


def _synthesize_sections_from_counts(
    raw: Mapping[str, Any],
    errors: dict[str, str],
    *,
    marks_optional: bool = False,
) -> list[dict[str, Any]]:
    """Convert flat saved counts (mcq_count, short_question_count, long_question_count, numerical_count) into sections."""
    marks_override = raw.get("section_marks") or raw.get("marks_per_question") or {}
    if not isinstance(marks_override, Mapping):
        errors["section_marks"] = "section_marks must be a mapping."
        return []

    marks_cfg: dict[str, int | None] = (
        {k: None for k in DEFAULT_QUESTION_MARKS}
        if marks_optional
        else {**DEFAULT_QUESTION_MARKS}
    )
    for k in DEFAULT_QUESTION_MARKS:
        if k in marks_override and marks_override[k] is not None:
            v = marks_override[k]
            if not _is_strict_int(v) or v <= 0:
                errors[f"section_marks.{k}"] = f"{k} must be a positive integer."
                return []
            marks_cfg[k] = int(v)

    defs = [
        ("SEC-A", "Section A — Objective (MCQs)", "mcq", "mcq_count", "mcq_marks", "Attempt all MCQs."),
        ("SEC-B", "Section B — Short Questions", "short", "short_question_count", "short_marks", "Attempt all short questions."),
        ("SEC-C", "Section C — Long Questions", "long", "long_question_count", "long_marks", "Attempt all long questions."),
        ("SEC-D", "Section D — Numerical Problems", "numerical", "numerical_count", "numerical_marks", "Show complete numerical working."),
    ]
    sections: list[dict[str, Any]] = []
    for sec_id, sec_title, qtype, count_key, mark_key, instr in defs:
        raw_count = raw.get(count_key, 0)
        if not _is_strict_int(raw_count) or raw_count < 0:
            errors[count_key] = f"{count_key} must be a non-negative integer."
            continue
        if raw_count > 0:
            sections.append(
                {
                    "section_id": sec_id,
                    "section_title": sec_title,
                    "instructions": instr,
                    "is_compulsory": True,
                    "questions_to_attempt": raw_count,
                    "question_type_specs": [
                        {
                            "question_type": qtype,
                            "question_count": raw_count,
                            "marks_per_question": marks_cfg[mark_key],
                        }
                    ],
                }
            )
    if not sections:
        errors["sections"] = "At least one section or positive question count is required."
    return sections


def _parse_section_spec(
    idx: int,
    raw_sec: Any,
    errors: dict[str, str],
) -> BlueprintSection | None:
    path = f"sections[{idx}]"
    if not isinstance(raw_sec, Mapping):
        errors[path] = "Section must be a mapping."
        return None

    sec_id = str(raw_sec.get("section_id") or "").strip()
    sec_title = str(raw_sec.get("section_title") or "").strip()
    instr = str(raw_sec.get("instructions") or "").strip()
    if not sec_id:
        errors[f"{path}.section_id"] = "section_id is required."
    if not sec_title:
        errors[f"{path}.section_title"] = "section_title is required."

    # Support either explicit question_type_specs OR single-type shorthand (question_type/question_types + total_questions/question_count + marks_per_question)
    raw_specs = raw_sec.get("question_type_specs")
    parsed_specs: list[QuestionTypeSpec] = []
    if raw_specs is not None:
        if not isinstance(raw_specs, list) or not raw_specs:
            errors[f"{path}.question_type_specs"] = "question_type_specs must be a non-empty list."
            return None
        seen_types: set[str] = set()
        for t_idx, ts in enumerate(raw_specs):
            t_path = f"{path}.question_type_specs[{t_idx}]"
            if not isinstance(ts, Mapping):
                errors[t_path] = "Each question_type_spec must be a mapping."
                continue
            qtype = str(ts.get("question_type") or "").strip()
            qcount = ts.get("question_count")
            qmarks = ts.get("marks_per_question")
            if qtype not in SUPPORTED_QUESTION_TYPES:
                errors[f"{t_path}.question_type"] = f"Unsupported question_type '{qtype}'."
            elif qtype in seen_types:
                errors[f"{t_path}.question_type"] = f"Duplicate question_type '{qtype}' inside section '{sec_id}'."
            seen_types.add(qtype)

            if not _is_strict_int(qcount) or qcount <= 0:
                errors[f"{t_path}.question_count"] = "question_count must be a positive integer."
            if qmarks is not None and (not _is_strict_int(qmarks) or qmarks <= 0):
                errors[f"{t_path}.marks_per_question"] = "marks_per_question must be a positive integer."
            if (
                qtype in SUPPORTED_QUESTION_TYPES
                and _is_strict_int(qcount) and qcount > 0
                and (qmarks is None or (_is_strict_int(qmarks) and qmarks > 0))
            ):
                parsed_specs.append(
                    QuestionTypeSpec(qtype, int(qcount), int(qmarks) if qmarks is not None else None)
                )
    else:
        qtype = str(raw_sec.get("question_type") or "").strip()
        qtypes_list = raw_sec.get("question_types")
        if qtypes_list is not None:
            if not isinstance(qtypes_list, list) or len(qtypes_list) != 1:
                errors[f"{path}.question_types"] = "Provide question_type_specs when mixing multiple question types."
                return None
            qtype = str(qtypes_list[0]).strip()
        qcount = raw_sec.get("total_questions", raw_sec.get("question_count"))
        qmarks = raw_sec.get("marks_per_question")
        if qtype not in SUPPORTED_QUESTION_TYPES:
            errors[f"{path}.question_type"] = f"Unsupported question_type '{qtype}'."
        if not _is_strict_int(qcount) or qcount <= 0:
            errors[f"{path}.total_questions"] = "total_questions must be a positive integer."
        if qmarks is not None and (not _is_strict_int(qmarks) or qmarks <= 0):
            errors[f"{path}.marks_per_question"] = "marks_per_question must be a positive integer."
        if (
            qtype in SUPPORTED_QUESTION_TYPES
            and _is_strict_int(qcount) and qcount > 0
            and (qmarks is None or (_is_strict_int(qmarks) and qmarks > 0))
        ):
            parsed_specs.append(
                QuestionTypeSpec(qtype, int(qcount), int(qmarks) if qmarks is not None else None)
            )

    if not parsed_specs:
        return None

    total_questions = sum(s.question_count for s in parsed_specs)
    all_unmarked = all(s.marks_per_question is None for s in parsed_specs)
    any_unmarked = any(s.marks_per_question is None for s in parsed_specs)
    if any_unmarked and not all_unmarked:
        errors[f"{path}.marks_per_question"] = "Cannot mix marked and unmarked question types in the same section."
        return None
    printed_marks: int | None = (
        None
        if all_unmarked
        else sum(s.question_count * int(s.marks_per_question or 0) for s in parsed_specs)
    )

    is_compulsory_raw = raw_sec.get("is_compulsory", True)
    if not isinstance(is_compulsory_raw, bool):
        errors[f"{path}.is_compulsory"] = "is_compulsory must be a boolean."
        return None
    is_compulsory = is_compulsory_raw

    q_attempt = raw_sec.get("questions_to_attempt", total_questions)
    if not _is_strict_int(q_attempt) or q_attempt <= 0 or q_attempt > total_questions:
        errors[f"{path}.questions_to_attempt"] = (
            f"questions_to_attempt ({q_attempt}) must be between 1 and total_questions ({total_questions})."
        )
        return None

    if is_compulsory and q_attempt != total_questions:
        errors[f"{path}.questions_to_attempt"] = (
            f"Compulsory section '{sec_id}' must attempt all {total_questions} questions (got questions_to_attempt={q_attempt})."
        )
        return None

    if all_unmarked:
        computed_section_marks: int | None = None
    else:
        distinct_marks = {int(s.marks_per_question or 0) for s in parsed_specs}
        if q_attempt < total_questions and len(distinct_marks) > 1:
            errors[f"{path}.questions_to_attempt"] = (
                f"Optional section '{sec_id}' has unequal marks per question type {sorted(distinct_marks)}; "
                "student-attempted total marks would be ambiguous."
            )
            return None

        if q_attempt == total_questions:
            computed_section_marks = printed_marks
        else:
            computed_section_marks = q_attempt * next(iter(distinct_marks))

    explicit_sec_marks = raw_sec.get("section_total_marks", raw_sec.get("section_marks"))
    if explicit_sec_marks is not None:
        if not _is_strict_int(explicit_sec_marks) or int(explicit_sec_marks) != computed_section_marks:
            errors[f"{path}.section_total_marks"] = (
                f"Section '{sec_id}' total attempted marks ({explicit_sec_marks}) does not match "
                f"computed attempted marks ({computed_section_marks}; printed={printed_marks})."
            )
            return None

    chap_raw = raw_sec.get("chapter_constraints") or []
    chaps = [str(c).strip() for c in chap_raw if str(c).strip()] if isinstance(chap_raw, list) else []

    return BlueprintSection(
        section_id=sec_id,
        section_title=sec_title,
        instructions=instr,
        question_type_specs=parsed_specs,
        question_types=tuple(s.question_type for s in parsed_specs),
        total_questions=total_questions,
        questions_to_attempt=q_attempt,
        is_compulsory=is_compulsory,
        section_total_marks=computed_section_marks,
        section_printed_marks=printed_marks,
        chapter_constraints=chaps,
    )


def _validate_chapter_metadata_ownership(
    conn: sqlite3.Connection | None,
    *,
    class_id: int | None,
    subject_id: int | None,
    curriculum_id: int | None,
    selected_chapter_ids: list[int],
    chapter_names: list[str],
    app_config: Mapping[str, Any] | None,
    errors: dict[str, str],
    warnings: list[str],
) -> str:
    """Validate chapter ownership against SQLite/ChromaDB where metadata exists; never fabricate tables."""
    if conn is None:
        if selected_chapter_ids or chapter_names:
            warnings.append("Chapter ownership could not be verified because no database connection was provided.")
        return "unverified_no_db"

    has_chapters_table = bool(
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='document_chapters';"
        ).fetchone()
    )
    if selected_chapter_ids:
        if has_chapters_table:
            placeholders = ",".join("?" for _ in selected_chapter_ids)
            chap_rows = conn.execute(
                f"SELECT id, class_id, subject_id, curriculum_id, chapter_title FROM document_chapters WHERE id IN ({placeholders});",
                tuple(selected_chapter_ids),
            ).fetchall()
            if chap_rows:
                wrong = [
                    dict(r) for r in chap_rows
                    if (class_id and int(r["class_id"]) != class_id)
                    or (subject_id and int(r["subject_id"]) != subject_id)
                    or (curriculum_id and int(r["curriculum_id"]) != curriculum_id)
                ]
                if wrong:
                    errors["selected_chapter_ids"] = (
                        f"Selected chapter ID(s) {[w['id'] for w in wrong]} belong to a different Class, Subject, or Curriculum."
                    )
                    return "failed_cross_scope"
            else:
                warnings.append(
                    "Numeric selected_chapter_ids did not match extracted document_chapters rows in SQLite."
                )
        else:
            warnings.append(
                "Numeric selected_chapter_ids cannot be validated because no document_chapters table exists in SQLite."
            )

    if not chapter_names:
        return "verified_selected_chapter_ids" if (selected_chapter_ids and has_chapters_table and not warnings) else (
            "no_chapter_constraints" if has_chapters_table else "unverified_no_chapters_table"
        )

    # Check extracted SQLite document_chapters table for chapter ownership
    if has_chapters_table and class_id and subject_id:
        verified_sql = False
        for chap in chapter_names:
            norm = chap.strip().lower()
            rows = conn.execute(
                """
                SELECT class_id, subject_id, curriculum_id
                FROM document_chapters
                WHERE normalized_label = ? OR LOWER(chapter_title) LIKE ?;
                """,
                (norm, f"%{norm}%"),
            ).fetchall()
            if rows:
                verified_sql = True
                matching = any(
                    int(r["class_id"]) == class_id
                    and int(r["subject_id"]) == subject_id
                    and (curriculum_id is None or int(r["curriculum_id"]) == curriculum_id)
                    for r in rows
                )
                if not matching:
                    errors["chapters_or_topics"] = (
                        f"Requested chapter '{chap}' belongs to another class/subject/curriculum in stored document chapters."
                    )
                    return "failed_cross_scope"
        if verified_sql:
            return "verified_against_document_chapters"

    # Check indexed ChromaDB metadata when vector_store is configured so cross-class chapter mismatches are caught
    if app_config and app_config.get("VECTOR_STORE_DIR") and class_id and subject_id:
        try:
            client = get_chroma_client(
                app_config["VECTOR_STORE_DIR"],
                anonymized_telemetry=bool(app_config.get("CHROMA_ANONYMIZED_TELEMETRY", False)),
            )
            col = get_or_create_collection(
                client, str(app_config.get("CHROMA_COLLECTION_NAME") or DEFAULT_COLLECTION_NAME)
            )
            if col.count() > 0:
                verified_any = False
                for chap in chapter_names:
                    norm_chap = chap.split(":", 1)[0].strip() if ":" in chap else chap
                    candidates = list(dict.fromkeys([chap, norm_chap]))
                    found_records: list[dict[str, Any]] = []
                    for cand in candidates:
                        got = col.get(where={"chapter": cand}, include=["metadatas"])
                        found_records.extend(got.get("metadatas") or [])
                    if found_records:
                        verified_any = True
                        matching_scope = any(
                            m.get("class_id") == class_id and m.get("subject_id") == subject_id
                            for m in found_records
                            if isinstance(m, dict)
                        )
                        if not matching_scope:
                            errors["chapters_or_topics"] = (
                                f"Requested chapter '{chap}' belongs to another class/subject in indexed documents and not Class ID {class_id} / Subject ID {subject_id}."
                            )
                            return "failed_cross_scope"
                if verified_any:
                    return "verified_against_indexed_metadata"
        except Exception:
            pass

    warnings.append(
        "Chapter/topic constraints have no structured chapter records or indexed chunk chapter tags in this scope; "
        "strict chapter ownership cannot be verified automatically."
    )
    return "unverified_no_chapter_metadata"


def build_examination_blueprint(
    raw_input: Mapping[str, Any] | None = None,
    *,
    conn: sqlite3.Connection | None = None,
    config_id: int | None = None,
    overrides: Mapping[str, Any] | None = None,
    app_config: Mapping[str, Any] | None = None,
) -> ExaminationBlueprint:
    """Build and validate a complete ExaminationBlueprint from raw input and/or saved paper_configurations."""
    saved_fields: dict[str, Any] = {}
    supplied_overrides: dict[str, Any] = dict(overrides or {})

    if config_id is not None:
        if conn is None:
            raise ValidationError("SQLite database connection is required when loading config_id.")
        loaded = get_paper_configuration(conn, config_id)
        saved_fields = dict(loaded)
        merged: dict[str, Any] = {**loaded, **(dict(raw_input or {})), **supplied_overrides}
        if supplied_overrides or (raw_input and any(k in raw_input for k in ("sections", "section_marks", "difficulty_distribution"))):
            source_mode = "saved_configuration_with_overrides"
        else:
            source_mode = "saved_configuration"
    else:
        if not isinstance(raw_input, Mapping):
            raise ValidationError("Blueprint input mapping is required when config_id is omitted.")
        merged = {**dict(raw_input), **supplied_overrides}
        source_mode = "custom_blueprint"

    errors: dict[str, str] = {}
    warnings: list[str] = []

    class_id = merged.get("class_id")
    subject_id = merged.get("subject_id")
    curriculum_id = merged.get("curriculum_id")

    class_name = str(merged.get("class_name") or "").strip()
    subject_name = str(merged.get("subject_name") or "").strip()
    curriculum = str(merged.get("curriculum") or merged.get("curriculum_name") or merged.get("curriculum_code") or "").strip()
    pattern = str(merged.get("examination_pattern") or merged.get("pattern_name") or merged.get("pattern_code") or "").strip()
    title = str(merged.get("examination_title") or merged.get("title") or "").strip()

    for req_name, req_val in (
        ("class_name", class_name),
        ("subject_name", subject_name),
        ("curriculum", curriculum),
        ("examination_pattern", pattern),
        ("examination_title", title),
    ):
        if not req_val:
            errors[req_name] = f"{req_name} is required."

    total_marks = merged.get("total_marks")
    marks_optional = total_marks is None or (
        isinstance(total_marks, str) and not total_marks.strip()
    )
    if marks_optional:
        total_marks_int: int | None = None
    elif not _is_strict_int(total_marks) or total_marks <= 0 or total_marks > 500:
        errors["total_marks"] = "total_marks must be an integer between 1 and 500."
        total_marks_int = 0
    else:
        total_marks_int = int(total_marks)

    duration_val = merged.get("duration_minutes", merged.get("time_allowed_minutes"))
    if not _is_strict_int(duration_val) or duration_val < 5 or duration_val > 360:
        errors["duration_minutes"] = "duration_minutes must be between 5 and 360."
        duration_int = 0
    else:
        duration_int = int(duration_val)

    diff_level = str(merged.get("difficulty_level") or "").strip()
    if diff_level not in ALLOWED_DIFFICULTIES:
        errors["difficulty_level"] = f"difficulty_level must be one of: {', '.join(ALLOWED_DIFFICULTIES)}."
        diff_level = "Mixed"

    raw_sections = merged.get("sections")
    if raw_sections is None:
        raw_sections = _synthesize_sections_from_counts(
            merged, errors, marks_optional=marks_optional
        )
    elif not isinstance(raw_sections, list) or not raw_sections:
        errors["sections"] = "sections must be a non-empty list."
        raw_sections = []

    parsed_sections: list[BlueprintSection] = []
    seen_sec_ids: set[str] = set()
    for idx, rs in enumerate(raw_sections):
        sec = _parse_section_spec(idx, rs, errors)
        if sec is not None:
            if sec.section_id in seen_sec_ids:
                errors[f"sections[{idx}].section_id"] = f"Duplicate section_id '{sec.section_id}'."
            seen_sec_ids.add(sec.section_id)
            parsed_sections.append(sec)

    total_attempted_marks: int | None = (
        None
        if marks_optional
        else sum(int(s.section_total_marks or 0) for s in parsed_sections)
    )
    total_printed_marks: int | None = (
        None
        if marks_optional
        else sum(int(s.section_printed_marks or 0) for s in parsed_sections)
    )
    total_printed_q = sum(s.total_questions for s in parsed_sections)
    total_attempt_q = sum(s.questions_to_attempt for s in parsed_sections)

    if (
        not marks_optional
        and parsed_sections
        and total_marks_int is not None
        and total_marks_int > 0
        and total_attempted_marks != total_marks_int
    ):
        errors["total_marks"] = (
            f"Blueprint total_marks ({total_marks_int}) does not equal sum of section attempted marks ({total_attempted_marks}; "
            f"total printed marks={total_printed_marks})."
        )

    difficulty_targets = None
    if total_printed_q > 0:
        difficulty_targets = _resolve_difficulty_targets(
            diff_level,
            merged.get("difficulty_distribution"),
            total_printed_q,
            errors,
        )

    selected_chap_ids_raw = merged.get("selected_chapter_ids") or []
    selected_chap_ids = [int(x) for x in selected_chap_ids_raw if _is_strict_int(x)] if isinstance(selected_chap_ids_raw, list) else []
    topics_raw = merged.get("chapters_or_topics") or []
    chapters_or_topics = [str(t).strip() for t in topics_raw if str(t).strip()] if isinstance(topics_raw, list) else []
    all_chapter_constraints = list(
        dict.fromkeys(
            chapters_or_topics + [c for s in parsed_sections for c in s.chapter_constraints]
        )
    )

    chapter_status = _validate_chapter_metadata_ownership(
        conn,
        class_id=int(class_id) if _is_strict_int(class_id) else None,
        subject_id=int(subject_id) if _is_strict_int(subject_id) else None,
        curriculum_id=int(curriculum_id) if _is_strict_int(curriculum_id) else None,
        selected_chapter_ids=selected_chap_ids,
        chapter_names=all_chapter_constraints,
        app_config=app_config,
        errors=errors,
        warnings=warnings,
    )

    if errors:
        raise ValidationError(
            "Invalid examination blueprint configuration: " + "; ".join(f"{k}: {v}" for k, v in errors.items()),
            details=errors,
        )

    blueprint = ExaminationBlueprint(
        source_mode=source_mode,
        config_id=config_id,
        class_id=int(class_id) if _is_strict_int(class_id) else None,
        class_name=class_name,
        subject_id=int(subject_id) if _is_strict_int(subject_id) else None,
        subject_name=subject_name,
        curriculum_id=int(curriculum_id) if _is_strict_int(curriculum_id) else None,
        curriculum=curriculum,
        examination_pattern=pattern,
        examination_title=title,
        total_marks=total_marks_int,
        total_printed_marks=total_printed_marks,
        duration_minutes=duration_int,
        difficulty_level=diff_level,
        difficulty_targets=difficulty_targets,
        total_printed_questions=total_printed_q,
        total_questions_to_attempt=total_attempt_q,
        sections=parsed_sections,
        chapters_or_topics=chapters_or_topics,
        selected_chapter_ids=selected_chap_ids,
        instructions=str(merged.get("instructions") or "").strip(),
        custom_instructions=str(merged.get("custom_instructions") or "").strip(),
        saved_configuration_fields=saved_fields,
        supplied_blueprint_overrides=supplied_overrides,
        chapter_validation_status=chapter_status,
        warnings=warnings,
        marks_optional=marks_optional,
    )
    validate_examination_blueprint(blueprint)
    return blueprint


def validate_examination_blueprint(blueprint: ExaminationBlueprint) -> None:
    """Verify invariants on a constructed ExaminationBlueprint instance."""
    if not blueprint.sections:
        raise ValidationError("Blueprint must include at least one section.")
    if not blueprint.marks_optional and (blueprint.total_marks is None or blueprint.total_marks <= 0):
        raise ValidationError("Blueprint total_marks must be positive.")
    if not blueprint.marks_optional and blueprint.total_marks is not None:
        attempted_sum = sum(int(s.section_total_marks or 0) for s in blueprint.sections)
        if attempted_sum != blueprint.total_marks:
            raise ValidationError(
                f"Blueprint section attempted marks ({attempted_sum}) must equal total_marks ({blueprint.total_marks})."
            )
    if blueprint.difficulty_targets is not None:
        if sum(blueprint.difficulty_targets.values()) != blueprint.total_printed_questions:
            raise ValidationError("Blueprint difficulty_targets sum must equal total_printed_questions.")


def validate_exam_against_blueprint(
    exam_data: Mapping[str, Any],
    blueprint: ExaminationBlueprint,
) -> BlueprintValidationResult:
    """Verify that Phase 6.4 validated exam JSON satisfies every Phase 6.5 blueprint constraint."""
    errors: list[dict[str, str]] = []
    warnings: list[str] = []

    def _bp_err(path: str, code: str, message: str) -> None:
        errors.append({"stage": "blueprint_validation", "path": path, "code": code, "message": message})

    if exam_data.get("total_marks") != blueprint.total_marks:
        _bp_err(
            "$.total_marks",
            "total_marks_mismatch",
            f"Generated total_marks ({exam_data.get('total_marks')}) does not match blueprint ({blueprint.total_marks}).",
        )
    if exam_data.get("time_allowed_minutes") != blueprint.duration_minutes:
        _bp_err(
            "$.time_allowed_minutes",
            "duration_mismatch",
            f"Generated time_allowed_minutes ({exam_data.get('time_allowed_minutes')}) does not match blueprint ({blueprint.duration_minutes}).",
        )

    out_sections = {sec["section_id"]: sec for sec in exam_data.get("sections", []) if isinstance(sec, Mapping)}
    all_questions = [q for q in exam_data.get("questions", []) if isinstance(q, Mapping)]

    if len(out_sections) != len(blueprint.sections):
        _bp_err(
            "$.sections",
            "section_count_mismatch",
            f"Expected {len(blueprint.sections)} sections, got {len(out_sections)}.",
        )

    questions_by_section: dict[str, list[Mapping[str, Any]]] = {}
    for q in all_questions:
        sid = str(q.get("section_id") or "").strip()
        questions_by_section.setdefault(sid, []).append(q)

    # Reject questions referencing sections outside blueprint
    extra_q_secs = set(questions_by_section.keys()) - {s.section_id for s in blueprint.sections}
    for extra_sid in sorted(extra_q_secs):
        _bp_err(
            "$.questions",
            "unmapped_section_questions",
            f"Questions assigned to unknown or unconfigured section_id '{extra_sid}'.",
        )

    for bp_sec in blueprint.sections:
        out_sec = out_sections.get(bp_sec.section_id)
        if out_sec is None:
            _bp_err("$.sections", "missing_blueprint_section", f"Missing required section '{bp_sec.section_id}'.")
            continue

    if not blueprint.marks_optional and blueprint.total_marks is not None:
        if out_sec.get("section_marks") != bp_sec.section_total_marks:
            _bp_err(
                f"$.sections[{bp_sec.section_id}].section_marks",
                "section_marks_mismatch",
                f"Section '{bp_sec.section_id}' marks ({out_sec.get('section_marks')}) must equal attempted marks ({bp_sec.section_total_marks}).",
            )

        expected_sec_type = bp_sec.question_types[0] if len(bp_sec.question_types) == 1 else "mixed"
        if out_sec.get("question_type") != expected_sec_type:
            _bp_err(
                f"$.sections[{bp_sec.section_id}].question_type",
                "section_question_type_mismatch",
                f"Section '{bp_sec.section_id}' question_type must be '{expected_sec_type}' (got '{out_sec.get('question_type')}').",
            )

        sec_qs = questions_by_section.get(bp_sec.section_id, [])
        if len(sec_qs) != bp_sec.total_questions:
            _bp_err(
                f"$.sections[{bp_sec.section_id}].questions",
                "section_question_count_mismatch",
                f"Section '{bp_sec.section_id}' requires {bp_sec.total_questions} printed questions, got {len(sec_qs)}.",
            )

        # Exact per-type question count and per-type marks verification
        spec_by_type = {s.question_type: s for s in bp_sec.question_type_specs}
        actual_counts = Counter(str(q.get("question_type") or "") for q in sec_qs)

        for q in sec_qs:
            qt = str(q.get("question_type") or "")
            if qt not in spec_by_type:
                _bp_err(
                    f"$.questions[{q.get('question_id')}].question_type",
                    "disallowed_section_question_type",
                    f"Question '{q.get('question_id')}' uses type '{qt}' not allowed in '{bp_sec.section_id}' ({sorted(spec_by_type.keys())}).",
                )
            elif (
                spec_by_type[qt].marks_per_question is not None
                and q.get("marks") != spec_by_type[qt].marks_per_question
            ):
                _bp_err(
                    f"$.questions[{q.get('question_id')}].marks",
                    "question_marks_mismatch",
                    f"Question '{q.get('question_id')}' ({qt}) has marks={q.get('marks')}, expected {spec_by_type[qt].marks_per_question}.",
                )

        for req_type, spec in spec_by_type.items():
            if actual_counts.get(req_type, 0) != spec.question_count:
                _bp_err(
                    f"$.sections[{bp_sec.section_id}]",
                    "type_count_mismatch",
                    f"Section '{bp_sec.section_id}' requires {spec.question_count} '{req_type}' questions, got {actual_counts.get(req_type, 0)}.",
                )

    # Sum of section attempted marks across all blueprint sections must equal total_marks
    if not blueprint.marks_optional and blueprint.total_marks is not None:
        actual_attempted_total = sum(
            float(out_sections[s.section_id]["section_marks"])
            for s in blueprint.sections
            if s.section_id in out_sections and isinstance(out_sections[s.section_id].get("section_marks"), (int, float))
        )
        if abs(actual_attempted_total - blueprint.total_marks) > 1e-6:
            _bp_err(
                "$.sections",
                "sections_sum_mismatch",
                f"Sum of section attempted marks ({actual_attempted_total}) != total_marks ({blueprint.total_marks}).",
            )

    # Difficulty distribution check across all printed questions
    actual_diff_counts = Counter(str(q.get("difficulty_level") or "") for q in all_questions)
    if blueprint.difficulty_targets is not None:
        for d_name, target_cnt in blueprint.difficulty_targets.items():
            got_cnt = actual_diff_counts.get(d_name, 0)
            if got_cnt != target_cnt:
                _bp_err(
                    "$.questions.difficulty_level",
                    "difficulty_distribution_mismatch",
                    f"Expected {target_cnt} '{d_name}' printed questions, got {got_cnt}.",
                )

    return BlueprintValidationResult(
        is_valid=(len(errors) == 0),
        errors=errors,
        warnings=warnings,
        summary={
            "total_printed_questions": len(all_questions),
            "expected_printed_questions": blueprint.total_printed_questions,
            "attempted_marks": actual_attempted_total,
            "expected_attempted_marks": blueprint.total_marks,
            "difficulty_actual": {d: actual_diff_counts.get(d, 0) for d in SUPPORTED_DIFFICULTIES},
            "difficulty_target": blueprint.difficulty_targets,
        },
    )
