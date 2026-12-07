"""Phase 6.6 Paper Generation API request parsing, orchestration, and response serialization."""

from __future__ import annotations

import copy
import logging
import math
import sqlite3
import time
from collections.abc import Mapping
from typing import Any

from app.services.blueprint_service import (
    ExaminationBlueprint,
    build_examination_blueprint,
)
from app.services.exam_generation_service import (
    BlueprintExamGenerationResult,
    generate_blueprint_validated_exam,
)
from app.services.exceptions import ApiError, LLMError, ValidationError
from app.services.llm_service import get_llm_provider_from_config
from app.services.paper_history_service import (
    create_generated_paper_record,
    validate_target_a4_pages,
)
from app.services.template_service import validate_selected_template
from app.services.token_budget_service import save_usage_summary

logger = logging.getLogger(__name__)

ALLOWED_GENERATE_FIELDS: frozenset[str] = frozenset(
    {
        "config_id",
        "blueprint",
        "overrides",
        "template_id",
        "custom_instructions",
        "allow_supplementary_only",
        "use_syllabus_retrieval",
        "max_distance",
        "syllabus_top_k",
        "textbook_top_k",
        "supplementary_top_k",
        "max_validation_retries",
        "temperature",
        "max_output_tokens",
        "target_a4_pages",
    }
)

ALLOWED_OVERRIDE_FIELDS: frozenset[str] = frozenset(
    {
        "section_marks",
        "marks_per_question",
        "difficulty_distribution",
        "chapters_or_topics",
        "selected_chapter_ids",
        "sections",
        "total_marks",
        "duration_minutes",
        "time_allowed_minutes",
        "difficulty_level",
        "mcq_count",
        "short_question_count",
        "long_question_count",
        "numerical_count",
        "instructions",
        "custom_instructions",
        "examination_title",
        "target_a4_pages",
    }
)

_RETRIEVAL_INPUT_KEYS: tuple[str, ...] = (
    "allow_supplementary_only",
    "max_distance",
    "syllabus_top_k",
    "textbook_top_k",
    "supplementary_top_k",
)


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _parse_bool_option(value: Any, field: str, errors: dict[str, str], *, default: bool) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        errors[field] = f"{field} must be a boolean."
        return default
    return value


def _parse_optional_int_range(
    value: Any,
    field: str,
    errors: dict[str, str],
    *,
    min_value: int,
    max_value: int,
) -> int | None:
    if value is None:
        return None
    if not _is_strict_int(value) or value < min_value or value > max_value:
        errors[field] = f"{field} must be an integer between {min_value} and {max_value}."
        return None
    return int(value)


def _parse_optional_float_range(
    value: Any,
    field: str,
    errors: dict[str, str],
    *,
    min_value: float,
    max_value: float,
    min_exclusive: bool = False,
) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        errors[field] = f"{field} must be a number."
        return None
    num = float(value)
    if not math.isfinite(num):
        errors[field] = f"{field} must be a finite number."
        return None
    if (min_exclusive and num <= min_value) or (not min_exclusive and num < min_value) or num > max_value:
        op = ">" if min_exclusive else ">="
        errors[field] = f"{field} must be {op} {min_value} and <= {max_value}."
        return None
    return num


def parse_exam_generation_request(
    payload: Any,
    *,
    max_retrieval_top_k: int = 25,
) -> dict[str, Any]:
    """Strictly validate POST /api/exams/generate JSON request payload."""
    if not isinstance(payload, Mapping):
        raise ValidationError("Request body must be a valid JSON object.")

    unsupported = sorted(set(payload.keys()) - ALLOWED_GENERATE_FIELDS)
    if unsupported:
        raise ValidationError(
            f"Unsupported request field(s): {', '.join(unsupported)}.",
            details={"unsupported_fields": unsupported},
        )

    errors: dict[str, str] = {}

    has_config_id = payload.get("config_id") is not None
    has_blueprint = payload.get("blueprint") is not None
    if not has_config_id and not has_blueprint:
        errors["target"] = "Provide either 'config_id' or 'blueprint'."
    elif has_config_id and has_blueprint:
        errors["target"] = "Provide either 'config_id' or 'blueprint', not both."

    config_id: int | None = None
    if has_config_id:
        config_id = _parse_optional_int_range(
            payload.get("config_id"),
            "config_id",
            errors,
            min_value=1,
            max_value=1_000_000_000,
        )

    blueprint_input: dict[str, Any] | None = None
    if has_blueprint:
        raw_bp = payload.get("blueprint")
        if not isinstance(raw_bp, Mapping):
            errors["blueprint"] = "blueprint must be a JSON object."
        else:
            blueprint_input = dict(raw_bp)

    overrides: dict[str, Any] | None = None
    if payload.get("overrides") is not None:
        raw_overrides = payload.get("overrides")
        if not isinstance(raw_overrides, Mapping):
            errors["overrides"] = "overrides must be a JSON object."
        else:
            bad_override_keys = sorted(set(raw_overrides.keys()) - ALLOWED_OVERRIDE_FIELDS)
            if bad_override_keys:
                errors["overrides"] = (
                    f"Unsupported override field(s): {', '.join(bad_override_keys)}."
                )
            else:
                overrides = dict(raw_overrides)

    allow_supplementary_only = _parse_bool_option(
        payload.get("allow_supplementary_only"),
        "allow_supplementary_only",
        errors,
        default=False,
    )
    use_syllabus_retrieval = _parse_bool_option(
        payload.get("use_syllabus_retrieval"),
        "use_syllabus_retrieval",
        errors,
        default=True,
    )

    max_distance = _parse_optional_float_range(
        payload.get("max_distance"),
        "max_distance",
        errors,
        min_value=0.0,
        max_value=2.0,
        min_exclusive=True,
    )
    syllabus_top_k = _parse_optional_int_range(
        payload.get("syllabus_top_k"),
        "syllabus_top_k",
        errors,
        min_value=1,
        max_value=max_retrieval_top_k,
    )
    textbook_top_k = _parse_optional_int_range(
        payload.get("textbook_top_k"),
        "textbook_top_k",
        errors,
        min_value=1,
        max_value=max_retrieval_top_k,
    )
    supplementary_top_k = _parse_optional_int_range(
        payload.get("supplementary_top_k"),
        "supplementary_top_k",
        errors,
        min_value=1,
        max_value=max_retrieval_top_k,
    )

    raw_retries = payload.get("max_validation_retries", 1)
    max_validation_retries = _parse_optional_int_range(
        raw_retries,
        "max_validation_retries",
        errors,
        min_value=0,
        max_value=2,
    )
    temperature = _parse_optional_float_range(
        payload.get("temperature"),
        "temperature",
        errors,
        min_value=0.0,
        max_value=2.0,
        min_exclusive=False,
    )
    max_output_tokens = _parse_optional_int_range(
        payload.get("max_output_tokens"),
        "max_output_tokens",
        errors,
        min_value=256,
        max_value=32768,
    )
    template_id: int | None = None
    if payload.get("template_id") is not None:
        template_id = _parse_optional_int_range(
            payload.get("template_id"),
            "template_id",
            errors,
            min_value=1,
            max_value=1_000_000_000,
        )

    custom_instructions: str | None = None
    if "custom_instructions" in payload and payload.get("custom_instructions") is not None:
        raw_ci = payload.get("custom_instructions")
        if not isinstance(raw_ci, str):
            errors["custom_instructions"] = "custom_instructions must be a string."
        else:
            cleaned_ci = raw_ci.strip()
            if len(cleaned_ci) > 2000:
                errors["custom_instructions"] = "custom_instructions must be at most 2000 characters."
            else:
                custom_instructions = cleaned_ci

    has_target_a4_pages = "target_a4_pages" in payload or (
        isinstance(overrides, Mapping) and "target_a4_pages" in overrides
    )
    target_a4_pages: int | None = None
    if has_target_a4_pages:
        raw_pages_val = (
            overrides.get("target_a4_pages")
            if isinstance(overrides, Mapping) and "target_a4_pages" in overrides
            else payload.get("target_a4_pages")
        )
        try:
            target_a4_pages = validate_target_a4_pages(raw_pages_val, "target_a4_pages")
        except ValidationError as exc:
            errors["target_a4_pages"] = exc.message

    if errors:
        raise ValidationError(
            "Invalid paper generation request payload: "
            + "; ".join(f"{k}: {v}" for k, v in errors.items()),
            details=errors,
        )

    if custom_instructions is not None:
        overrides = dict(overrides or {})
        overrides.setdefault("custom_instructions", custom_instructions)

    retrieval_options: dict[str, Any] = {
        "allow_supplementary_only": allow_supplementary_only,
    }
    if max_distance is not None:
        retrieval_options["max_distance"] = max_distance
    if syllabus_top_k is not None:
        retrieval_options["syllabus_top_k"] = syllabus_top_k
    if textbook_top_k is not None:
        retrieval_options["textbook_top_k"] = textbook_top_k
    if supplementary_top_k is not None:
        retrieval_options["supplementary_top_k"] = supplementary_top_k

    merged_blueprint_input: dict[str, Any]
    if blueprint_input is not None:
        merged_blueprint_input = {**blueprint_input, **retrieval_options}
    else:
        merged_blueprint_input = retrieval_options

    return {
        "config_id": config_id,
        "blueprint_input": merged_blueprint_input,
        "overrides": overrides,
        "template_id": template_id,
        "use_syllabus_retrieval": use_syllabus_retrieval,
        "max_validation_retries": 1 if max_validation_retries is None else max_validation_retries,
        "temperature": temperature,
        "max_output_tokens": max_output_tokens,
        "has_target_a4_pages": has_target_a4_pages,
        "target_a4_pages": target_a4_pages,
    }


def serialize_blueprint(bp: ExaminationBlueprint | None) -> dict[str, Any] | None:
    """Serialize authoritative ExaminationBlueprint cleanly for API responses."""
    if bp is None:
        return None
    return {
        "source_mode": bp.source_mode,
        "config_id": bp.config_id,
        "class_id": bp.class_id,
        "class_name": bp.class_name,
        "subject_id": bp.subject_id,
        "subject_name": bp.subject_name,
        "curriculum_id": bp.curriculum_id,
        "curriculum": bp.curriculum,
        "examination_pattern": bp.examination_pattern,
        "examination_title": bp.examination_title,
        "total_marks": bp.total_marks,
        "total_printed_marks": bp.total_printed_marks,
        "duration_minutes": bp.duration_minutes,
        "difficulty_level": bp.difficulty_level,
        "difficulty_targets": bp.difficulty_targets,
        "total_printed_questions": bp.total_printed_questions,
        "total_questions_to_attempt": bp.total_questions_to_attempt,
        "chapters_or_topics": list(bp.chapters_or_topics),
        "selected_chapter_ids": list(bp.selected_chapter_ids),
        "instructions": bp.instructions,
        "custom_instructions": bp.custom_instructions,
        "chapter_validation_status": bp.chapter_validation_status,
        "sections": [sec.to_prompt_dict() for sec in bp.sections],
    }


def split_student_paper_and_answer_key(
    validated_data: Mapping[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Strictly separate student-facing questions from teacher-facing answer keys without fabricating answers."""
    student_paper = copy.deepcopy(dict(validated_data))
    answer_key: list[dict[str, Any]] = []

    raw_questions = student_paper.get("questions") or []
    for q in raw_questions:
        if not isinstance(q, dict):
            continue
        raw_parent_answer = q.pop("correct_answer", None)
        parent_answer = (
            raw_parent_answer.strip()
            if isinstance(raw_parent_answer, str) and raw_parent_answer.strip()
            else None
        )

        subquestion_answers: list[dict[str, Any]] = []
        raw_subs = q.get("subquestions")
        if isinstance(raw_subs, list):
            for sub in raw_subs:
                if not isinstance(sub, dict):
                    continue
                raw_sub_answer = sub.pop("correct_answer", None)
                if isinstance(raw_sub_answer, str) and raw_sub_answer.strip():
                    subquestion_answers.append(
                        {
                            "label": sub.get("label"),
                            "marks": sub.get("marks"),
                            "correct_answer": raw_sub_answer.strip(),
                        }
                    )

        if parent_answer is not None or subquestion_answers:
            answer_key.append(
                {
                    "question_id": q.get("question_id"),
                    "question_number": q.get("question_number"),
                    "section_id": q.get("section_id"),
                    "question_type": q.get("question_type"),
                    "marks": q.get("marks"),
                    "correct_answer": parent_answer,
                    "subquestion_answers": subquestion_answers,
                }
            )

    return student_paper, answer_key


def _serialize_selected_template(tpl: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if tpl is None:
        return None
    return {
        "template_id": tpl["id"],
        "name": tpl["name"],
        "category": tpl["category"],
        "is_system": bool(tpl["is_system"]),
        "version_number": int(tpl["current_version"]),
        "configuration": tpl.get("configuration"),
    }


def _serialize_generation_response(
    res: BlueprintExamGenerationResult,
    *,
    selected_template: Mapping[str, Any] | None = None,
    student_paper: dict[str, Any] | None = None,
    answer_key: list[dict[str, Any]] | None = None,
    persisted_paper: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    assert res.validated_data is not None
    if student_paper is None or answer_key is None:
        student_paper, answer_key = split_student_paper_and_answer_key(res.validated_data)

    data_payload: dict[str, Any] = {
        "paper": student_paper,
        "answer_key": answer_key,
        "blueprint": serialize_blueprint(res.blueprint),
        "blueprint_summary": dict(res.blueprint_summary),
        "syllabus_status": res.syllabus_status,
        "generation_mode": res.generation_mode,
        "is_officially_syllabus_compliant": res.is_officially_syllabus_compliant,
        "warnings": list(res.warnings),
        "conflicts": list(res.conflicts),
        "source_attribution": list(res.source_attribution),
        "context_stats": dict(res.context_stats),
        "generation_id": res.generation_id,
        "generation_meta": {
            "generation_id": res.generation_id,
            "provider": res.provider,
            "model": res.model,
            "attempts": res.attempts,
            "retry_count": res.retry_count,
            "validation_status": res.validation_status,
            "finish_reason": res.finish_reason,
            "usage": {
                "prompt_tokens": res.usage.prompt_tokens,
                "completion_tokens": res.usage.completion_tokens,
                "thoughts_tokens": getattr(res.usage, "thoughts_tokens", None),
                "total_tokens": res.usage.total_tokens,
                "usage_available": getattr(res.usage, "is_available", False),
            },
        },
        "token_usage": dict(res.token_usage) if res.token_usage else {},
        "budget_assessment": dict(res.budget_assessment) if res.budget_assessment else {},
    }
    if persisted_paper is not None:
        data_payload["paper_id"] = int(persisted_paper["id"])
        data_payload["paper_uid"] = persisted_paper["paper_uid"]
        data_payload["revision_number"] = int(persisted_paper["current_revision_number"])
        data_payload["paper_status"] = persisted_paper["status"]
        data_payload["is_export_ready"] = bool(persisted_paper["is_export_ready"])
        data_payload["created_at"] = persisted_paper["created_at"]
    if selected_template is not None:
        data_payload["selected_template"] = _serialize_selected_template(selected_template)

    return {
        "status": "success",
        "success": True,
        "message": "Examination paper generated and validated successfully.",
        "data": data_payload,
    }


def generate_exam_paper_api(
    conn: sqlite3.Connection,
    payload: Any,
    *,
    app_config: Mapping[str, Any],
) -> dict[str, Any]:
    """Execute validated Blueprint -> Syllabus RAG -> LLM -> Dual-Validation pipeline for REST API."""
    req_started = time.perf_counter()
    max_k = int(app_config.get("RETRIEVAL_MAX_TOP_K", 25))
    parsed = parse_exam_generation_request(payload, max_retrieval_top_k=max_k)

    # Validate saved config lookup (404) & blueprint math/rules (422) BEFORE loading LLM or RAG
    bp_started = time.perf_counter()
    try:
        blueprint = build_examination_blueprint(
            parsed["blueprint_input"],
            conn=conn,
            config_id=parsed["config_id"],
            overrides=parsed["overrides"],
            app_config=app_config,
        )
    except ValidationError as exc:
        raise ApiError(
            exc.message,
            status_code=422,
            error="Blueprint Validation Error",
            details=exc.details,
        ) from exc
    bp_elapsed = time.perf_counter() - bp_started

    resolved_tpl_id = parsed["template_id"]
    if resolved_tpl_id is None and blueprint.saved_configuration_fields:
        resolved_tpl_id = blueprint.saved_configuration_fields.get("template_id")

    selected_template: dict[str, Any] | None = None
    if resolved_tpl_id is not None:
        selected_template = validate_selected_template(
            conn,
            int(resolved_tpl_id),
            require_active=(parsed["template_id"] is not None),
        )

    active_provider = get_llm_provider_from_config(app_config)

    gen_started = time.perf_counter()
    try:
        result = generate_blueprint_validated_exam(
            conn,
            config_id=parsed["config_id"],
            blueprint_input=parsed["blueprint_input"],
            overrides=parsed["overrides"],
            use_syllabus_retrieval=parsed["use_syllabus_retrieval"],
            app_config=app_config,
            provider=active_provider,
            max_validation_retries=parsed["max_validation_retries"],
            raise_on_invalid=False,
            temperature=parsed["temperature"],
            max_output_tokens=parsed["max_output_tokens"],
        )
    except ValidationError as exc:
        if isinstance(exc.details.get("token_usage"), Mapping):
            save_usage_summary(conn, exc.details["token_usage"])
        if exc.details.get("error_code") == "token_budget_exceeded":
            raise ApiError(
                exc.message,
                status_code=422,
                error="Token Budget Exceeded",
                details=exc.details,
            ) from exc
        if exc.details.get("syllabus_status") == "missing_syllabus_blocked":
            raise ApiError(
                exc.message,
                status_code=422,
                error="Missing Official Syllabus",
                details=exc.details,
            ) from exc
        if exc.details.get("syllabus_status") == "out_of_syllabus_chapter_blocked":
            raise ApiError(
                exc.message,
                status_code=422,
                error="Out of Syllabus Chapter Error",
                details=exc.details,
            ) from exc
        raise ApiError(
            exc.message,
            status_code=422,
            error="Blueprint Validation Error",
            details=exc.details,
        ) from exc
    except LLMError as exc:
        if isinstance(exc.details.get("token_usage"), Mapping):
            save_usage_summary(conn, exc.details["token_usage"])
        raise
    gen_elapsed = time.perf_counter() - gen_started

    if result.token_usage:
        save_usage_summary(conn, result.token_usage)

    if not result.is_valid or result.validated_data is None:
        first_err = result.errors[0] if result.errors else {}
        logger.warning(
            "Exam generation validation failed after total=%.2fs (generation_id=%s, blueprint=%.2fs, pipeline=%.2fs, provider=%s, model=%s, status=%s, finish_reason=%s, retry_count=%s, attempts=%s, raw_length=%s, tokens=(prompt=%s, completion=%s, thoughts=%s, total=%s), syllabus_status=%s, error_code=%s)",
            time.perf_counter() - req_started,
            result.generation_id,
            bp_elapsed,
            gen_elapsed,
            result.provider,
            result.model,
            result.validation_status,
            result.finish_reason,
            result.retry_count,
            result.attempts,
            len(result.raw_text or ""),
            result.usage.prompt_tokens,
            result.usage.completion_tokens,
            getattr(result.usage, "thoughts_tokens", None),
            result.usage.total_tokens,
            result.syllabus_status,
            first_err.get("code"),
        )
        first_msg = str(first_err.get("message") or "").strip()
        api_err_msg = (
            f"Generated examination failed structured or blueprint compliance validation ({first_msg})."
            if first_msg
            else "Generated examination failed structured or blueprint compliance validation."
        )
        raise ApiError(
            api_err_msg,
            status_code=422,
            error="Exam Output Validation Error",
            details={
                "generation_id": result.generation_id,
                "validation_status": result.validation_status,
                "errors": list(result.errors),
                "warnings": list(result.warnings),
                "retry_count": result.retry_count,
                "attempts": result.attempts,
                "finish_reason": result.finish_reason,
                "provider": result.provider,
                "model": result.model,
                "syllabus_status": result.syllabus_status,
                "blueprint_summary": dict(result.blueprint_summary),
                "token_usage": dict(result.token_usage) if result.token_usage else {},
            },
        )

    student_paper, answer_key = split_student_paper_and_answer_key(result.validated_data)
    serialized_bp = serialize_blueprint(result.blueprint)
    saved_fields = result.blueprint.saved_configuration_fields or {}
    eff_target_a4_pages = (
        parsed["target_a4_pages"]
        if parsed.get("has_target_a4_pages")
        else saved_fields.get("target_a4_pages")
    )
    student_paper["target_a4_pages"] = eff_target_a4_pages

    try:
        persisted_paper = create_generated_paper_record(
            conn,
            title=result.validated_data.get("examination_title") or result.blueprint.examination_title,
            total_marks=result.blueprint.total_marks,
            time_allowed=result.blueprint.duration_minutes,
            student_paper=student_paper,
            answer_key=answer_key,
            generation_id=result.generation_id,
            configuration_id=result.blueprint.config_id,
            class_id=result.blueprint.class_id,
            subject_id=result.blueprint.subject_id,
            curriculum_id=result.blueprint.curriculum_id,
            examination_pattern_id=saved_fields.get("pattern_id"),
            examination_pattern_name=result.blueprint.examination_pattern,
            template_id=(selected_template["id"] if selected_template else None),
            template_version_number=(
                int(selected_template["current_version"]) if selected_template else None
            ),
            academic_session=saved_fields.get("academic_session"),
            target_a4_pages=eff_target_a4_pages,
            blueprint=serialized_bp,
        )
    except Exception as exc:
        logger.exception(
            "Failed to persist generated paper (generation_id=%s)", result.generation_id
        )
        raise ApiError(
            "Generated examination paper could not be saved permanently to the database.",
            status_code=500,
            error="Paper Persistence Error",
            details={"generation_id": result.generation_id},
        ) from exc

    total_elapsed = time.perf_counter() - req_started
    logger.info(
        "Exam paper generated and persisted (paper_id=%s, rev=%s) in total=%.2fs (generation_id=%s, blueprint=%.2fs, pipeline=%.2fs, provider=%s, model=%s, finish_reason=%s, retry_count=%s, attempts=%s, tokens=(prompt=%s, completion=%s, thoughts=%s, total=%s), syllabus_status=%s)",
        persisted_paper["id"],
        persisted_paper["current_revision_number"],
        total_elapsed,
        result.generation_id,
        bp_elapsed,
        gen_elapsed,
        result.provider,
        result.model,
        result.finish_reason,
        result.retry_count,
        result.attempts,
        result.usage.prompt_tokens,
        result.usage.completion_tokens,
        getattr(result.usage, "thoughts_tokens", None),
        result.usage.total_tokens,
        result.syllabus_status,
    )
    return _serialize_generation_response(
        result,
        selected_template=selected_template,
        student_paper=student_paper,
        answer_key=answer_key,
        persisted_paper=persisted_paper,
    )
