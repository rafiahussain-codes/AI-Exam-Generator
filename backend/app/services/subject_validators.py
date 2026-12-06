"""Modular subject-specific validation rules for all registered subjects (Phase 8.3)."""

from __future__ import annotations

import ast
import operator
import re
from collections.abc import Callable, Mapping
from typing import Any

from app.services.paper_validation_service import build_answer_key_lookup, build_issue

SubjectValidatorFn = Callable[
    [
        Mapping[str, Any],
        dict[str, dict[str, Any]],
        Mapping[str, Any] | None,
        Mapping[str, Any] | None,
    ],
    list[dict[str, Any]],
]

_BIN_OPS: dict[type[ast.operator], Callable[[float, float], float]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}

_NUMBER_RE = re.compile(r"-?\d+(?:\.\d+)?")
_ARITH_EXPR_RE = re.compile(
    r"\b(?:evaluate|calculate|compute|simplify|find\s+the\s+value\s+of)\s*[:\-]?\s*([0-9+\-*/().\s]{3,40})",
    re.IGNORECASE,
)
_UNIT_CUE_PROMPT_RE = re.compile(
    r"\b(?:cm|mm|km|kg|g|m|sec|min|hr|hour|hours|litre|liter|ml|volt|ampere|ohm|joule|watt|newton|hz|celsius|°c|area|perimeter|speed|velocity|force|distance|mass|volume)\b",
    re.IGNORECASE,
)
_UNIT_IN_ANSWER_RE = re.compile(
    r"\b(?:cm|cm2|cm3|cm²|cm³|mm|km|kg|mg|g|m|m2|m3|m²|m³|s|sec|min|hr|hrs|hour|hours|l|ml|v|a|j|w|n|hz|sq\.?\s*units?|square\s+cm|cubic|°c)\b",
    re.IGNORECASE,
)
_BLANK_PLACEHOLDER_RE = re.compile(r"_{2,}|\(\s*\)|\[\s*\]|\.{3,}")
_URDU_CHAR_RE = re.compile(r"[\u0600-\u06FF]")
_CORRUPT_TEXT_RE = re.compile(r"\ufffd|\?{3,}")
_YEAR_OR_LOC_RE = re.compile(
    r"\b(?:1[0-9]{3}|20[0-9]{2}|century|treaty|war|empire|capital|river|mountain|continent|constitution|resolution)\b",
    re.IGNORECASE,
)
_CODE_TRACE_RE = re.compile(
    r"\b(?:output\s+of|trace|dry\s*run|following\s+code|following\s+program|syntax\s+error|predict\s+the\s+output)\b",
    re.IGNORECASE,
)
_CODE_PRESENCE_RE = re.compile(
    r"```|[{};=<>\[\]]|\b(?:print|printf|cout|cin|def |for\s*\(|while\s*\(|if\s*\(|int\s+\w+|var\s+\w+|SELECT\s+|FROM\s+)\b",
    re.IGNORECASE,
)


def _safe_eval_arithmetic(expr_text: str) -> float | None:
    cleaned = expr_text.strip().rstrip(".?!")
    if not re.fullmatch(r"[0-9+\-*/().\s]+", cleaned):
        return None
    try:
        tree = ast.parse(cleaned, mode="eval")
    except SyntaxError:
        return None

    def _eval_node(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return _eval_node(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return float(node.value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            val = _eval_node(node.operand)
            return val if isinstance(node.op, ast.UAdd) else -val
        if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
            left = _eval_node(node.left)
            right = _eval_node(node.right)
            if isinstance(node.op, ast.Div) and abs(right) < 1e-12:
                raise ZeroDivisionError
            return _BIN_OPS[type(node.op)](left, right)
        raise ValueError("Unsupported AST node")

    try:
        # Must contain at least one operator so bare numbers are not treated as equations
        if not isinstance(tree.body, ast.BinOp):
            return None
        return _eval_node(tree)
    except (ValueError, ZeroDivisionError):
        return None


def _balanced_brackets(text: str) -> bool:
    pairs = {"(": ")", "[": "]", "{": "}"}
    stack: list[str] = []
    for ch in text:
        if ch in pairs:
            stack.append(pairs[ch])
        elif ch in (")", "]", "}"):
            if not stack or stack.pop() != ch:
                return False
    return len(stack) == 0


def _has_source_ref(q: Mapping[str, Any]) -> bool:
    return any(
        [
            q.get("source_document_id") is not None,
            isinstance(q.get("source_chunk_id"), str) and q.get("source_chunk_id", "").strip(),
            isinstance(q.get("source_reference"), str) and q.get("source_reference", "").strip(),
        ]
    )


def _iter_questions(student_paper: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    raw = student_paper.get("questions")
    return [q for q in raw if isinstance(q, Mapping)] if isinstance(raw, list) else []


def _validate_mathematics(
    student_paper: Mapping[str, Any],
    ak_by_qid: dict[str, dict[str, Any]],
    subject_config: Mapping[str, Any] | None,
    blueprint: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    for q in _iter_questions(student_paper):
        qid = str(q.get("question_id") or "")
        sec_id = str(q.get("section_id") or "") or None
        qtype = str(q.get("question_type") or "")
        qtext = str(q.get("question_text") or "")
        ak_ans = str((ak_by_qid.get(qid) or {}).get("correct_answer") or "").strip()

        if not _balanced_brackets(qtext):
            issues.append(
                build_issue(
                    severity="error",
                    rule_code="MATH_UNBALANCED_EXPRESSION",
                    message=f"Mathematics question '{qid}' contains unbalanced parentheses or brackets.",
                    affected_question_ids=[qid],
                    affected_section_id=sec_id,
                    recommended_action="Fix missing or extra parentheses/brackets in the mathematical expression.",
                )
            )

        if qtype == "numerical":
            if not _NUMBER_RE.search(qtext):
                issues.append(
                    build_issue(
                        severity="warning",
                        rule_code="MATH_NUMERICAL_MISSING_DATA",
                        message=f"Numerical question '{qid}' does not contain numeric input values.",
                        affected_question_ids=[qid],
                        affected_section_id=sec_id,
                        recommended_action="Verify all given numeric data is included.",
                    )
                )
            if not ak_ans:
                issues.append(
                    build_issue(
                        severity="warning",
                        rule_code="MATH_ANSWER_KEY_MISSING",
                        message=f"Numerical question '{qid}' has no answer-key value.",
                        affected_question_ids=[qid],
                        affected_section_id=sec_id,
                        recommended_action="Provide the numerical answer and steps in the answer key.",
                    )
                )

        # Deterministic arithmetic cross-check where expression parses cleanly
        m_expr = _ARITH_EXPR_RE.search(qtext)
        if m_expr and ak_ans:
            expected_val = _safe_eval_arithmetic(m_expr.group(1))
            if expected_val is not None:
                ans_num_match = _NUMBER_RE.fullmatch(ak_ans)
                if ans_num_match:
                    actual_val = float(ans_num_match.group(0))
                    if abs(expected_val - actual_val) > 1e-4:
                        issues.append(
                            build_issue(
                                severity="error",
                                rule_code="MATH_ARITHMETIC_ANSWER_MISMATCH",
                                message=f"Arithmetic expression '{m_expr.group(1).strip()}' evaluates to {expected_val:g}, but answer key has '{ak_ans}'.",
                                affected_question_ids=[qid],
                                affected_section_id=sec_id,
                                recommended_action="Correct either the question expression or the answer-key value.",
                                evidence={"computed": expected_val, "answer_key": ak_ans},
                            )
                        )

        # Missing units check when prompt uses measurement units & answer key is bare number
        if _UNIT_CUE_PROMPT_RE.search(qtext) and ak_ans and _NUMBER_RE.fullmatch(ak_ans) and not _UNIT_IN_ANSWER_RE.search(ak_ans):
            issues.append(
                build_issue(
                    severity="warning",
                    rule_code="MATH_MISSING_UNITS",
                    message=f"Question '{qid}' involves units, but answer key '{ak_ans}' omits measurement units.",
                    affected_question_ids=[qid],
                    affected_section_id=sec_id,
                    recommended_action="Include appropriate units (e.g., cm, cm², m/s) in the answer key.",
                )
            )
    return issues


def _validate_english(
    student_paper: Mapping[str, Any],
    ak_by_qid: dict[str, dict[str, Any]],
    subject_config: Mapping[str, Any] | None,
    blueprint: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    for q in _iter_questions(student_paper):
        qid = str(q.get("question_id") or "")
        sec_id = str(q.get("section_id") or "") or None
        qtype = str(q.get("question_type") or "")
        qtext = str(q.get("question_text") or "")
        lowered = qtext.lower()

        if "comprehension" in lowered or "read the passage" in lowered:
            if len(qtext.strip()) < 160 and "\n" not in qtext:
                issues.append(
                    build_issue(
                        severity="warning",
                        rule_code="ENG_COMPREHENSION_PASSAGE_MISSING",
                        message=f"English comprehension question '{qid}' references a passage but appears to lack the reading passage text.",
                        affected_question_ids=[qid],
                        affected_section_id=sec_id,
                        recommended_action="Attach or embed the reading passage with the comprehension questions.",
                    )
                )

        if qtype == "fill_in_blank" and not _BLANK_PLACEHOLDER_RE.search(qtext):
            issues.append(
                build_issue(
                    severity="warning",
                    rule_code="ENG_BLANK_PLACEHOLDER_MISSING",
                    message=f"Fill-in-the-blank item '{qid}' does not show a visible blank placeholder (e.g., '____').",
                    affected_question_ids=[qid],
                    affected_section_id=sec_id,
                    recommended_action="Insert '____' where the student should supply the missing word.",
                )
            )

        if qtype == "long" and any(k in lowered for k in ("essay", "paragraph", "letter", "application")):
            if not re.search(r"\b\d+\s*words\b|\bparagraphs?\b|\blines\b", lowered):
                issues.append(
                    build_issue(
                        severity="suggestion",
                        rule_code="ENG_WRITING_GUIDANCE_SUGGESTION",
                        message=f"Extended writing question '{qid}' could specify expected word count or length guidance.",
                        affected_question_ids=[qid],
                        affected_section_id=sec_id,
                        recommended_action="Add word-limit or structure expectations to clarify grading criteria.",
                    )
                )
    return issues


def _validate_urdu(
    student_paper: Mapping[str, Any],
    ak_by_qid: dict[str, dict[str, Any]],
    subject_config: Mapping[str, Any] | None,
    blueprint: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    expected_dir = (subject_config or {}).get("text_direction")
    paper_dir = student_paper.get("text_direction") or (student_paper.get("formatting") or {}).get("direction")
    if expected_dir == "rtl" and paper_dir and str(paper_dir).lower() != "rtl":
        issues.append(
            build_issue(
                severity="warning",
                rule_code="URD_RTL_ALIGNMENT_CHECK",
                message="Urdu paper formatting direction differs from centralized RTL subject configuration.",
                recommended_action="Render with an RTL-compatible Urdu template.",
            )
        )

    for q in _iter_questions(student_paper):
        qid = str(q.get("question_id") or "")
        sec_id = str(q.get("section_id") or "") or None
        qtext = str(q.get("question_text") or "")

        if _CORRUPT_TEXT_RE.search(qtext):
            issues.append(
                build_issue(
                    severity="error",
                    rule_code="TEXT_ENCODING_CORRUPTED",
                    message=f"Urdu question '{qid}' contains corrupted replacement characters ('\ufffd' or '???').",
                    affected_question_ids=[qid],
                    affected_section_id=sec_id,
                    recommended_action="Rewrite or repair the corrupted Urdu text encoding.",
                )
            )

        # Mixed Urdu+English is explicitly allowed; only note prose/poetry excerpt absence
        if any(kw in qtext for kw in ("تشریح", "شعر", "اقتباس", "نظم", "غزل")):
            if "\n" not in qtext and len(qtext.strip()) < 90:
                issues.append(
                    build_issue(
                        severity="warning",
                        rule_code="URD_REFERENCE_EXCERPT_MISSING",
                        message=f"Urdu poetry/prose explanation question '{qid}' may be missing the quoted verse or excerpt.",
                        affected_question_ids=[qid],
                        affected_section_id=sec_id,
                        recommended_action="Ensure the exact verse or prose passage to explain is included.",
                    )
                )
        elif expected_dir == "rtl" and not _URDU_CHAR_RE.search(qtext) and len(qtext.strip()) > 0:
            issues.append(
                build_issue(
                    severity="suggestion",
                    rule_code="URD_LANGUAGE_SCRIPT_CHECK",
                    message=f"Question '{qid}' contains no Urdu script characters despite Urdu RTL subject setting.",
                    affected_question_ids=[qid],
                    affected_section_id=sec_id,
                    recommended_action="Confirm whether this prompt should be written in Urdu.",
                )
            )
    return issues


def _validate_islamiat(
    student_paper: Mapping[str, Any],
    ak_by_qid: dict[str, dict[str, Any]],
    subject_config: Mapping[str, Any] | None,
    blueprint: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    for q in _iter_questions(student_paper):
        qid = str(q.get("question_id") or "")
        sec_id = str(q.get("section_id") or "") or None
        qtext = str(q.get("question_text") or "")
        ak_ans = str((ak_by_qid.get(qid) or {}).get("correct_answer") or "").strip()

        if _CORRUPT_TEXT_RE.search(qtext):
            issues.append(
                build_issue(
                    severity="error",
                    rule_code="TEXT_ENCODING_CORRUPTED",
                    message=f"Islamiat question '{qid}' contains corrupted characters.",
                    affected_question_ids=[qid],
                    affected_section_id=sec_id,
                    recommended_action="Repair the corrupted question text.",
                )
            )

        # Always flag Quranic/Hadith/historical items without explicit reference for human review
        lowered = qtext.lower()
        is_sacred_or_cite = any(
            k in lowered for k in ("quran", "ayah", "surah", "hadith", "translate")
        ) or any(u in qtext for u in ("آیت", "حدیث", "ترجمہ", "سورۃ"))
        if not _has_source_ref(q) or is_sacred_or_cite:
            if not _has_source_ref(q):
                issues.append(
                    build_issue(
                        severity="warning",
                        rule_code="ISL_SOURCE_REFERENCE_REVIEW",
                        message=f"Islamiat question '{qid}' requires teacher verification of exact Surah/Ayah, Hadith, or textbook reference.",
                        affected_question_ids=[qid],
                        affected_section_id=sec_id,
                        recommended_action="Verify religious text accuracy and textbook citation before finalizing.",
                    )
                )
        if is_sacred_or_cite and not ak_ans:
            issues.append(
                build_issue(
                    severity="warning",
                    rule_code="ISL_ANSWER_REFERENCE_MISSING",
                    message=f"Islamiat translation/reference question '{qid}' is missing an answer-key entry.",
                    affected_question_ids=[qid],
                    affected_section_id=sec_id,
                    recommended_action="Add the approved translation/answer reference to the answer key.",
                )
            )
    return issues


def _validate_waqfiyat_e_aamma(
    student_paper: Mapping[str, Any],
    ak_by_qid: dict[str, dict[str, Any]],
    subject_config: Mapping[str, Any] | None,
    blueprint: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    for q in _iter_questions(student_paper):
        qid = str(q.get("question_id") or "")
        sec_id = str(q.get("section_id") or "") or None
        qtext = str(q.get("question_text") or "")

        if not _has_source_ref(q):
            issues.append(
                build_issue(
                    severity="warning",
                    rule_code="WQA_FACTUAL_SOURCE_MISSING",
                    message=f"Waqfiyat-e-Aamma factual question '{qid}' lacks a confirmed textbook/source citation.",
                    affected_question_ids=[qid],
                    affected_section_id=sec_id,
                    recommended_action="Confirm factual accuracy against the primary-grade syllabus.",
                )
            )
        if len(qtext.split()) > 35:
            issues.append(
                build_issue(
                    severity="suggestion",
                    rule_code="WQA_CLARITY_SUGGESTION",
                    message=f"Waqfiyat-e-Aamma question '{qid}' is lengthy ({len(qtext.split())} words); consider simpler wording for early grades.",
                    affected_question_ids=[qid],
                    affected_section_id=sec_id,
                    recommended_action="Shorten sentences for primary-level readability.",
                )
            )
    return issues


def _validate_science(
    student_paper: Mapping[str, Any],
    ak_by_qid: dict[str, dict[str, Any]],
    subject_config: Mapping[str, Any] | None,
    blueprint: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    for q in _iter_questions(student_paper):
        qid = str(q.get("question_id") or "")
        sec_id = str(q.get("section_id") or "") or None
        qtype = str(q.get("question_type") or "")
        qtext = str(q.get("question_text") or "")
        lowered = qtext.lower()
        ak_ans = str((ak_by_qid.get(qid) or {}).get("correct_answer") or "").strip()

        if qtype == "numerical" and (not _NUMBER_RE.search(qtext) or (_UNIT_CUE_PROMPT_RE.search(qtext) and not _UNIT_IN_ANSWER_RE.search(ak_ans) and bool(ak_ans))):
            issues.append(
                build_issue(
                    severity="warning",
                    rule_code="SCI_UNIT_OR_DATA_MISSING",
                    message=f"Science numerical question '{qid}' may be missing given values or measurement units in the answer key.",
                    affected_question_ids=[qid],
                    affected_section_id=sec_id,
                    recommended_action="Ensure physical quantities and SI units are clearly stated.",
                )
            )

        if any(k in lowered for k in ("diagram", "figure", "labelled sketch", "labeled sketch")):
            issues.append(
                build_issue(
                    severity="warning",
                    rule_code="SCI_DIAGRAM_REFERENCE_CHECK",
                    message=f"Science question '{qid}' relies on a diagram or figure reference; confirm diagram asset or drawing space is provided.",
                    affected_question_ids=[qid],
                    affected_section_id=sec_id,
                    recommended_action="Attach the referenced figure or ensure the question is self-contained for drawing.",
                )
            )
    return issues


def _validate_social_studies(
    student_paper: Mapping[str, Any],
    ak_by_qid: dict[str, dict[str, Any]],
    subject_config: Mapping[str, Any] | None,
    blueprint: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    for q in _iter_questions(student_paper):
        qid = str(q.get("question_id") or "")
        sec_id = str(q.get("section_id") or "") or None
        qtext = str(q.get("question_text") or "")

        if not _has_source_ref(q) or _YEAR_OR_LOC_RE.search(qtext):
            if not _has_source_ref(q):
                issues.append(
                    build_issue(
                        severity="warning",
                        rule_code="SST_FACTUAL_DATE_LOCATION_REVIEW",
                        message=f"Social Studies question '{qid}' involves factual history/geography claims without a linked textbook source.",
                        affected_question_ids=[qid],
                        affected_section_id=sec_id,
                        recommended_action="Verify historical dates, names, and locations against the textbook.",
                    )
                )
    return issues


def _validate_computer_science(
    student_paper: Mapping[str, Any],
    ak_by_qid: dict[str, dict[str, Any]],
    subject_config: Mapping[str, Any] | None,
    blueprint: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    for q in _iter_questions(student_paper):
        qid = str(q.get("question_id") or "")
        sec_id = str(q.get("section_id") or "") or None
        qtype = str(q.get("question_type") or "")
        qtext = str(q.get("question_text") or "")
        ak_ans = str((ak_by_qid.get(qid) or {}).get("correct_answer") or "").strip()

        if _CODE_TRACE_RE.search(qtext) and not _CODE_PRESENCE_RE.search(qtext):
            issues.append(
                build_issue(
                    severity="warning",
                    rule_code="CS_CODE_INPUT_MISSING",
                    message=f"Computer Science tracing/output question '{qid}' does not appear to include a code snippet or sample input.",
                    affected_question_ids=[qid],
                    affected_section_id=sec_id,
                    recommended_action="Include the exact code block or input needed for tracing.",
                )
            )
        if qtype != "mcq" and not ak_ans and (
            _CODE_TRACE_RE.search(qtext)
            or any(k in qtext.lower() for k in ("program", "algorithm", "flowchart", "write code", "query"))
        ):
            issues.append(
                build_issue(
                    severity="warning",
                    rule_code="CS_ANSWER_KEY_REVIEW",
                    message=f"Computer Science programming/output question '{qid}' has no expected output or solution in the answer key.",
                    affected_question_ids=[qid],
                    affected_section_id=sec_id,
                    recommended_action="Add expected program output or marking rubric to the answer key.",
                )
            )
    return issues


def _validate_other(
    student_paper: Mapping[str, Any],
    ak_by_qid: dict[str, dict[str, Any]],
    subject_config: Mapping[str, Any] | None,
    blueprint: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    # Universal rules + dynamic configurable validation_rules handled uniformly below
    return []


SUBJECT_VALIDATOR_REGISTRY: dict[str, SubjectValidatorFn] = {
    "MATH": _validate_mathematics,
    "ENG": _validate_english,
    "URD": _validate_urdu,
    "ISL": _validate_islamiat,
    "WQA": _validate_waqfiyat_e_aamma,
    "SCI": _validate_science,
    "SST": _validate_social_studies,
    "CS": _validate_computer_science,
    "OTHER": _validate_other,
}

_NAME_TO_CODE: dict[str, str] = {
    "mathematics": "MATH",
    "math": "MATH",
    "english": "ENG",
    "urdu": "URD",
    "islamiat": "ISL",
    "waqfiyat-e-aamma": "WQA",
    "waqfiyat e aamma": "WQA",
    "science": "SCI",
    "social studies": "SST",
    "computer science": "CS",
    "other": "OTHER",
}


def resolve_subject_code(
    subject_config: Mapping[str, Any] | None,
    student_paper: Mapping[str, Any],
) -> str:
    """Resolve canonical subject code from subject_configurations or paper subject_name."""
    if isinstance(subject_config, Mapping):
        code = str(subject_config.get("code") or "").strip().upper()
        if code in SUBJECT_VALIDATOR_REGISTRY:
            return code
    subj_name = str((student_paper or {}).get("subject_name") or "").strip().lower()
    return _NAME_TO_CODE.get(subj_name, "OTHER")


def run_subject_validation(
    student_paper: Mapping[str, Any],
    answer_key: list[Any] | None,
    *,
    subject_config: Mapping[str, Any] | None = None,
    blueprint: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Dispatch validation to the registered subject validator plus configured dynamic rules."""
    if not isinstance(student_paper, Mapping):
        return []

    ak_by_qid = build_answer_key_lookup(answer_key)
    code = resolve_subject_code(subject_config, student_paper)
    validator = SUBJECT_VALIDATOR_REGISTRY.get(code, _validate_other)
    issues = list(validator(student_paper, ak_by_qid, subject_config, blueprint))

    # Apply generic configurable rules from subject_configurations.validation_rules
    rules = (
        subject_config.get("validation_rules")
        if isinstance(subject_config, Mapping) and isinstance(subject_config.get("validation_rules"), Mapping)
        else {}
    )
    if rules.get("require_answer_key_for_all_types"):
        for q in _iter_questions(student_paper):
            qid = str(q.get("question_id") or "")
            sec_id = str(q.get("section_id") or "") or None
            ak_ans = str((ak_by_qid.get(qid) or {}).get("correct_answer") or "").strip()
            if not ak_ans:
                issues.append(
                    build_issue(
                        severity="warning",
                        rule_code="CONFIGURED_ANSWER_KEY_MISSING",
                        message=f"Subject configuration requires an answer key for question '{qid}'.",
                        affected_question_ids=[qid],
                        affected_section_id=sec_id,
                        recommended_action="Provide a model answer in the answer key.",
                    )
                )

    return issues
