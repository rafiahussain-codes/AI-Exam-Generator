"""Strict JSON parsing, structural schema validation, and semantic validation (Phase 6.4)."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from app.services.llm_service import (
    extract_json_from_llm_text,
    is_truncated_finish_reason,
)

SUPPORTED_QUESTION_TYPES: tuple[str, ...] = (
    "mcq",
    "short",
    "long",
    "numerical",
    "definition",
    "fill_in_blank",
)
SUPPORTED_DIFFICULTIES: tuple[str, ...] = ("Easy", "Medium", "Hard")

_TOP_LEVEL_REQUIRED_KEYS: frozenset[str] = frozenset(
    {
        "class_name",
        "subject_name",
        "curriculum",
        "examination_pattern",
        "examination_title",
        "total_marks",
        "time_allowed_minutes",
        "selected_chapters",
        "sections",
        "questions",
        "warnings",
    }
)
_SECTION_REQUIRED_KEYS: frozenset[str] = frozenset(
    {
        "section_id",
        "section_title",
        "instructions",
        "question_type",
        "section_marks",
    }
)
_QUESTION_REQUIRED_KEYS: frozenset[str] = frozenset(
    {
        "question_id",
        "question_number",
        "question_type",
        "question_text",
        "marks",
        "difficulty_level",
    }
)
_QUESTION_OPTIONAL_KEYS: frozenset[str] = frozenset(
    {
        "section_id",
        "options",
        "correct_answer",
        "subquestions",
        "source_document_id",
        "source_chunk_id",
        "source_reference",
        "chapter",
        "topic",
    }
)
_QUESTION_ALLOWED_KEYS: frozenset[str] = _QUESTION_REQUIRED_KEYS | _QUESTION_OPTIONAL_KEYS

_SUBQUESTION_REQUIRED_KEYS: frozenset[str] = frozenset(
    {"label", "question_text", "marks"}
)
_SUBQUESTION_ALLOWED_KEYS: frozenset[str] = _SUBQUESTION_REQUIRED_KEYS | frozenset(
    {"correct_answer"}
)

_WHITESPACE_RE = re.compile(r"\s+")

EXAM_OUTPUT_GEMINI_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "required": [
        "class_name",
        "subject_name",
        "curriculum",
        "examination_pattern",
        "examination_title",
        "total_marks",
        "time_allowed_minutes",
        "selected_chapters",
        "sections",
        "questions",
        "warnings",
    ],
    "properties": {
        "class_name": {"type": "STRING"},
        "subject_name": {"type": "STRING"},
        "curriculum": {"type": "STRING"},
        "examination_pattern": {"type": "STRING"},
        "examination_title": {"type": "STRING"},
        "total_marks": {"type": "INTEGER", "nullable": True},
        "time_allowed_minutes": {"type": "INTEGER"},
        "selected_chapters": {"type": "ARRAY", "items": {"type": "STRING"}},
        "sections": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "required": [
                    "section_id",
                    "section_title",
                    "instructions",
                    "question_type",
                    "section_marks",
                ],
                "properties": {
                    "section_id": {"type": "STRING"},
                    "section_title": {"type": "STRING"},
                    "instructions": {"type": "STRING"},
                    "question_type": {
                        "type": "STRING",
                        "enum": [*SUPPORTED_QUESTION_TYPES, "mixed"],
                    },
                    "section_marks": {"type": "NUMBER", "nullable": True},
                },
            },
        },
        "questions": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "required": [
                    "question_id",
                    "question_number",
                    "section_id",
                    "question_type",
                    "question_text",
                    "marks",
                    "difficulty_level",
                    "options",
                    "correct_answer",
                ],
                "properties": {
                    "question_id": {"type": "STRING"},
                    "question_number": {
                        "type": "INTEGER",
                        "description": "Globally unique 1-based sequential integer (1..N) across ALL questions; never reset per section.",
                    },
                    "section_id": {"type": "STRING"},
                    "question_type": {
                        "type": "STRING",
                        "enum": list(SUPPORTED_QUESTION_TYPES),
                    },
                    "question_text": {"type": "STRING"},
                    "marks": {"type": "NUMBER", "nullable": True},
                    "difficulty_level": {
                        "type": "STRING",
                        "enum": list(SUPPORTED_DIFFICULTIES),
                    },
                    "options": {
                        "type": "ARRAY",
                        "items": {"type": "STRING"},
                        "nullable": True,
                        "description": "Exactly 4 distinct non-empty option strings for 'mcq'; null for all other question types.",
                    },
                    "correct_answer": {
                        "type": "STRING",
                        "nullable": True,
                        "description": "Mandatory non-null answer string matching an option for 'mcq' or filling the blank for 'fill_in_blank'; concise model answer or null otherwise.",
                    },
                    "subquestions": {
                        "type": "ARRAY",
                        "nullable": True,
                        "items": {
                            "type": "OBJECT",
                            "required": ["label", "question_text", "marks"],
                            "properties": {
                                "label": {"type": "STRING"},
                                "question_text": {"type": "STRING"},
                                "marks": {"type": "NUMBER", "nullable": True},
                                "correct_answer": {"type": "STRING", "nullable": True},
                            },
                        },
                    },
                    "source_document_id": {"type": "INTEGER", "nullable": True},
                    "source_chunk_id": {"type": "STRING", "nullable": True},
                    "source_reference": {"type": "STRING", "nullable": True},
                    "chapter": {"type": "STRING", "nullable": True},
                    "topic": {"type": "STRING", "nullable": True},
                },
            },
        },
        "warnings": {"type": "ARRAY", "items": {"type": "STRING"}},
    },
}


@dataclass(frozen=True)
class ExamValidationResult:
    """Structured result emitted by validate_exam_output()."""

    is_valid: bool
    validation_status: str
    validated_data: dict[str, Any] | None
    errors: list[dict[str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _err(stage: str, path: str, code: str, message: str) -> dict[str, str]:
    return {"stage": stage, "path": path, "code": code, "message": message}


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _is_positive_number(val: Any) -> bool:
    return (
        isinstance(val, (int, float))
        and not isinstance(val, bool)
        and math.isfinite(float(val))
        and float(val) > 0.0
    )


def _is_non_empty_str(val: Any) -> bool:
    return isinstance(val, str) and bool(val.strip())


def parse_llm_json_output(
    raw_output: Any,
    *,
    finish_reason: str | None = None,
) -> tuple[dict[str, Any] | None, list[dict[str, str]]]:
    """Stage 1: Parse raw text/mapping LLM response into a JSON object."""
    if isinstance(raw_output, Mapping):
        if is_truncated_finish_reason(finish_reason):
            return None, [
                _err(
                    "json_parsing",
                    "$",
                    "truncated_json",
                    f"LLM output reached token limit (finishReason={finish_reason}) and may be truncated.",
                )
            ]
        return dict(raw_output), []

    parsed, err_info = extract_json_from_llm_text(
        raw_output,
        finish_reason=finish_reason,
        require_object=True,
    )
    if err_info is not None or not isinstance(parsed, dict):
        code = str((err_info or {}).get("code") or "invalid_json")
        msg = str((err_info or {}).get("message") or "LLM response is not valid JSON.")
        return None, [_err("json_parsing", "$", code, msg)]

    return parsed, []


def validate_exam_schema(data: dict[str, Any]) -> list[dict[str, str]]:
    """Stage 2: Strict structural schema and data-type validation."""
    errors: list[dict[str, str]] = []

    missing_top = sorted(_TOP_LEVEL_REQUIRED_KEYS - set(data.keys()))
    for key in missing_top:
        errors.append(_err("schema_validation", f"$.{key}", "missing_field", f"Missing required field '{key}'."))

    extra_top = sorted(set(data.keys()) - _TOP_LEVEL_REQUIRED_KEYS)
    for key in extra_top:
        errors.append(
            _err(
                "schema_validation",
                f"$.{key}",
                "unexpected_extra_field",
                f"Unexpected extra field '{key}' is not allowed.",
            )
        )

    for str_key in (
        "class_name",
        "subject_name",
        "curriculum",
        "examination_pattern",
        "examination_title",
    ):
        if str_key in data and not _is_non_empty_str(data[str_key]):
            errors.append(
                _err("schema_validation", f"$.{str_key}", "invalid_string", f"'{str_key}' must be a non-empty string.")
            )

    marks_optional = data.get("total_marks") is None
    if "total_marks" in data and data["total_marks"] is not None:
        if not _is_strict_int(data["total_marks"]) or data["total_marks"] <= 0:
            errors.append(
                _err(
                    "schema_validation",
                    "$.total_marks",
                    "invalid_positive_int",
                    "'total_marks' must be an integer greater than 0 when provided.",
                )
            )
    if "time_allowed_minutes" in data and (
        not _is_strict_int(data["time_allowed_minutes"])
        or data["time_allowed_minutes"] <= 0
    ):
        errors.append(
            _err(
                "schema_validation",
                "$.time_allowed_minutes",
                "invalid_positive_int",
                "'time_allowed_minutes' must be an integer greater than 0.",
            )
        )

    if "selected_chapters" in data:
        sc = data["selected_chapters"]
        if not isinstance(sc, list) or not all(isinstance(item, str) for item in sc):
            errors.append(
                _err(
                    "schema_validation",
                    "$.selected_chapters",
                    "invalid_string_list",
                    "'selected_chapters' must be a list of strings.",
                )
            )

    if "warnings" in data:
        warns = data["warnings"]
        if not isinstance(warns, list) or not all(isinstance(item, str) for item in warns):
            errors.append(
                _err("schema_validation", "$.warnings", "invalid_string_list", "'warnings' must be a list of strings.")
            )

    if "sections" in data:
        sections = data["sections"]
        if not isinstance(sections, list) or len(sections) == 0:
            errors.append(
                _err("schema_validation", "$.sections", "empty_or_invalid_sections", "'sections' must be a non-empty list.")
            )
        else:
            for idx, sec in enumerate(sections):
                sec_path = f"$.sections[{idx}]"
                if not isinstance(sec, dict):
                    errors.append(_err("schema_validation", sec_path, "invalid_object", "Each section must be an object."))
                    continue
                for req_k in sorted(_SECTION_REQUIRED_KEYS - set(sec.keys())):
                    errors.append(_err("schema_validation", f"{sec_path}.{req_k}", "missing_field", f"Missing required section field '{req_k}'."))
                for extra_k in sorted(set(sec.keys()) - _SECTION_REQUIRED_KEYS):
                    errors.append(_err("schema_validation", f"{sec_path}.{extra_k}", "unexpected_extra_field", f"Unexpected extra field '{extra_k}' in section."))
                if "section_id" in sec and not _is_non_empty_str(sec["section_id"]):
                    errors.append(_err("schema_validation", f"{sec_path}.section_id", "invalid_string", "'section_id' must be a non-empty string."))
                if "section_title" in sec and not _is_non_empty_str(sec["section_title"]):
                    errors.append(_err("schema_validation", f"{sec_path}.section_title", "invalid_string", "'section_title' must be a non-empty string."))
                if "instructions" in sec and not isinstance(sec["instructions"], str):
                    errors.append(_err("schema_validation", f"{sec_path}.instructions", "invalid_string", "'instructions' must be a string."))
                if "question_type" in sec and sec["question_type"] not in (*SUPPORTED_QUESTION_TYPES, "mixed"):
                    errors.append(
                        _err(
                            "schema_validation",
                            f"{sec_path}.question_type",
                            "unsupported_question_type",
                            f"Unsupported section question_type '{sec['question_type']}'.",
                        )
                    )
                if "section_marks" in sec and not (
                    (marks_optional and sec["section_marks"] is None)
                    or _is_positive_number(sec["section_marks"])
                ):
                    errors.append(_err("schema_validation", f"{sec_path}.section_marks", "invalid_marks", "'section_marks' must be a positive number."))

    if "questions" in data:
        questions = data["questions"]
        if not isinstance(questions, list) or len(questions) == 0:
            errors.append(
                _err("schema_validation", "$.questions", "empty_or_invalid_questions", "'questions' must be a non-empty list.")
            )
        else:
            for idx, q in enumerate(questions):
                q_path = f"$.questions[{idx}]"
                if not isinstance(q, dict):
                    errors.append(_err("schema_validation", q_path, "invalid_object", "Each question must be an object."))
                    continue
                for req_k in sorted(_QUESTION_REQUIRED_KEYS - set(q.keys())):
                    errors.append(_err("schema_validation", f"{q_path}.{req_k}", "missing_field", f"Missing required question field '{req_k}'."))
                for extra_k in sorted(set(q.keys()) - _QUESTION_ALLOWED_KEYS):
                    errors.append(_err("schema_validation", f"{q_path}.{extra_k}", "unexpected_extra_field", f"Unexpected extra field '{extra_k}' in question."))

                if "question_id" in q and not _is_non_empty_str(q["question_id"]):
                    errors.append(_err("schema_validation", f"{q_path}.question_id", "invalid_string", "'question_id' must be a non-empty string."))
                if "question_number" in q and (not _is_strict_int(q["question_number"]) or q["question_number"] <= 0):
                    errors.append(_err("schema_validation", f"{q_path}.question_number", "invalid_positive_int", "'question_number' must be a positive integer."))
                if "question_type" in q and q["question_type"] not in SUPPORTED_QUESTION_TYPES:
                    errors.append(
                        _err(
                            "schema_validation",
                            f"{q_path}.question_type",
                            "unsupported_question_type",
                            f"Unsupported question_type '{q['question_type']}'. Allowed: {', '.join(SUPPORTED_QUESTION_TYPES)}.",
                        )
                    )
                if "question_text" in q and not _is_non_empty_str(q["question_text"]):
                    errors.append(_err("schema_validation", f"{q_path}.question_text", "invalid_string", "'question_text' must be a non-empty string."))
                if "marks" in q and not (
                    (marks_optional and q["marks"] is None)
                    or _is_positive_number(q["marks"])
                ):
                    errors.append(_err("schema_validation", f"{q_path}.marks", "invalid_marks", "'marks' must be a positive number."))
                if "difficulty_level" in q and q["difficulty_level"] not in SUPPORTED_DIFFICULTIES:
                    errors.append(
                        _err(
                            "schema_validation",
                            f"{q_path}.difficulty_level",
                            "invalid_difficulty",
                            f"'difficulty_level' must be one of: {', '.join(SUPPORTED_DIFFICULTIES)}.",
                        )
                    )

                if "options" in q and q["options"] is not None:
                    if not isinstance(q["options"], list) or not all(isinstance(o, str) for o in q["options"]):
                        errors.append(_err("schema_validation", f"{q_path}.options", "invalid_options_type", "'options' must be a list of strings or null."))
                if "correct_answer" in q and q["correct_answer"] is not None and not isinstance(q["correct_answer"], str):
                    errors.append(_err("schema_validation", f"{q_path}.correct_answer", "invalid_string", "'correct_answer' must be a string or null."))
                if "source_document_id" in q and q["source_document_id"] is not None and not _is_strict_int(q["source_document_id"]):
                    errors.append(_err("schema_validation", f"{q_path}.source_document_id", "invalid_int", "'source_document_id' must be an integer or null."))
                for opt_str in ("section_id", "source_chunk_id", "source_reference", "chapter", "topic"):
                    if opt_str in q and q[opt_str] is not None and not isinstance(q[opt_str], str):
                        errors.append(_err("schema_validation", f"{q_path}.{opt_str}", "invalid_string", f"'{opt_str}' must be a string or null."))

                if "subquestions" in q and q["subquestions"] is not None:
                    subs = q["subquestions"]
                    if not isinstance(subs, list):
                        errors.append(_err("schema_validation", f"{q_path}.subquestions", "invalid_list", "'subquestions' must be a list or null."))
                    else:
                        for s_idx, sub in enumerate(subs):
                            s_path = f"{q_path}.subquestions[{s_idx}]"
                            if not isinstance(sub, dict):
                                errors.append(_err("schema_validation", s_path, "invalid_object", "Each subquestion must be an object."))
                                continue
                            for req_sk in sorted(_SUBQUESTION_REQUIRED_KEYS - set(sub.keys())):
                                errors.append(_err("schema_validation", f"{s_path}.{req_sk}", "missing_field", f"Missing subquestion field '{req_sk}'."))
                            for extra_sk in sorted(set(sub.keys()) - _SUBQUESTION_ALLOWED_KEYS):
                                errors.append(_err("schema_validation", f"{s_path}.{extra_sk}", "unexpected_extra_field", f"Unexpected extra field '{extra_sk}' in subquestion."))
                            if "label" in sub and not _is_non_empty_str(sub["label"]):
                                errors.append(_err("schema_validation", f"{s_path}.label", "invalid_string", "Subquestion 'label' must be a non-empty string."))
                            if "question_text" in sub and not _is_non_empty_str(sub["question_text"]):
                                errors.append(_err("schema_validation", f"{s_path}.question_text", "invalid_string", "Subquestion 'question_text' must be a non-empty string."))
                            if "marks" in sub and not (
                                (marks_optional and sub["marks"] is None)
                                or _is_positive_number(sub["marks"])
                            ):
                                errors.append(_err("schema_validation", f"{s_path}.marks", "invalid_marks", "Subquestion 'marks' must be a positive number."))
                            if "correct_answer" in sub and sub["correct_answer"] is not None and not isinstance(sub["correct_answer"], str):
                                errors.append(_err("schema_validation", f"{s_path}.correct_answer", "invalid_string", "Subquestion 'correct_answer' must be a string or null."))

    return errors


def _mcq_answer_matches_options(answer: str, options: list[str]) -> bool:
    ans_clean = answer.strip().lower()
    opt_cleans = [o.strip().lower() for o in options]
    if ans_clean in opt_cleans:
        return True
    # Allow single-letter answers (A/B/C/D) matching option index when >= 4 options
    if len(ans_clean) == 1 and ans_clean in ("a", "b", "c", "d", "e"):
        idx = ord(ans_clean) - ord("a")
        return 0 <= idx < len(options)
    return False


def validate_exam_semantics(data: dict[str, Any]) -> tuple[list[dict[str, str]], list[str]]:
    """Stage 3: Domain semantic validation (MCQ integrity, uniqueness, subquestions, text sanity)."""
    errors: list[dict[str, str]] = []
    warnings: list[str] = []

    section_ids: set[str] = set()
    for idx, sec in enumerate(data.get("sections", [])):
        sid = str(sec.get("section_id") or "").strip()
        if sid in section_ids:
            errors.append(_err("semantic_validation", f"$.sections[{idx}].section_id", "duplicate_section_id", f"Duplicate section_id '{sid}'."))
        section_ids.add(sid)

    seen_qids: set[str] = set()
    seen_qnums: set[int] = set()
    seen_texts: set[str] = set()

    for idx, q in enumerate(data.get("questions", [])):
        q_path = f"$.questions[{idx}]"
        qid = str(q.get("question_id") or "").strip()
        qnum = q.get("question_number")
        qtype = q.get("question_type")
        qtext = str(q.get("question_text") or "").strip()

        if qid in seen_qids:
            errors.append(_err("semantic_validation", f"{q_path}.question_id", "duplicate_question_id", f"Duplicate question_id '{qid}'."))
        seen_qids.add(qid)

        if isinstance(qnum, int) and not isinstance(qnum, bool):
            if qnum in seen_qnums:
                errors.append(_err("semantic_validation", f"{q_path}.question_number", "duplicate_question_number", f"Duplicate question_number {qnum}."))
            seen_qnums.add(qnum)

        norm_text = _WHITESPACE_RE.sub(" ", qtext.lower())
        if len(norm_text) < 3:
            errors.append(_err("semantic_validation", f"{q_path}.question_text", "trivial_question_text", "Question text is too short."))
        elif norm_text in seen_texts:
            errors.append(_err("semantic_validation", f"{q_path}.question_text", "duplicate_question_text", "Duplicate question_text detected."))
        seen_texts.add(norm_text)

        sec_ref = q.get("section_id")
        if sec_ref is not None and sec_ref.strip() and sec_ref.strip() not in section_ids:
            errors.append(_err("semantic_validation", f"{q_path}.section_id", "unknown_section_id", f"Question references unknown section_id '{sec_ref}'."))

        if qtype == "mcq":
            opts = q.get("options")
            if not isinstance(opts, list) or len(opts) < 4:
                errors.append(_err("semantic_validation", f"{q_path}.options", "invalid_mcq_options", "MCQ question must provide at least 4 options."))
            else:
                cleaned_opts = [o.strip() for o in opts if isinstance(o, str) and o.strip()]
                if len(cleaned_opts) != len(opts):
                    errors.append(_err("semantic_validation", f"{q_path}.options", "empty_mcq_option", "MCQ options must all be non-empty strings."))
                elif len({o.lower() for o in cleaned_opts}) < len(cleaned_opts):
                    errors.append(_err("semantic_validation", f"{q_path}.options", "duplicate_mcq_options", "MCQ options must be distinct."))
                ans = q.get("correct_answer")
                if not _is_non_empty_str(ans):
                    errors.append(_err("semantic_validation", f"{q_path}.correct_answer", "missing_mcq_answer", "MCQ question requires a non-empty correct_answer."))
                elif len(cleaned_opts) == len(opts) and not _mcq_answer_matches_options(ans, cleaned_opts):
                    errors.append(_err("semantic_validation", f"{q_path}.correct_answer", "unmatched_mcq_answer", "MCQ correct_answer does not match any provided option."))
        else:
            if isinstance(q.get("options"), list) and len(q["options"]) > 0:
                errors.append(_err("semantic_validation", f"{q_path}.options", "unexpected_options_for_non_mcq", f"Non-MCQ question type '{qtype}' must not contain MCQ options."))
            if qtype == "fill_in_blank" and not _is_non_empty_str(q.get("correct_answer")):
                errors.append(_err("semantic_validation", f"{q_path}.correct_answer", "missing_blank_answer", "Fill-in-the-blank question requires a non-empty correct_answer."))

        subs = q.get("subquestions")
        if isinstance(subs, list):
            if len(subs) == 0:
                errors.append(_err("semantic_validation", f"{q_path}.subquestions", "empty_subquestions_list", "'subquestions' must be null or contain at least 1 subquestion."))
            else:
                parent_has_marks = _is_positive_number(q.get("marks"))
                subs_have_marks = any(_is_positive_number(s.get("marks")) for s in subs)
                if parent_has_marks or subs_have_marks:
                    sub_marks_sum = sum(float(s["marks"]) for s in subs if _is_positive_number(s.get("marks")))
                    parent_marks = float(q["marks"]) if parent_has_marks else 0.0
                    if abs(sub_marks_sum - parent_marks) > 1e-6:
                        errors.append(
                            _err(
                                "semantic_validation",
                                f"{q_path}.subquestions",
                                "subquestion_marks_mismatch",
                                f"Subquestions marks sum ({sub_marks_sum}) does not equal parent question marks ({parent_marks}).",
                            )
                        )

        if q.get("source_document_id") is None and q.get("source_chunk_id") is None:
            warnings.append(f"Question {qid or idx + 1} has no linked source document/chunk ID.")

    return errors, warnings


def validate_exam_output(
    raw_output: Any,
    *,
    finish_reason: str | None = None,
) -> ExamValidationResult:
    """Execute the full Phase 6.4 pipeline: JSON Parsing -> Schema Validation -> Semantic Validation."""
    parsed, parse_errors = parse_llm_json_output(raw_output, finish_reason=finish_reason)
    if parse_errors or parsed is None:
        return ExamValidationResult(
            is_valid=False,
            validation_status="failed",
            validated_data=None,
            errors=parse_errors,
            warnings=[],
        )

    schema_errors = validate_exam_schema(parsed)
    if schema_errors:
        return ExamValidationResult(
            is_valid=False,
            validation_status="failed",
            validated_data=None,
            errors=schema_errors,
            warnings=[],
        )

    semantic_errors, semantic_warnings = validate_exam_semantics(parsed)
    if semantic_errors:
        return ExamValidationResult(
            is_valid=False,
            validation_status="failed",
            validated_data=None,
            errors=semantic_errors,
            warnings=semantic_warnings,
        )

    return ExamValidationResult(
        is_valid=True,
        validation_status="valid",
        validated_data=parsed,
        errors=[],
        warnings=[*parsed.get("warnings", []), *semantic_warnings],
    )


def _clip_original_response_for_repair(raw_response: str, max_chars: int) -> str:
    """Clip a malformed/truncated LLM response preserving its head and error-prone tail."""
    cleaned = raw_response.strip()
    if len(cleaned) <= max_chars:
        return cleaned
    marker = "\n... [MIDDLE OF PREVIOUS OUTPUT OMITTED] ...\n"
    if max_chars <= len(marker) + 80:
        return cleaned[-max_chars:]
    half = (max_chars - len(marker)) // 2
    head = cleaned[:half].rstrip()
    tail = cleaned[-(max_chars - len(marker) - half) :].lstrip()
    return f"{head}{marker}{tail}"


def build_validation_repair_prompt(
    original_user_prompt: str,
    errors: list[dict[str, str]],
    *,
    max_input_chars: int,
    system_prompt_len: int,
    original_response: str | None = None,
    finish_reason: str | None = None,
) -> str:
    """Build a bounded repair prompt preserving original config & context plus error + original response."""
    bullet_lines = [
        f"- [{e.get('stage')}] ({e.get('code', 'error')}) {e.get('path')}: {e.get('message')}"
        for e in errors[:10]
    ]
    is_truncated = is_truncated_finish_reason(finish_reason) or any(
        e.get("code") == "truncated_json" for e in errors
    )
    truncation_note = (
        "\nTruncation detected: Output exceeded token limits or ended early. "
        "Emit COMPACT single-line JSON (no indentation/pretty-printing) and keep question wording and model answers concise so the complete JSON finishes cleanly."
        if is_truncated
        else ""
    )

    repair_header = (
        "\n\n### PREVIOUS OUTPUT FAILED VALIDATION — FIX THESE EXACT ERRORS\n"
        "Regenerate the complete, compact JSON examination object fixing all errors below while preserving the exact schema, "
        "all required blueprint counts/marks, and strictly using the supplied syllabus/textbook context (never fabricate references):"
        f"{truncation_note}\n"
        + "\n".join(bullet_lines)
    )

    response_header = "\n\n### PREVIOUS MALFORMED OR INVALID RESPONSE (FOR DIAGNOSIS ONLY)\n"
    total_budget = max(400, max_input_chars - system_prompt_len)

    raw_orig_resp = original_response.strip() if isinstance(original_response, str) else ""
    if raw_orig_resp and len(original_user_prompt) + len(repair_header) + len(response_header) + 160 <= total_budget:
        avail_for_resp = total_budget - len(original_user_prompt) - len(repair_header) - len(response_header) - 16
        excerpt = _clip_original_response_for_repair(raw_orig_resp, min(6000, avail_for_resp))
        return f"{original_user_prompt}{repair_header}{response_header}{excerpt}"

    combined = f"{original_user_prompt}{repair_header}"
    if len(combined) <= total_budget:
        return combined

    # Only trim original_user_prompt if repair header alone leaves no room under strict cap
    avail = max(200, total_budget - len(repair_header) - 40)
    trimmed_orig = original_user_prompt[:avail].rstrip()
    return f"{trimmed_orig}\n...{repair_header}"
