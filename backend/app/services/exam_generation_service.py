"""Exam generation orchestration service reusing prompt_templates and llm_service (Phase 6.2)."""

from __future__ import annotations

import hashlib
import logging
import sqlite3
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from app.services.blueprint_service import (
    ExaminationBlueprint,
    build_examination_blueprint,
    validate_exam_against_blueprint,
)
from app.services.exceptions import LLMConfigurationError, LLMError, LLMResponseError, ValidationError
from app.services.exam_output_validator import (
    EXAM_OUTPUT_GEMINI_SCHEMA,
    build_validation_repair_prompt,
    validate_exam_output,
)
from app.services.llm_service import (
    BaseLLMProvider,
    LLMGenerationRequest,
    LLMUsage,
    get_llm_provider_from_config,
    is_truncated_finish_reason,
)
from app.services.token_budget_service import (
    TokenBudgetConfig,
    TokenBudgetManager,
    TokenUsageLedger,
)
from app.services.prompt_templates import (
    DEFAULT_QUESTION_MARKS,
    ExamPromptBundle,
    ExamPromptSpec,
    ReferenceContextChunk,
    build_prompt_bundle,
)
from app.services.syllabus_retrieval_service import (
    pack_priority_context,
    retrieve_syllabus_aware_context,
)

ALLOWED_DIFFICULTIES: tuple[str, ...] = ("Easy", "Medium", "Hard", "Mixed")
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ExamGenerationResult:
    """Normalized orchestration output returned by generate_exam_questions()."""

    raw_text: str
    parsed_json: Any
    provider: str
    model: str
    attempts: int
    finish_reason: str | None
    usage: LLMUsage
    context_stats: dict[str, Any]
    warnings: list[str]
    prompt_bundle: ExamPromptBundle
    syllabus_status: str | None = None
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    source_attribution: list[dict[str, Any]] = field(default_factory=list)
    generation_mode: str | None = None
    is_officially_syllabus_compliant: bool | None = None


@dataclass(frozen=True)
class ValidatedExamGenerationResult:
    """Predictable Phase 6.4 validated generation output (valid or structured failure)."""

    is_valid: bool
    validation_status: str
    validated_data: dict[str, Any] | None
    errors: list[dict[str, str]]
    warnings: list[str]
    retry_count: int
    attempts: int
    usage: LLMUsage
    provider: str
    model: str
    raw_text: str
    syllabus_status: str | None = None
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    source_attribution: list[dict[str, Any]] = field(default_factory=list)
    context_stats: dict[str, Any] = field(default_factory=dict)
    generation_mode: str | None = None
    is_officially_syllabus_compliant: bool | None = None
    finish_reason: str | None = None
    prompt_bundle: ExamPromptBundle | None = None
    generation_id: str | None = None
    token_usage: dict[str, Any] = field(default_factory=dict)
    budget_assessment: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class BlueprintExamGenerationResult(ValidatedExamGenerationResult):
    """Phase 6.5 validated result attaching the authoritative ExaminationBlueprint & summary."""

    blueprint: ExaminationBlueprint | None = None
    blueprint_summary: dict[str, Any] = field(default_factory=dict)


def _require_non_empty_str(
    data: Mapping[str, Any],
    keys: tuple[str, ...],
    field_name: str,
    errors: dict[str, str],
    *,
    max_length: int = 300,
) -> str:
    value = None
    for k in keys:
        if k in data and data[k] is not None:
            value = data[k]
            break
    if not isinstance(value, str) or not value.strip():
        errors[field_name] = f"{field_name} is required."
        return ""
    cleaned = value.strip()
    if len(cleaned) > max_length:
        errors[field_name] = f"{field_name} must be at most {max_length} characters."
        return ""
    return cleaned


def _parse_int_field(
    value: Any,
    field_name: str,
    errors: dict[str, str],
    *,
    min_value: int,
    max_value: int,
) -> int:
    if value is None or value == "" or isinstance(value, bool):
        errors[field_name] = f"{field_name} must be an integer between {min_value} and {max_value}."
        return min_value
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        errors[field_name] = f"{field_name} must be an integer between {min_value} and {max_value}."
        return min_value
    if isinstance(value, float) and not value.is_integer():
        errors[field_name] = f"{field_name} must be a whole integer."
        return min_value
    if parsed < min_value or parsed > max_value:
        errors[field_name] = f"{field_name} must be between {min_value} and {max_value}."
        return min_value
    return parsed


def _coerce_reference_chunks(
    raw_chunks: Any,
    errors: dict[str, str],
) -> list[ReferenceContextChunk]:
    if raw_chunks is None:
        return []
    if not isinstance(raw_chunks, list):
        errors["reference_context"] = "reference_context must be a list."
        return []

    out: list[ReferenceContextChunk] = []
    for idx, item in enumerate(raw_chunks):
        if isinstance(item, ReferenceContextChunk):
            if item.text.strip():
                out.append(item)
            continue
        if not isinstance(item, Mapping):
            errors["reference_context"] = f"reference_context[{idx}] must be an object."
            continue
        text = str(item.get("text") or item.get("content") or "").strip()
        if not text:
            continue
        out.append(
            ReferenceContextChunk(
                text=text,
                document_role=str(item.get("document_role") or "supplementary").strip(),
                document_type=str(item.get("document_type") or "Reference Material").strip(),
                document_id=item.get("document_id"),
                chunk_id=str(item["chunk_id"]) if item.get("chunk_id") is not None else None,
                filename=str(item["filename"]) if item.get("filename") is not None else None,
                chapter=str(item["chapter"]) if item.get("chapter") is not None else None,
                topic=str(item["topic"]) if item.get("topic") is not None else None,
            )
        )
    return out


def normalize_exam_generation_input(raw_input: ExamPromptSpec | Mapping[str, Any]) -> ExamPromptSpec:
    """Validate and normalize structured exam configuration inputs into ExamPromptSpec."""
    if isinstance(raw_input, ExamPromptSpec):
        raw_dict: dict[str, Any] = {
            "class_name": raw_input.class_name,
            "subject_name": raw_input.subject_name,
            "curriculum": raw_input.curriculum,
            "examination_pattern": raw_input.examination_pattern,
            "examination_title": raw_input.examination_title,
            "total_marks": raw_input.total_marks,
            "duration_minutes": raw_input.duration_minutes,
            "difficulty_level": raw_input.difficulty_level,
            "mcq_count": raw_input.mcq_count,
            "short_question_count": raw_input.short_question_count,
            "long_question_count": raw_input.long_question_count,
            "numerical_count": raw_input.numerical_count,
            "marks_per_question": raw_input.marks_per_question,
            "chapters_or_topics": raw_input.chapters_or_topics,
            "instructions": raw_input.instructions,
            "custom_instructions": raw_input.custom_instructions,
            "generation_mode": raw_input.generation_mode,
            "reference_context": raw_input.reference_context,
        }
    elif isinstance(raw_input, Mapping):
        raw_dict = dict(raw_input)
    else:
        raise ValidationError("Examination generation input must be a mapping or ExamPromptSpec.")

    errors: dict[str, str] = {}

    class_name = _require_non_empty_str(raw_dict, ("class_name",), "class_name", errors, max_length=100)
    subject_name = _require_non_empty_str(raw_dict, ("subject_name",), "subject_name", errors, max_length=100)
    curriculum = _require_non_empty_str(
        raw_dict,
        ("curriculum", "curriculum_name", "curriculum_code"),
        "curriculum",
        errors,
        max_length=150,
    )
    pattern = _require_non_empty_str(
        raw_dict,
        ("examination_pattern", "pattern_name", "pattern_code"),
        "examination_pattern",
        errors,
        max_length=150,
    )
    title = _require_non_empty_str(
        raw_dict,
        ("examination_title", "title"),
        "examination_title",
        errors,
        max_length=250,
    )

    total_marks = _parse_int_field(raw_dict.get("total_marks"), "total_marks", errors, min_value=1, max_value=500)
    duration_minutes = _parse_int_field(
        raw_dict.get("duration_minutes") if "duration_minutes" in raw_dict else raw_dict.get("time_allowed_minutes"),
        "duration_minutes",
        errors,
        min_value=5,
        max_value=360,
    )

    difficulty_raw = raw_dict.get("difficulty_level")
    if not isinstance(difficulty_raw, str) or difficulty_raw.strip() not in ALLOWED_DIFFICULTIES:
        errors["difficulty_level"] = f"difficulty_level must be one of: {', '.join(ALLOWED_DIFFICULTIES)}."
        difficulty_level = "Mixed"
    else:
        difficulty_level = difficulty_raw.strip()

    mcq_count = _parse_int_field(raw_dict.get("mcq_count", 0), "mcq_count", errors, min_value=0, max_value=500)
    short_count = _parse_int_field(
        raw_dict.get("short_question_count", 0),
        "short_question_count",
        errors,
        min_value=0,
        max_value=500,
    )
    long_count = _parse_int_field(
        raw_dict.get("long_question_count", 0),
        "long_question_count",
        errors,
        min_value=0,
        max_value=500,
    )
    numerical_count = _parse_int_field(
        raw_dict.get("numerical_count", 0),
        "numerical_count",
        errors,
        min_value=0,
        max_value=500,
    )

    if (
        "mcq_count" not in errors
        and "short_question_count" not in errors
        and "long_question_count" not in errors
        and "numerical_count" not in errors
        and (mcq_count + short_count + long_count + numerical_count) <= 0
    ):
        errors["question_counts"] = "At least one question (MCQ, short, long, or numerical) is required."

    marks_input = raw_dict.get("marks_per_question")
    marks_per_question = dict(DEFAULT_QUESTION_MARKS)
    if marks_input is not None:
        if not isinstance(marks_input, Mapping):
            errors["marks_per_question"] = "marks_per_question must be a mapping."
        else:
            for key in DEFAULT_QUESTION_MARKS:
                if key in marks_input and marks_input[key] is not None:
                    marks_per_question[key] = _parse_int_field(
                        marks_input[key],
                        f"marks_per_question.{key}",
                        errors,
                        min_value=1,
                        max_value=100,
                    )

    chapters_raw = raw_dict.get("chapters_or_topics", [])
    chapters_or_topics: list[str] = []
    if chapters_raw is not None:
        if not isinstance(chapters_raw, list):
            errors["chapters_or_topics"] = "chapters_or_topics must be a list of strings."
        else:
            for ch in chapters_raw:
                cleaned_ch = str(ch).strip()
                if cleaned_ch:
                    chapters_or_topics.append(cleaned_ch)

    instructions_raw = raw_dict.get("instructions", "")
    if instructions_raw is None:
        instructions = ""
    elif not isinstance(instructions_raw, str):
        errors["instructions"] = "instructions must be a string."
        instructions = ""
    else:
        instructions = instructions_raw.strip()

    custom_raw = raw_dict.get("custom_instructions", "")
    if custom_raw is None:
        custom_instructions = ""
    elif not isinstance(custom_raw, str):
        errors["custom_instructions"] = "custom_instructions must be a string."
        custom_instructions = ""
    else:
        custom_instructions = custom_raw.strip()
        if len(custom_instructions) > 2000:
            errors["custom_instructions"] = "custom_instructions must be at most 2000 characters."

    gen_mode_raw = raw_dict.get("generation_mode")
    generation_mode = str(gen_mode_raw).strip() if isinstance(gen_mode_raw, str) and gen_mode_raw.strip() else None

    reference_chunks = _coerce_reference_chunks(raw_dict.get("reference_context"), errors)

    if errors:
        raise ValidationError(
            "Invalid examination generation input.",
            details=errors,
        )

    return ExamPromptSpec(
        class_name=class_name,
        subject_name=subject_name,
        curriculum=curriculum,
        examination_pattern=pattern,
        examination_title=title,
        total_marks=total_marks,
        duration_minutes=duration_minutes,
        difficulty_level=difficulty_level,
        mcq_count=mcq_count,
        short_question_count=short_count,
        long_question_count=long_count,
        numerical_count=numerical_count,
        marks_per_question=marks_per_question,
        chapters_or_topics=chapters_or_topics,
        instructions=instructions,
        custom_instructions=custom_instructions,
        generation_mode=generation_mode,
        reference_context=reference_chunks,
        section_blueprints=list(raw_dict.get("section_blueprints") or []),
        difficulty_targets=raw_dict.get("difficulty_targets"),
    )


def generate_exam_questions(
    raw_input: ExamPromptSpec | Mapping[str, Any],
    *,
    app_config: Mapping[str, Any] | None = None,
    provider: BaseLLMProvider | None = None,
    max_input_chars: int | None = None,
    temperature: float | None = None,
    max_output_tokens: int | None = None,
) -> ExamGenerationResult:
    """Orchestrate prompt construction and provider-independent LLM exam generation."""
    spec = normalize_exam_generation_input(raw_input)

    if provider is not None:
        active_provider = provider
    elif app_config is not None:
        active_provider = get_llm_provider_from_config(app_config)
    else:
        raise LLMConfigurationError(
            "Either app_config or an explicit LLM provider instance is required."
        )

    effective_max_input = (
        max_input_chars
        if max_input_chars is not None
        else active_provider.max_input_chars
    )

    bundle = build_prompt_bundle(spec, max_input_chars=effective_max_input)
    llm_response = active_provider.generate(
        LLMGenerationRequest(
            prompt=bundle.user_prompt,
            system_prompt=bundle.system_prompt,
            expect_json=True,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            response_schema=EXAM_OUTPUT_GEMINI_SCHEMA,
        )
    )

    return ExamGenerationResult(
        raw_text=llm_response.text,
        parsed_json=llm_response.parsed_json,
        provider=llm_response.provider,
        model=llm_response.model,
        attempts=llm_response.attempts,
        finish_reason=llm_response.finish_reason,
        usage=llm_response.usage,
        context_stats=bundle.context_stats,
        warnings=list(bundle.warnings),
        prompt_bundle=bundle,
    )


def _prepare_syllabus_context_and_prompt(
    conn: sqlite3.Connection,
    raw_input: Mapping[str, Any],
    *,
    app_config: Mapping[str, Any] | None,
    effective_max_input: int,
    budget_manager: TokenBudgetManager | None = None,
    collection_override: Any = None,
    model_instance: Any = None,
    model_loader: Any = None,
) -> tuple[Any, list[ReferenceContextChunk], list[dict[str, Any]], list[str]]:
    """Retrieve and budget-pack syllabus-aware context without duplicating prompt logic."""
    retrieval_bundle = retrieve_syllabus_aware_context(
        conn,
        raw_input,
        app_config=app_config,
        collection_override=collection_override,
        model_instance=model_instance,
        model_loader=model_loader,
    )
    base_spec = normalize_exam_generation_input(
        {
            **raw_input,
            "reference_context": [],
            "generation_mode": retrieval_bundle.generation_mode,
        }
    )
    essential_bundle = build_prompt_bundle(base_spec, max_input_chars=effective_max_input)
    remaining_budget = max(1, effective_max_input - essential_bundle.total_prompt_chars)

    mgr = budget_manager or TokenBudgetManager(
        TokenBudgetConfig.from_app_config(app_config, provider_max_input_chars=effective_max_input)
    )
    context_char_limit = mgr.compute_context_char_budget(remaining_budget)

    packed_chunks = list(retrieval_bundle.reference_context_items)
    pack_warnings: list[str] = []
    if packed_chunks:
        packed_chunks, _, pack_warnings = pack_priority_context(
            packed_chunks,
            max_context_chars=context_char_limit,
            max_context_tokens=mgr.config.context_token_budget,
            chars_per_token=mgr.config.chars_per_token,
            require_all_syllabus=True,
        )

    kept_ids = {c.chunk_id for c in packed_chunks}
    kept_attribution = [
        src for src in retrieval_bundle.source_attribution if src.get("chunk_id") in kept_ids
    ]
    return retrieval_bundle, packed_chunks, kept_attribution, pack_warnings


def generate_exam_with_syllabus_retrieval(
    conn: sqlite3.Connection,
    raw_input: Mapping[str, Any],
    *,
    app_config: Mapping[str, Any] | None = None,
    provider: BaseLLMProvider | None = None,
    collection_override: Any = None,
    model_instance: Any = None,
    model_loader: Any = None,
    max_input_chars: int | None = None,
    temperature: float | None = None,
    max_output_tokens: int | None = None,
) -> ExamGenerationResult:
    """Run syllabus-aware retrieval (Phase 6.3) followed by Phase 6.2 prompt & LLM generation."""
    if not isinstance(raw_input, Mapping):
        raise ValidationError("Examination generation input must be a mapping.")

    active_provider = (
        provider
        if provider is not None
        else (get_llm_provider_from_config(app_config) if app_config is not None else None)
    )
    if active_provider is None:
        raise LLMConfigurationError(
            "Either app_config or an explicit LLM provider instance is required."
        )

    effective_max_input = (
        max_input_chars
        if max_input_chars is not None
        else active_provider.max_input_chars
    )

    retrieval_bundle, packed_chunks, kept_attribution, pack_warnings = (
        _prepare_syllabus_context_and_prompt(
            conn,
            raw_input,
            app_config=app_config,
            effective_max_input=effective_max_input,
            collection_override=collection_override,
            model_instance=model_instance,
            model_loader=model_loader,
        )
    )

    result = generate_exam_questions(
        {**raw_input, "reference_context": packed_chunks},
        app_config=app_config,
        provider=active_provider,
        max_input_chars=effective_max_input,
        temperature=temperature,
        max_output_tokens=max_output_tokens,
    )

    merged_warnings = list(
        dict.fromkeys([*retrieval_bundle.warnings, *pack_warnings, *result.warnings])
    )
    return ExamGenerationResult(
        raw_text=result.raw_text,
        parsed_json=result.parsed_json,
        provider=result.provider,
        model=result.model,
        attempts=result.attempts,
        finish_reason=result.finish_reason,
        usage=result.usage,
        context_stats={**result.context_stats, **retrieval_bundle.retrieval_stats},
        warnings=merged_warnings,
        prompt_bundle=result.prompt_bundle,
        syllabus_status=retrieval_bundle.syllabus_status,
        conflicts=list(retrieval_bundle.conflicts),
        source_attribution=kept_attribution,
    )


def _sum_usage(usages: list[LLMUsage]) -> LLMUsage:
    p_vals = [u.prompt_tokens for u in usages if u.prompt_tokens is not None]
    c_vals = [u.completion_tokens for u in usages if u.completion_tokens is not None]
    th_vals = [
        getattr(u, "thoughts_tokens", None)
        for u in usages
        if getattr(u, "thoughts_tokens", None) is not None
    ]
    t_vals = [u.total_tokens for u in usages if u.total_tokens is not None]
    return LLMUsage(
        prompt_tokens=sum(p_vals) if p_vals else None,
        completion_tokens=sum(c_vals) if c_vals else None,
        thoughts_tokens=sum(th_vals) if th_vals else None,
        total_tokens=sum(t_vals) if t_vals else None,
    )


def _request_fingerprint(system_prompt: str, prompt: str, max_output_tokens: int | None) -> str:
    raw = f"{system_prompt}\n---\n{prompt}\n---\n{max_output_tokens}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _retry_stage_for_errors(errors: Sequence[Mapping[str, Any]]) -> str:
    if any(str(e.get("stage") or "") == "json_parsing" for e in errors):
        return "json_repair"
    return "validation_retry"


def _pick_retry_output_tokens(
    prior_finish_reason: str | None,
    current_max_tokens: int | None,
    effective_output_limit: int,
    explicit_max_output_tokens: int | None,
) -> int | None:
    if explicit_max_output_tokens is not None:
        return explicit_max_output_tokens
    if is_truncated_finish_reason(prior_finish_reason) and (
        current_max_tokens is None or current_max_tokens < effective_output_limit
    ):
        return effective_output_limit
    return current_max_tokens


def _extract_llm_response_error_state(
    exc: LLMResponseError,
) -> tuple[int, str, str | None, LLMUsage | None, dict[str, str]]:
    """Extract normalized repair & diagnostic state from an LLMResponseError without leaking secrets."""
    details = exc.details if isinstance(exc.details, Mapping) else {}
    raw_attempts = details.get("attempts")
    attempts_used = int(raw_attempts) if isinstance(raw_attempts, int) and raw_attempts > 0 else 1
    raw_text = str(details.get("raw_text") or "")
    raw_fr = details.get("finish_reason")
    finish_reason = str(raw_fr) if raw_fr is not None else None

    usage_obj: LLMUsage | None = None
    usage_raw = details.get("usage")
    if isinstance(usage_raw, Mapping):
        usage_obj = LLMUsage(
            prompt_tokens=usage_raw.get("prompt_tokens"),
            completion_tokens=usage_raw.get("completion_tokens"),
            thoughts_tokens=usage_raw.get("thoughts_tokens"),
            total_tokens=usage_raw.get("total_tokens"),
        )

    err_code = str(details.get("error_code") or "invalid_json")
    err_entry = {
        "stage": "json_parsing",
        "path": "$",
        "code": err_code,
        "message": exc.message,
    }
    return attempts_used, raw_text, finish_reason, usage_obj, err_entry


def generate_validated_exam(
    raw_input: ExamPromptSpec | Mapping[str, Any],
    *,
    conn: sqlite3.Connection | None = None,
    use_syllabus_retrieval: bool = False,
    app_config: Mapping[str, Any] | None = None,
    provider: BaseLLMProvider | None = None,
    collection_override: Any = None,
    model_instance: Any = None,
    model_loader: Any = None,
    max_validation_retries: int = 1,
    raise_on_invalid: bool = False,
    max_input_chars: int | None = None,
    temperature: float | None = None,
    max_output_tokens: int | None = None,
    usage_ledger: TokenUsageLedger | None = None,
    budget_blueprint: Any = None,
) -> ValidatedExamGenerationResult:
    """Run exam generation with token budget enforcement, Phase 6.4 validation, and bounded repair retries."""
    if isinstance(max_validation_retries, bool) or not isinstance(max_validation_retries, int) or max_validation_retries < 0 or max_validation_retries > 2:
        raise ValidationError("max_validation_retries must be an integer between 0 and 2.")

    active_provider = (
        provider
        if provider is not None
        else (get_llm_provider_from_config(app_config) if app_config is not None else None)
    )
    if active_provider is None:
        raise LLMConfigurationError(
            "Either app_config or an explicit LLM provider instance is required."
        )

    effective_max_input = (
        max_input_chars
        if max_input_chars is not None
        else active_provider.max_input_chars
    )

    budget_manager = TokenBudgetManager(
        TokenBudgetConfig.from_app_config(
            app_config,
            provider_max_input_chars=effective_max_input,
            provider_max_output_tokens=getattr(active_provider, "max_output_tokens", 8192),
        )
    )

    ledger = usage_ledger or TokenUsageLedger(
        config_id=raw_input.get("config_id") if isinstance(raw_input, Mapping) else None,
        provider=active_provider.provider_name,
        model=active_provider.model,
    )

    usages: list[LLMUsage] = []
    retry_count = 0
    total_attempts = 0
    last_raw_text = ""
    last_finish_reason: str | None = None
    last_warnings: list[str] = []
    last_errors: list[dict[str, str]] = []
    prompt_bundle: ExamPromptBundle | None = None
    syllabus_status: str | None = None
    conflicts: list[dict[str, Any]] = []
    source_attribution: list[dict[str, Any]] = []
    context_stats: dict[str, Any] = {}
    generation_mode: str | None = None
    is_officially_syllabus_compliant: bool | None = None

    if use_syllabus_retrieval:
        if conn is None:
            raise ValidationError("SQLite database connection is required when use_syllabus_retrieval=True.")
        if not isinstance(raw_input, Mapping):
            raise ValidationError("Examination generation input must be a mapping.")
        retrieval_bundle, packed_chunks, kept_attribution, pack_warnings = (
            _prepare_syllabus_context_and_prompt(
                conn,
                raw_input,
                app_config=app_config,
                effective_max_input=effective_max_input,
                budget_manager=budget_manager,
                collection_override=collection_override,
                model_instance=model_instance,
                model_loader=model_loader,
            )
        )
        syllabus_status = retrieval_bundle.syllabus_status
        generation_mode = retrieval_bundle.generation_mode
        is_officially_syllabus_compliant = retrieval_bundle.is_officially_syllabus_compliant
        conflicts = list(retrieval_bundle.conflicts)
        source_attribution = kept_attribution
        last_warnings = list(dict.fromkeys([*retrieval_bundle.warnings, *pack_warnings]))
        effective_chapters = list(
            dict.fromkeys([*(raw_input.get("chapters_or_topics") or []), *retrieval_bundle.resolved_chapters])
        )
        effective_input: ExamPromptSpec | Mapping[str, Any] = {
            **raw_input,
            "chapters_or_topics": effective_chapters,
            "generation_mode": generation_mode,
            "reference_context": packed_chunks,
        }
        normalized_spec = normalize_exam_generation_input(effective_input)
        prompt_bundle = build_prompt_bundle(normalized_spec, max_input_chars=effective_max_input)
        context_stats = {**prompt_bundle.context_stats, **retrieval_bundle.retrieval_stats}
        last_warnings = list(dict.fromkeys([*last_warnings, *prompt_bundle.warnings]))
    else:
        effective_input = raw_input
        normalized_spec = normalize_exam_generation_input(effective_input)
        prompt_bundle = build_prompt_bundle(normalized_spec, max_input_chars=effective_max_input)
        context_stats = dict(prompt_bundle.context_stats)
        last_warnings = list(dict.fromkeys([*last_warnings, *prompt_bundle.warnings]))

    budget = budget_manager.assess_budget(
        budget_blueprint or normalized_spec,
        user_prompt=prompt_bundle.user_prompt,
        system_prompt=prompt_bundle.system_prompt,
        requested_max_output_tokens=max_output_tokens,
    )
    ledger.estimated_input_tokens = budget.estimated_input_tokens
    ledger.estimated_output_tokens = budget.estimated_output_tokens
    ledger.allocated_output_tokens = budget.allocated_output_tokens
    ledger.strategy_recommendation = budget.recommended_strategy

    if not budget.within_budget:
        logger.warning(
            "Pre-flight token budget exceeded generation_id=%s provider=%s model=%s est_in=%s avail_in=%s est_out=%s eff_out=%s",
            ledger.generation_id,
            active_provider.provider_name,
            active_provider.model,
            budget.estimated_input_tokens,
            budget.available_input_tokens,
            budget.estimated_output_tokens,
            budget.effective_output_limit,
        )
        blocked_summary = ledger.finalize(
            final_status="budget_blocked",
            syllabus_status=syllabus_status,
            error_summary=budget.reason,
        )
        raise ValidationError(
            budget.reason or "Estimated exam generation request exceeds configured token budget.",
            details={
                "error_code": "token_budget_exceeded",
                "budget": budget.to_dict(),
                "recommended_strategy": budget.recommended_strategy,
                "generation_id": ledger.generation_id,
                "token_usage": blocked_summary,
                "syllabus_status": syllabus_status,
            },
        )

    effective_call_max_tokens = (
        max_output_tokens if max_output_tokens is not None else budget.allocated_output_tokens
    )
    seen_fingerprints: set[str] = set()
    initial_fp = _request_fingerprint(
        prompt_bundle.system_prompt,
        prompt_bundle.user_prompt,
        effective_call_max_tokens,
    )
    seen_fingerprints.add(initial_fp)

    llm_response = None
    try:
        llm_response = active_provider.generate(
            LLMGenerationRequest(
                prompt=prompt_bundle.user_prompt,
                system_prompt=prompt_bundle.system_prompt,
                expect_json=True,
                temperature=temperature,
                max_output_tokens=effective_call_max_tokens,
                response_schema=EXAM_OUTPUT_GEMINI_SCHEMA,
            )
        )
    except LLMResponseError as exc:
        attempts_used, err_raw, err_fr, err_usage, err_entry = _extract_llm_response_error_state(exc)
        total_attempts += attempts_used
        last_raw_text = err_raw
        last_finish_reason = err_fr
        if err_usage is not None:
            usages.append(err_usage)
        ledger.record_provider_error(
            "initial_generation",
            exc,
            provider=active_provider.provider_name,
            model=active_provider.model,
            estimated_input_tokens=budget.estimated_input_tokens,
        )
        last_errors = [err_entry]
        logger.warning(
            "Initial exam generation failed JSON parsing generation_id=%s provider=%s model=%s finish_reason=%s raw_length=%s code=%s",
            ledger.generation_id,
            active_provider.provider_name,
            active_provider.model,
            last_finish_reason,
            len(last_raw_text),
            err_entry["code"],
        )
    except LLMError as exc:
        ledger.record_provider_error(
            "initial_generation",
            exc,
            provider=active_provider.provider_name,
            model=active_provider.model,
            estimated_input_tokens=budget.estimated_input_tokens,
        )
        summary = ledger.finalize(
            final_status="provider_error",
            syllabus_status=syllabus_status,
            error_summary=exc.message,
        )
        exc.details["generation_id"] = ledger.generation_id
        exc.details["token_usage"] = summary
        raise

    if llm_response is not None:
        ledger.record_provider_response(
            "initial_generation",
            llm_response,
            estimated_input_tokens=budget.estimated_input_tokens,
        )
        usages.append(llm_response.usage)
        total_attempts += llm_response.attempts
        last_raw_text = llm_response.text
        last_finish_reason = llm_response.finish_reason

        val_res = validate_exam_output(llm_response.text, finish_reason=llm_response.finish_reason)
        if val_res.is_valid:
            merged_warnings = list(dict.fromkeys([*last_warnings, *val_res.warnings]))
            usage_summary = ledger.summarize()
            return ValidatedExamGenerationResult(
                is_valid=True,
                validation_status="valid",
                validated_data=val_res.validated_data,
                errors=[],
                warnings=merged_warnings,
                retry_count=0,
                attempts=total_attempts,
                usage=_sum_usage(usages),
                provider=llm_response.provider,
                model=llm_response.model,
                raw_text=last_raw_text,
                syllabus_status=syllabus_status,
                conflicts=conflicts,
                source_attribution=source_attribution,
                context_stats=context_stats,
                generation_mode=generation_mode,
                is_officially_syllabus_compliant=is_officially_syllabus_compliant,
                finish_reason=last_finish_reason,
                prompt_bundle=prompt_bundle,
                generation_id=ledger.generation_id,
                token_usage=usage_summary,
                budget_assessment=budget.to_dict(),
            )
        last_errors = val_res.errors
        last_warnings = list(dict.fromkeys([*last_warnings, *val_res.warnings]))
        first_err = last_errors[0] if last_errors else {}
        ledger.mark_last_record_validation_failed(first_err.get("code"))
        logger.warning(
            "Initial exam output failed validation generation_id=%s provider=%s model=%s finish_reason=%s raw_length=%s stage=%s code=%s",
            ledger.generation_id,
            llm_response.provider,
            llm_response.model,
            last_finish_reason,
            len(last_raw_text),
            first_err.get("stage"),
            first_err.get("code"),
        )

    # Bounded validation / JSON repair loop (never repeats identical request without changing prompt/tokens)
    current_call_max_tokens = effective_call_max_tokens
    while retry_count < max_validation_retries and prompt_bundle is not None:
        repair_stage = _retry_stage_for_errors(last_errors)
        next_call_max_tokens = _pick_retry_output_tokens(
            last_finish_reason,
            current_call_max_tokens,
            budget.effective_output_limit,
            max_output_tokens,
        )
        repair_prompt = build_validation_repair_prompt(
            prompt_bundle.user_prompt,
            last_errors,
            max_input_chars=effective_max_input,
            system_prompt_len=len(prompt_bundle.system_prompt),
            original_response=last_raw_text,
            finish_reason=last_finish_reason,
        )
        repair_fp = _request_fingerprint(
            prompt_bundle.system_prompt,
            repair_prompt,
            next_call_max_tokens,
        )
        if repair_fp in seen_fingerprints:
            logger.warning(
                "Skipping identical repeated repair request generation_id=%s stage=%s",
                ledger.generation_id,
                repair_stage,
            )
            break
        seen_fingerprints.add(repair_fp)

        retry_count += 1
        current_call_max_tokens = next_call_max_tokens
        repair_est_in = budget_manager.estimate_input_tokens(repair_prompt, prompt_bundle.system_prompt)
        logger.info(
            "Starting bounded exam repair generation_id=%s stage=%s attempt=%s/%s provider=%s model=%s prior_finish_reason=%s next_max_tokens=%s",
            ledger.generation_id,
            repair_stage,
            retry_count,
            max_validation_retries,
            active_provider.provider_name,
            active_provider.model,
            last_finish_reason,
            next_call_max_tokens,
        )
        try:
            retry_resp = active_provider.generate(
                LLMGenerationRequest(
                    prompt=repair_prompt,
                    system_prompt=prompt_bundle.system_prompt,
                    expect_json=True,
                    temperature=temperature,
                    max_output_tokens=next_call_max_tokens,
                    response_schema=EXAM_OUTPUT_GEMINI_SCHEMA,
                )
            )
            ledger.record_provider_response(
                repair_stage,
                retry_resp,
                estimated_input_tokens=repair_est_in,
            )
            usages.append(retry_resp.usage)
            total_attempts += retry_resp.attempts
            last_raw_text = retry_resp.text
            last_finish_reason = retry_resp.finish_reason
            val_res = validate_exam_output(retry_resp.text, finish_reason=retry_resp.finish_reason)
            if val_res.is_valid:
                merged_warnings = list(dict.fromkeys([*last_warnings, *val_res.warnings]))
                usage_summary = ledger.summarize()
                logger.info(
                    "Exam repair succeeded generation_id=%s stage=%s repair_attempts=%s provider=%s model=%s finish_reason=%s",
                    ledger.generation_id,
                    repair_stage,
                    retry_count,
                    retry_resp.provider,
                    retry_resp.model,
                    last_finish_reason,
                )
                return ValidatedExamGenerationResult(
                    is_valid=True,
                    validation_status="valid",
                    validated_data=val_res.validated_data,
                    errors=[],
                    warnings=merged_warnings,
                    retry_count=retry_count,
                    attempts=total_attempts,
                    usage=_sum_usage(usages),
                    provider=retry_resp.provider,
                    model=retry_resp.model,
                    raw_text=last_raw_text,
                    syllabus_status=syllabus_status,
                    conflicts=conflicts,
                    source_attribution=source_attribution,
                    context_stats=context_stats,
                    generation_mode=generation_mode,
                    is_officially_syllabus_compliant=is_officially_syllabus_compliant,
                    finish_reason=last_finish_reason,
                    prompt_bundle=prompt_bundle,
                    generation_id=ledger.generation_id,
                    token_usage=usage_summary,
                    budget_assessment=budget.to_dict(),
                )
            last_errors = val_res.errors
            last_warnings = list(dict.fromkeys([*last_warnings, *val_res.warnings]))
            first_err = last_errors[0] if last_errors else {}
            ledger.mark_last_record_validation_failed(first_err.get("code"))
            logger.warning(
                "Exam repair attempt=%s/%s failed validation generation_id=%s stage=%s finish_reason=%s code=%s",
                retry_count,
                max_validation_retries,
                ledger.generation_id,
                repair_stage,
                last_finish_reason,
                first_err.get("code"),
            )
        except LLMResponseError as exc:
            attempts_used, err_raw, err_fr, err_usage, err_entry = _extract_llm_response_error_state(exc)
            total_attempts += attempts_used
            if err_raw:
                last_raw_text = err_raw
            if err_fr is not None:
                last_finish_reason = err_fr
            if err_usage is not None:
                usages.append(err_usage)
            ledger.record_provider_error(
                repair_stage,
                exc,
                provider=active_provider.provider_name,
                model=active_provider.model,
                estimated_input_tokens=repair_est_in,
            )
            last_errors = [err_entry]
            logger.warning(
                "Exam repair attempt=%s/%s failed JSON parsing generation_id=%s stage=%s finish_reason=%s code=%s",
                retry_count,
                max_validation_retries,
                ledger.generation_id,
                repair_stage,
                last_finish_reason,
                err_entry["code"],
            )
        except LLMError as exc:
            ledger.record_provider_error(
                repair_stage,
                exc,
                provider=active_provider.provider_name,
                model=active_provider.model,
                estimated_input_tokens=repair_est_in,
            )
            summary = ledger.finalize(
                final_status="provider_error",
                syllabus_status=syllabus_status,
                error_summary=exc.message,
            )
            exc.details["generation_id"] = ledger.generation_id
            exc.details["token_usage"] = summary
            raise

    usage_summary = ledger.summarize()
    if raise_on_invalid:
        raise LLMResponseError(
            "Generated examination failed structured schema/semantic validation.",
            details={
                "validation_status": "failed",
                "retry_count": retry_count,
                "finish_reason": last_finish_reason,
                "errors": last_errors,
                "generation_id": ledger.generation_id,
                "token_usage": usage_summary,
            },
        )

    return ValidatedExamGenerationResult(
        is_valid=False,
        validation_status="failed",
        validated_data=None,
        errors=last_errors,
        warnings=last_warnings,
        retry_count=retry_count,
        attempts=total_attempts,
        usage=_sum_usage(usages),
        provider=active_provider.provider_name,
        model=active_provider.model,
        raw_text=last_raw_text,
        syllabus_status=syllabus_status,
        conflicts=conflicts,
        source_attribution=source_attribution,
        context_stats=context_stats,
        generation_mode=generation_mode,
        is_officially_syllabus_compliant=is_officially_syllabus_compliant,
        finish_reason=last_finish_reason,
        prompt_bundle=prompt_bundle,
        generation_id=ledger.generation_id,
        token_usage=usage_summary,
        budget_assessment=budget.to_dict(),
    )


def _blueprint_to_generation_input(
    blueprint: ExaminationBlueprint,
    raw_extras: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    extras = dict(raw_extras or {})
    counts_by_type = Counter()
    for sec in blueprint.sections:
        for ts in sec.question_type_specs:
            counts_by_type[ts.question_type] += ts.question_count

    payload: dict[str, Any] = {
        **extras,
        "class_id": blueprint.class_id,
        "class_name": blueprint.class_name,
        "subject_id": blueprint.subject_id,
        "subject_name": blueprint.subject_name,
        "curriculum_id": blueprint.curriculum_id,
        "curriculum": blueprint.curriculum,
        "examination_pattern": blueprint.examination_pattern,
        "examination_title": blueprint.examination_title,
        "total_marks": blueprint.total_marks,
        "duration_minutes": blueprint.duration_minutes,
        "difficulty_level": blueprint.difficulty_level,
        "mcq_count": counts_by_type.get("mcq", 0),
        "short_question_count": counts_by_type.get("short", 0) + counts_by_type.get("definition", 0) + counts_by_type.get("fill_in_blank", 0),
        "long_question_count": counts_by_type.get("long", 0),
        "numerical_count": counts_by_type.get("numerical", 0),
        "chapters_or_topics": list(blueprint.chapters_or_topics),
        "selected_chapter_ids": list(blueprint.selected_chapter_ids),
        "instructions": blueprint.instructions,
        "custom_instructions": blueprint.custom_instructions,
        "section_blueprints": [s.to_prompt_dict() for s in blueprint.sections],
        "difficulty_targets": blueprint.difficulty_targets,
    }
    if sum(
        payload[k] for k in ("mcq_count", "short_question_count", "long_question_count", "numerical_count")
    ) == 0:
        payload["short_question_count"] = blueprint.total_printed_questions
    return payload


def generate_blueprint_validated_exam(
    conn: sqlite3.Connection,
    *,
    config_id: int | None = None,
    blueprint_input: Mapping[str, Any] | None = None,
    overrides: Mapping[str, Any] | None = None,
    use_syllabus_retrieval: bool = False,
    app_config: Mapping[str, Any] | None = None,
    provider: BaseLLMProvider | None = None,
    collection_override: Any = None,
    model_instance: Any = None,
    model_loader: Any = None,
    max_validation_retries: int = 1,
    raise_on_invalid: bool = False,
    max_input_chars: int | None = None,
    temperature: float | None = None,
    max_output_tokens: int | None = None,
) -> BlueprintExamGenerationResult:
    """Full Phase 6.5 workflow: Blueprint validation -> Phase 6.3 retrieval -> Phase 6.2 prompt -> Phase 6.4+6.5 validation."""
    if isinstance(max_validation_retries, bool) or not isinstance(max_validation_retries, int) or max_validation_retries < 0 or max_validation_retries > 2:
        raise ValidationError("max_validation_retries must be an integer between 0 and 2.")

    # Step 1 & 2: Load configuration and validate blueprint strictly BEFORE RAG or LLM calls
    blueprint = build_examination_blueprint(
        blueprint_input,
        conn=conn,
        config_id=config_id,
        overrides=overrides,
        app_config=app_config,
    )

    active_provider = (
        provider
        if provider is not None
        else (get_llm_provider_from_config(app_config) if app_config is not None else None)
    )
    if active_provider is None:
        raise LLMConfigurationError(
            "Either app_config or an explicit LLM provider instance is required."
        )

    effective_max_input = (
        max_input_chars
        if max_input_chars is not None
        else active_provider.max_input_chars
    )

    gen_payload = _blueprint_to_generation_input(blueprint, blueprint_input)
    ledger = TokenUsageLedger(
        config_id=blueprint.config_id,
        provider=active_provider.provider_name,
        model=active_provider.model,
    )

    # Step 3–6: Retrieval (optional) + Prompt + LLM + Phase 6.4 schema/semantic validation
    base_val = generate_validated_exam(
        gen_payload,
        conn=conn,
        use_syllabus_retrieval=use_syllabus_retrieval,
        app_config=app_config,
        provider=active_provider,
        collection_override=collection_override,
        model_instance=model_instance,
        model_loader=model_loader,
        max_validation_retries=max_validation_retries,
        raise_on_invalid=False,
        max_input_chars=effective_max_input,
        temperature=temperature,
        max_output_tokens=max_output_tokens,
        usage_ledger=ledger,
        budget_blueprint=blueprint,
    )

    usages = [base_val.usage]
    retry_count = base_val.retry_count
    total_attempts = base_val.attempts
    last_raw_text = base_val.raw_text
    all_warnings = list(dict.fromkeys([*blueprint.warnings, *base_val.warnings]))

    if not base_val.is_valid or base_val.validated_data is None:
        summary = ledger.finalize(
            final_status="failed",
            syllabus_status=base_val.syllabus_status,
            error_summary=(base_val.errors[0].get("message") if base_val.errors else "Structured validation failed."),
        )
        if raise_on_invalid:
            raise LLMResponseError(
                "Generated examination failed structured validation before blueprint checks.",
                details={
                    "errors": base_val.errors,
                    "retry_count": retry_count,
                    "generation_id": ledger.generation_id,
                    "token_usage": summary,
                },
            )
        return BlueprintExamGenerationResult(
            is_valid=False,
            validation_status="failed",
            validated_data=None,
            errors=base_val.errors,
            warnings=all_warnings,
            retry_count=retry_count,
            attempts=total_attempts,
            usage=base_val.usage,
            provider=base_val.provider,
            model=base_val.model,
            raw_text=last_raw_text,
            syllabus_status=base_val.syllabus_status,
            conflicts=base_val.conflicts,
            source_attribution=base_val.source_attribution,
            context_stats=base_val.context_stats,
            generation_mode=base_val.generation_mode,
            is_officially_syllabus_compliant=base_val.is_officially_syllabus_compliant,
            finish_reason=base_val.finish_reason,
            prompt_bundle=base_val.prompt_bundle,
            generation_id=ledger.generation_id,
            token_usage=summary,
            budget_assessment=base_val.budget_assessment,
            blueprint=blueprint,
            blueprint_summary={},
        )

    # Step 7: Validate Phase 6.4 output against authoritative Phase 6.5 blueprint
    bp_res = validate_exam_against_blueprint(base_val.validated_data, blueprint)
    if bp_res.is_valid:
        summary = ledger.finalize(
            final_status="success",
            syllabus_status=base_val.syllabus_status,
        )
        return BlueprintExamGenerationResult(
            is_valid=True,
            validation_status="valid",
            validated_data=base_val.validated_data,
            errors=[],
            warnings=list(dict.fromkeys([*all_warnings, *bp_res.warnings])),
            retry_count=retry_count,
            attempts=total_attempts,
            usage=base_val.usage,
            provider=base_val.provider,
            model=base_val.model,
            raw_text=last_raw_text,
            syllabus_status=base_val.syllabus_status,
            conflicts=base_val.conflicts,
            source_attribution=base_val.source_attribution,
            context_stats=base_val.context_stats,
            generation_mode=base_val.generation_mode,
            is_officially_syllabus_compliant=base_val.is_officially_syllabus_compliant,
            finish_reason=base_val.finish_reason,
            prompt_bundle=base_val.prompt_bundle,
            generation_id=ledger.generation_id,
            token_usage=summary,
            budget_assessment=base_val.budget_assessment,
            blueprint=blueprint,
            blueprint_summary=bp_res.summary,
        )

    # Bounded blueprint repair loop (preserving original config + retrieved syllabus/textbook context!)
    first_bp_err = bp_res.errors[0] if bp_res.errors else {}
    ledger.mark_last_record_validation_failed(first_bp_err.get("code"))
    prompt_bundle = base_val.prompt_bundle
    if prompt_bundle is None:
        spec_for_prompt = normalize_exam_generation_input({**gen_payload, "reference_context": []})
        prompt_bundle = build_prompt_bundle(spec_for_prompt, max_input_chars=effective_max_input)
    last_errors = bp_res.errors
    last_summary = bp_res.summary
    last_finish_reason = base_val.finish_reason

    bp_budget = base_val.budget_assessment or {}
    bp_eff_out_limit = int(
        bp_budget.get("effective_output_limit")
        or getattr(active_provider, "max_output_tokens", 8192)
    )
    bp_current_max_tokens = (
        max_output_tokens
        if max_output_tokens is not None
        else bp_budget.get("allocated_output_tokens")
    )
    bp_seen_fps: set[str] = set()
    budget_est_helper = TokenBudgetManager(
        TokenBudgetConfig.from_app_config(
            app_config,
            provider_max_input_chars=effective_max_input,
            provider_max_output_tokens=getattr(active_provider, "max_output_tokens", 8192),
        )
    )

    while retry_count < max_validation_retries:
        next_call_max_tokens = _pick_retry_output_tokens(
            last_finish_reason,
            bp_current_max_tokens,
            bp_eff_out_limit,
            max_output_tokens,
        )
        repair_prompt = build_validation_repair_prompt(
            prompt_bundle.user_prompt,
            last_errors,
            max_input_chars=effective_max_input,
            system_prompt_len=len(prompt_bundle.system_prompt),
            original_response=last_raw_text,
            finish_reason=last_finish_reason,
        )
        repair_fp = _request_fingerprint(
            prompt_bundle.system_prompt,
            repair_prompt,
            next_call_max_tokens,
        )
        if repair_fp in bp_seen_fps:
            logger.warning("Skipping identical repeated blueprint repair request generation_id=%s", ledger.generation_id)
            break
        bp_seen_fps.add(repair_fp)

        retry_count += 1
        bp_current_max_tokens = next_call_max_tokens
        bp_est_in = budget_est_helper.estimate_input_tokens(repair_prompt, prompt_bundle.system_prompt)
        logger.info(
            "Starting bounded blueprint repair generation_id=%s attempt=%s/%s provider=%s model=%s prior_finish_reason=%s",
            ledger.generation_id,
            retry_count,
            max_validation_retries,
            active_provider.provider_name,
            active_provider.model,
            last_finish_reason,
        )
        try:
            retry_resp = active_provider.generate(
                LLMGenerationRequest(
                    prompt=repair_prompt,
                    system_prompt=prompt_bundle.system_prompt,
                    expect_json=True,
                    temperature=temperature,
                    max_output_tokens=next_call_max_tokens,
                    response_schema=EXAM_OUTPUT_GEMINI_SCHEMA,
                )
            )
            ledger.record_provider_response(
                "blueprint_repair",
                retry_resp,
                estimated_input_tokens=bp_est_in,
            )
            usages.append(retry_resp.usage)
            total_attempts += retry_resp.attempts
            last_raw_text = retry_resp.text
            last_finish_reason = retry_resp.finish_reason

            val64 = validate_exam_output(retry_resp.text, finish_reason=retry_resp.finish_reason)
            if not val64.is_valid or val64.validated_data is None:
                last_errors = val64.errors
                ledger.mark_last_record_validation_failed(
                    last_errors[0].get("code") if last_errors else "schema_invalid"
                )
                continue
            bp_res2 = validate_exam_against_blueprint(val64.validated_data, blueprint)
            last_summary = bp_res2.summary
            if bp_res2.is_valid:
                summary = ledger.finalize(
                    final_status="success",
                    syllabus_status=base_val.syllabus_status,
                )
                return BlueprintExamGenerationResult(
                    is_valid=True,
                    validation_status="valid",
                    validated_data=val64.validated_data,
                    errors=[],
                    warnings=list(dict.fromkeys([*all_warnings, *val64.warnings, *bp_res2.warnings])),
                    retry_count=retry_count,
                    attempts=total_attempts,
                    usage=_sum_usage(usages),
                    provider=retry_resp.provider,
                    model=retry_resp.model,
                    raw_text=last_raw_text,
                    syllabus_status=base_val.syllabus_status,
                    conflicts=base_val.conflicts,
                    source_attribution=base_val.source_attribution,
                    context_stats=base_val.context_stats,
                    generation_mode=base_val.generation_mode,
                    is_officially_syllabus_compliant=base_val.is_officially_syllabus_compliant,
                    finish_reason=last_finish_reason,
                    prompt_bundle=prompt_bundle,
                    generation_id=ledger.generation_id,
                    token_usage=summary,
                    budget_assessment=base_val.budget_assessment,
                    blueprint=blueprint,
                    blueprint_summary=bp_res2.summary,
                )
            last_errors = bp_res2.errors
            ledger.mark_last_record_validation_failed(
                last_errors[0].get("code") if last_errors else "blueprint_invalid"
            )
        except LLMResponseError as exc:
            attempts_used, err_raw, err_fr, err_usage, err_entry = _extract_llm_response_error_state(exc)
            total_attempts += attempts_used
            if err_raw:
                last_raw_text = err_raw
            if err_fr is not None:
                last_finish_reason = err_fr
            if err_usage is not None:
                usages.append(err_usage)
            ledger.record_provider_error(
                "blueprint_repair",
                exc,
                provider=active_provider.provider_name,
                model=active_provider.model,
                estimated_input_tokens=bp_est_in,
            )
            last_errors = [err_entry]
        except LLMError as exc:
            ledger.record_provider_error(
                "blueprint_repair",
                exc,
                provider=active_provider.provider_name,
                model=active_provider.model,
                estimated_input_tokens=bp_est_in,
            )
            summary = ledger.finalize(
                final_status="provider_error",
                syllabus_status=base_val.syllabus_status,
                error_summary=exc.message,
            )
            exc.details["generation_id"] = ledger.generation_id
            exc.details["token_usage"] = summary
            raise

    summary = ledger.finalize(
        final_status="failed",
        syllabus_status=base_val.syllabus_status,
        error_summary=(last_errors[0].get("message") if last_errors else "Blueprint validation failed."),
    )
    if raise_on_invalid:
        raise LLMResponseError(
            "Generated examination failed Phase 6.5 blueprint compliance validation.",
            details={
                "errors": last_errors,
                "retry_count": retry_count,
                "finish_reason": last_finish_reason,
                "generation_id": ledger.generation_id,
                "token_usage": summary,
            },
        )

    return BlueprintExamGenerationResult(
        is_valid=False,
        validation_status="failed",
        validated_data=None,
        errors=last_errors,
        warnings=all_warnings,
        retry_count=retry_count,
        attempts=total_attempts,
        usage=_sum_usage(usages),
        provider=active_provider.provider_name,
        model=active_provider.model,
        raw_text=last_raw_text,
        syllabus_status=base_val.syllabus_status,
        conflicts=base_val.conflicts,
        source_attribution=base_val.source_attribution,
        context_stats=base_val.context_stats,
        generation_mode=base_val.generation_mode,
        is_officially_syllabus_compliant=base_val.is_officially_syllabus_compliant,
        finish_reason=last_finish_reason,
        prompt_bundle=prompt_bundle,
        generation_id=ledger.generation_id,
        token_usage=summary,
        budget_assessment=base_val.budget_assessment,
        blueprint=blueprint,
        blueprint_summary=last_summary,
    )
