"""Versioned JSON schema, validation, and system seed definitions for Examination Templates (Phase 7.1)."""

from __future__ import annotations

import copy
import math
import re
from collections.abc import Mapping
from typing import Any

from app.services.exceptions import ValidationError

SCHEMA_VERSION: str = "1.0"
DEFAULT_SCHOOL_NAME: str = "ALAMS SCHOOLING PAKISTAN"

TEMPLATE_CATEGORIES: tuple[str, ...] = (
    "School Examination",
    "Board Examination",
    "Objective / MCQ Examination",
    "Subjective Examination",
    "Mathematics",
    "English",
    "Urdu",
    "Islamiat",
    "Waqfiyat-e-Aamma",
    "Science",
    "Social Studies",
    "Computer Science",
    "General Purpose",
)

SUPPORTED_PAGE_SIZES: tuple[str, ...] = ("A4", "Letter", "Legal")
SUPPORTED_ORIENTATIONS: tuple[str, ...] = ("portrait", "landscape")
SUPPORTED_FONT_FAMILIES: tuple[str, ...] = (
    "serif",
    "sans-serif",
    "urdu_nastaliq",
    "monospace_mixed",
)
SUPPORTED_NUMBERING_STYLES: tuple[str, ...] = ("numeric", "alphabetic", "roman", "urdu")
SUPPORTED_MCQ_LAYOUTS: tuple[str, ...] = ("vertical", "two_column", "inline_table")
SUPPORTED_SHORT_LAYOUTS: tuple[str, ...] = ("standard", "compact", "lined")
SUPPORTED_LONG_LAYOUTS: tuple[str, ...] = ("standard", "structured", "lined")
SUPPORTED_NUMERICAL_LAYOUTS: tuple[str, ...] = ("standard", "boxed_working", "grid_table")
SUPPORTED_DIRECTIONS: tuple[str, ...] = ("ltr", "rtl")
SUPPORTED_ALIGNMENTS: tuple[str, ...] = ("left", "right")

_DANGEROUS_MARKUP_RE = re.compile(
    r"<\s*/?\s*(?:script|iframe|svg|img|object|embed|link|style|meta)\b|javascript:|on\w+\s*=",
    re.IGNORECASE,
)


def _deep_merge(base: dict[str, Any], patch: Mapping[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, val in patch.items():
        if isinstance(val, Mapping) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], val)
        else:
            out[key] = copy.deepcopy(val)
    return out


def build_default_template_config(**overrides: Any) -> dict[str, Any]:
    """Return a clean default v1.0 template configuration dictionary."""
    base: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "page": {
            "size": "A4",
            "orientation": "portrait",
            "margins": {
                "top": 20,
                "bottom": 20,
                "left": 20,
                "right": 20,
            },
        },
        "header": {
            "show_school_name": True,
            "show_logo": True,
            "show_exam_title": True,
            "show_academic_session": True,
            "show_class": True,
            "show_subject": True,
            "show_student_name": True,
            "show_roll_number": True,
            "show_date": True,
            "show_time_allowed": True,
            "show_total_marks": True,
        },
        "footer": {
            "show_page_number": True,
            "show_school_name": False,
            "show_exam_identifier": True,
            "custom_text": "",
        },
        "typography": {
            "school_name_size": 18,
            "heading_size": 16,
            "section_heading_size": 14,
            "question_size": 12,
            "instruction_size": 11,
            "line_spacing": 1.25,
            "paragraph_spacing": 6,
            "font_family": "serif",
        },
        "question_layout": {
            "numbering_style": "numeric",
            "show_marks": True,
            "show_section_headings": True,
            "mcq_layout": "two_column",
            "short_question_layout": "standard",
            "long_question_layout": "standard",
            "numerical_layout": "standard",
            "answer_lines": False,
            "answer_line_count": 3,
            "table_support": True,
        },
        "subject_options": {
            "math": {
                "working_space": False,
                "formula_friendly": False,
                "numerical_spacing": False,
            },
            "english": {
                "comprehension_layout": False,
                "grammar_section": False,
                "writing_space": False,
            },
            "urdu": {
                "direction": "ltr",
                "alignment": "left",
                "numbering_style": "numeric",
                "urdu_font_scale": 1.0,
            },
            "science": {
                "diagram_space": False,
                "table_support": True,
                "definition_highlight": False,
            },
            "computer_science": {
                "code_block_support": False,
                "output_question_support": False,
                "table_support": True,
            },
        },
        "branding": {
            "use_school_defaults": True,
            "custom_school_name": None,
            "custom_footer_text": None,
        },
    }
    if overrides:
        return _deep_merge(base, overrides)
    return base


def validate_safe_text(
    value: Any,
    field: str,
    errors: dict[str, str],
    *,
    max_length: int,
    allow_empty: bool = True,
    allow_null: bool = False,
) -> str | None:
    """Validate untrusted plain text input, blocking script/HTML markup."""
    if value is None:
        if allow_null:
            return None
        if allow_empty:
            return ""
        errors[field] = f"{field} is required."
        return ""
    if not isinstance(value, str):
        errors[field] = f"{field} must be a string."
        return "" if not allow_null else None

    cleaned = value.strip()
    if not allow_empty and not cleaned:
        errors[field] = f"{field} cannot be empty."
        return ""
    if len(cleaned) > max_length:
        errors[field] = f"{field} must be at most {max_length} characters."
        return ""
    if _DANGEROUS_MARKUP_RE.search(cleaned):
        errors[field] = f"{field} contains disallowed HTML or script content."
        return ""
    return cleaned


def _check_unknown_keys(
    obj: Mapping[str, Any],
    allowed: set[str] | frozenset[str],
    prefix: str,
    errors: dict[str, str],
) -> None:
    extra = sorted(set(obj.keys()) - set(allowed))
    if extra:
        errors[prefix] = f"Unsupported property/properties: {', '.join(extra)}."


def _validate_bool(value: Any, field: str, errors: dict[str, str]) -> bool:
    if not isinstance(value, bool):
        errors[field] = f"{field} must be a boolean."
        return False
    return value


def _validate_number(
    value: Any,
    field: str,
    errors: dict[str, str],
    *,
    min_value: float,
    max_value: float,
    integer_only: bool = False,
) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        errors[field] = f"{field} must be a number."
        return int(min_value) if integer_only else float(min_value)
    num = float(value)
    if not math.isfinite(num):
        errors[field] = f"{field} must be finite."
        return int(min_value) if integer_only else float(min_value)
    if integer_only and not isinstance(value, int) and not num.is_integer():
        errors[field] = f"{field} must be an integer."
        return int(min_value)
    if num < min_value or num > max_value:
        errors[field] = f"{field} must be between {min_value} and {max_value}."
        return int(min_value) if integer_only else float(min_value)
    return int(round(num)) if integer_only else round(num, 2)


def _validate_choice(
    value: Any,
    allowed: tuple[str, ...],
    field: str,
    errors: dict[str, str],
) -> str:
    if not isinstance(value, str) or value not in allowed:
        errors[field] = f"{field} must be one of: {', '.join(allowed)}."
        return allowed[0]
    return value


def validate_template_configuration(raw_config: Any) -> dict[str, Any]:
    """Validate and normalize a versioned template configuration payload."""
    if not isinstance(raw_config, Mapping):
        raise ValidationError("Template configuration must be a JSON object.")

    defaults = build_default_template_config()
    errors: dict[str, str] = {}

    _check_unknown_keys(raw_config, set(defaults.keys()), "configuration", errors)
    schema_ver = raw_config.get("schema_version")
    if schema_ver != SCHEMA_VERSION:
        errors["schema_version"] = f"schema_version must be '{SCHEMA_VERSION}'."

    merged: dict[str, Any] = copy.deepcopy(defaults)
    for top_key in ("page", "header", "footer", "typography", "question_layout", "subject_options", "branding"):
        raw_section = raw_config.get(top_key)
        if raw_section is None:
            continue
        if not isinstance(raw_section, Mapping):
            errors[top_key] = f"{top_key} must be an object."
            continue
        _check_unknown_keys(raw_section, set(defaults[top_key].keys()), top_key, errors)
        if top_key == "page" and "margins" in raw_section:
            if not isinstance(raw_section["margins"], Mapping):
                errors["page.margins"] = "page.margins must be an object."
            else:
                _check_unknown_keys(
                    raw_section["margins"],
                    set(defaults["page"]["margins"].keys()),
                    "page.margins",
                    errors,
                )
        if top_key == "subject_options":
            for subj_key, subj_val in raw_section.items():
                if subj_key in defaults["subject_options"]:
                    if not isinstance(subj_val, Mapping):
                        errors[f"subject_options.{subj_key}"] = f"{subj_key} options must be an object."
                    else:
                        _check_unknown_keys(
                            subj_val,
                            set(defaults["subject_options"][subj_key].keys()),
                            f"subject_options.{subj_key}",
                            errors,
                        )
        merged[top_key] = _deep_merge(defaults[top_key], raw_section)

    if errors:
        raise ValidationError(
            "Invalid template configuration structure.",
            details=errors,
        )

    # Page validation
    page = merged["page"]
    page["size"] = _validate_choice(page["size"], SUPPORTED_PAGE_SIZES, "page.size", errors)
    page["orientation"] = _validate_choice(
        page["orientation"], SUPPORTED_ORIENTATIONS, "page.orientation", errors
    )
    for side in ("top", "bottom", "left", "right"):
        page["margins"][side] = _validate_number(
            page["margins"][side],
            f"page.margins.{side}",
            errors,
            min_value=5,
            max_value=50,
            integer_only=True,
        )

    # Header booleans
    for h_key in defaults["header"]:
        merged["header"][h_key] = _validate_bool(
            merged["header"][h_key], f"header.{h_key}", errors
        )

    # Footer
    for f_bool in ("show_page_number", "show_school_name", "show_exam_identifier"):
        merged["footer"][f_bool] = _validate_bool(
            merged["footer"][f_bool], f"footer.{f_bool}", errors
        )
    merged["footer"]["custom_text"] = (
        validate_safe_text(
            merged["footer"]["custom_text"],
            "footer.custom_text",
            errors,
            max_length=200,
            allow_empty=True,
        )
        or ""
    )

    # Typography
    typo = merged["typography"]
    typo_bounds = {
        "school_name_size": (12, 32, True),
        "heading_size": (11, 28, True),
        "section_heading_size": (10, 24, True),
        "question_size": (9, 18, True),
        "instruction_size": (8, 16, True),
        "line_spacing": (1.0, 2.5, False),
        "paragraph_spacing": (0, 24, True),
    }
    for t_key, (t_min, t_max, is_int) in typo_bounds.items():
        typo[t_key] = _validate_number(
            typo[t_key],
            f"typography.{t_key}",
            errors,
            min_value=t_min,
            max_value=t_max,
            integer_only=is_int,
        )
    typo["font_family"] = _validate_choice(
        typo["font_family"], SUPPORTED_FONT_FAMILIES, "typography.font_family", errors
    )

    # Question layout
    ql = merged["question_layout"]
    ql["numbering_style"] = _validate_choice(
        ql["numbering_style"],
        SUPPORTED_NUMBERING_STYLES,
        "question_layout.numbering_style",
        errors,
    )
    for b_key in ("show_marks", "show_section_headings", "answer_lines", "table_support"):
        ql[b_key] = _validate_bool(ql[b_key], f"question_layout.{b_key}", errors)
    ql["mcq_layout"] = _validate_choice(
        ql["mcq_layout"], SUPPORTED_MCQ_LAYOUTS, "question_layout.mcq_layout", errors
    )
    ql["short_question_layout"] = _validate_choice(
        ql["short_question_layout"],
        SUPPORTED_SHORT_LAYOUTS,
        "question_layout.short_question_layout",
        errors,
    )
    ql["long_question_layout"] = _validate_choice(
        ql["long_question_layout"],
        SUPPORTED_LONG_LAYOUTS,
        "question_layout.long_question_layout",
        errors,
    )
    ql["numerical_layout"] = _validate_choice(
        ql["numerical_layout"],
        SUPPORTED_NUMERICAL_LAYOUTS,
        "question_layout.numerical_layout",
        errors,
    )
    ql["answer_line_count"] = _validate_number(
        ql["answer_line_count"],
        "question_layout.answer_line_count",
        errors,
        min_value=1,
        max_value=15,
        integer_only=True,
    )

    # Subject options
    so = merged["subject_options"]
    for b_key in ("working_space", "formula_friendly", "numerical_spacing"):
        so["math"][b_key] = _validate_bool(so["math"][b_key], f"subject_options.math.{b_key}", errors)
    for b_key in ("comprehension_layout", "grammar_section", "writing_space"):
        so["english"][b_key] = _validate_bool(
            so["english"][b_key], f"subject_options.english.{b_key}", errors
        )
    so["urdu"]["direction"] = _validate_choice(
        so["urdu"]["direction"], SUPPORTED_DIRECTIONS, "subject_options.urdu.direction", errors
    )
    so["urdu"]["alignment"] = _validate_choice(
        so["urdu"]["alignment"], SUPPORTED_ALIGNMENTS, "subject_options.urdu.alignment", errors
    )
    so["urdu"]["numbering_style"] = _validate_choice(
        so["urdu"]["numbering_style"],
        SUPPORTED_NUMBERING_STYLES,
        "subject_options.urdu.numbering_style",
        errors,
    )
    so["urdu"]["urdu_font_scale"] = _validate_number(
        so["urdu"]["urdu_font_scale"],
        "subject_options.urdu.urdu_font_scale",
        errors,
        min_value=1.0,
        max_value=1.5,
        integer_only=False,
    )
    for b_key in ("diagram_space", "table_support", "definition_highlight"):
        so["science"][b_key] = _validate_bool(
            so["science"][b_key], f"subject_options.science.{b_key}", errors
        )
    for b_key in ("code_block_support", "output_question_support", "table_support"):
        so["computer_science"][b_key] = _validate_bool(
            so["computer_science"][b_key], f"subject_options.computer_science.{b_key}", errors
        )

    # Branding overrides
    br = merged["branding"]
    br["use_school_defaults"] = _validate_bool(
        br["use_school_defaults"], "branding.use_school_defaults", errors
    )
    br["custom_school_name"] = validate_safe_text(
        br["custom_school_name"],
        "branding.custom_school_name",
        errors,
        max_length=160,
        allow_empty=True,
        allow_null=True,
    )
    br["custom_footer_text"] = validate_safe_text(
        br["custom_footer_text"],
        "branding.custom_footer_text",
        errors,
        max_length=200,
        allow_empty=True,
        allow_null=True,
    )

    if errors:
        raise ValidationError(
            "Invalid template configuration values: "
            + "; ".join(f"{k}: {v}" for k, v in errors.items()),
            details=errors,
        )

    return merged


def build_system_template_definitions() -> list[dict[str, Any]]:
    """Return 10 distinct protected system template definitions for seeding."""
    return [
        {
            "system_code": "SYS_SCHOOL_STANDARD",
            "name": "Standard School Examination",
            "description": "Balanced school term and monthly assessment layout for Alams Schooling Pakistan.",
            "category": "School Examination",
            "pattern_code": "SCHOOL",
            "subject_code": None,
            "configuration": build_default_template_config(
                page={"margins": {"top": 18, "bottom": 18, "left": 18, "right": 18}},
                question_layout={"mcq_layout": "two_column"},
            ),
        },
        {
            "system_code": "SYS_BOARD_STANDARD",
            "name": "Board Examination Format",
            "description": "Formal PCTB/BISE board examination structure with roll-number slip header and formal typography.",
            "category": "Board Examination",
            "pattern_code": "BOARD",
            "subject_code": None,
            "configuration": build_default_template_config(
                page={"margins": {"top": 22, "bottom": 22, "left": 22, "right": 22}},
                header={"show_date": True, "show_roll_number": True, "show_student_name": True},
                footer={"show_school_name": True, "custom_text": "Board Pattern Confidential Paper"},
                typography={"school_name_size": 20, "heading_size": 16, "question_size": 11, "line_spacing": 1.3},
                question_layout={"mcq_layout": "two_column", "short_question_layout": "compact"},
            ),
        },
        {
            "system_code": "SYS_OBJECTIVE_MCQ",
            "name": "Objective / MCQ Examination",
            "description": "Compact objective assessment paper optimized for multi-column MCQs and quick bubble/tick selection.",
            "category": "Objective / MCQ Examination",
            "pattern_code": "SCHOOL",
            "subject_code": None,
            "configuration": build_default_template_config(
                page={"margins": {"top": 14, "bottom": 14, "left": 15, "right": 15}},
                typography={"heading_size": 15, "question_size": 11, "line_spacing": 1.15, "paragraph_spacing": 4},
                question_layout={
                    "mcq_layout": "two_column",
                    "short_question_layout": "compact",
                    "answer_lines": False,
                },
            ),
        },
        {
            "system_code": "SYS_SUBJECTIVE_EXAM",
            "name": "Subjective Examination",
            "description": "Extended-response examination format with structured subquestions and ruled writing lines.",
            "category": "Subjective Examination",
            "pattern_code": "SCHOOL",
            "subject_code": None,
            "configuration": build_default_template_config(
                typography={"question_size": 12, "line_spacing": 1.4, "paragraph_spacing": 10},
                question_layout={
                    "short_question_layout": "lined",
                    "long_question_layout": "lined",
                    "answer_lines": True,
                    "answer_line_count": 4,
                },
            ),
        },
        {
            "system_code": "SYS_MATHEMATICS",
            "name": "Mathematics Examination",
            "description": "Mathematics layout supporting formulas, tables, numerical problems, and boxed working space.",
            "category": "Mathematics",
            "pattern_code": "SCHOOL",
            "subject_code": "MATH",
            "configuration": build_default_template_config(
                typography={"font_family": "serif", "question_size": 12, "line_spacing": 1.35},
                question_layout={
                    "mcq_layout": "two_column",
                    "numerical_layout": "boxed_working",
                    "table_support": True,
                },
                subject_options={
                    "math": {
                        "working_space": True,
                        "formula_friendly": True,
                        "numerical_spacing": True,
                    }
                },
            ),
        },
        {
            "system_code": "SYS_ENGLISH",
            "name": "English Examination",
            "description": "English language assessment format with comprehension passages, grammar blocks, and essay space.",
            "category": "English",
            "pattern_code": "SCHOOL",
            "subject_code": "ENG",
            "configuration": build_default_template_config(
                typography={"font_family": "serif", "question_size": 12, "line_spacing": 1.35, "paragraph_spacing": 8},
                question_layout={
                    "mcq_layout": "vertical",
                    "long_question_layout": "lined",
                    "answer_lines": True,
                    "answer_line_count": 4,
                },
                subject_options={
                    "english": {
                        "comprehension_layout": True,
                        "grammar_section": True,
                        "writing_space": True,
                    }
                },
            ),
        },
        {
            "system_code": "SYS_URDU",
            "name": "Urdu Examination",
            "description": "Configurable right-to-left Urdu examination layout with Urdu typography scaling and RTL numbering.",
            "category": "Urdu",
            "pattern_code": "SCHOOL",
            "subject_code": "URD",
            "configuration": build_default_template_config(
                typography={
                    "font_family": "urdu_nastaliq",
                    "school_name_size": 20,
                    "heading_size": 17,
                    "section_heading_size": 15,
                    "question_size": 14,
                    "instruction_size": 12,
                    "line_spacing": 1.6,
                    "paragraph_spacing": 8,
                },
                question_layout={
                    "numbering_style": "urdu",
                    "mcq_layout": "two_column",
                },
                subject_options={
                    "urdu": {
                        "direction": "rtl",
                        "alignment": "right",
                        "numbering_style": "urdu",
                        "urdu_font_scale": 1.2,
                    }
                },
            ),
        },
        {
            "system_code": "SYS_SCIENCE",
            "name": "Science Examination",
            "description": "General Science template with definition highlights, data tables, numerical blocks, and diagram space.",
            "category": "Science",
            "pattern_code": "SCHOOL",
            "subject_code": "SCI",
            "configuration": build_default_template_config(
                typography={"font_family": "sans-serif", "question_size": 12, "line_spacing": 1.3},
                question_layout={
                    "numerical_layout": "boxed_working",
                    "table_support": True,
                },
                subject_options={
                    "science": {
                        "diagram_space": True,
                        "table_support": True,
                        "definition_highlight": True,
                    }
                },
            ),
        },
        {
            "system_code": "SYS_COMPUTER_SCIENCE",
            "name": "Computer Science Examination",
            "description": "Computer Science format tailored for code-snippet tracing, output questions, and truth/trace tables.",
            "category": "Computer Science",
            "pattern_code": "SCHOOL",
            "subject_code": "CS",
            "configuration": build_default_template_config(
                typography={"font_family": "monospace_mixed", "question_size": 11, "line_spacing": 1.3},
                question_layout={
                    "long_question_layout": "structured",
                    "table_support": True,
                },
                subject_options={
                    "computer_science": {
                        "code_block_support": True,
                        "output_question_support": True,
                        "table_support": True,
                    }
                },
            ),
        },
        {
            "system_code": "SYS_GENERAL_PURPOSE",
            "name": "General Purpose Examination",
            "description": "Clean minimalist multi-subject layout suitable for weekly quizzes, monthly tests, and revisions.",
            "category": "General Purpose",
            "pattern_code": "SCHOOL",
            "subject_code": "OTHER",
            "configuration": build_default_template_config(
                page={"margins": {"top": 15, "bottom": 15, "left": 15, "right": 15}},
                header={"show_student_name": True, "show_roll_number": False, "show_date": True},
                typography={"font_family": "sans-serif", "question_size": 11, "line_spacing": 1.2},
            ),
        },
    ]
