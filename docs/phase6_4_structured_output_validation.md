# ExamCraft AI — Phase 6.4: Structured Output Validation

**Organization:** Alams Schooling Pakistan  
**Phase Status:** COMPLETE  
**Scope:** Canonical examination JSON schema, 3-stage validation pipeline (`JSON Parsing -> Schema Validation -> Semantic Validation`), bounded repair retry integration (`exam_generation_service.py`), and prompt alignment (`prompt_templates.py`). Phase 6.5 (Blueprint Validation), Phase 6.6 (Generation API), and Phase 6.7 (Frontend) remain out of scope.

---

## 1. Canonical Examination Output Schema

Defined strictly in [`backend/app/services/exam_output_validator.py`](../backend/app/services/exam_output_validator.py) and aligned in [`backend/app/services/prompt_templates.py`](../backend/app/services/prompt_templates.py):

- **Top-Level Examination Keys (Strict — unexpected extra keys rejected):**
  - `class_name`, `subject_name`, `curriculum`, `examination_pattern`, `examination_title` (non-empty strings)
  - `total_marks`, `time_allowed_minutes` (strict positive integers, booleans rejected)
  - `selected_chapters` (`list[str]`), `warnings` (`list[str]`)
  - `sections` (`list[dict]`, non-empty)
  - `questions` (`list[dict]`, non-empty)
- **Section Item Schema (Strict):**
  - `section_id`, `section_title`, `instructions`, `question_type`, `section_marks` (`> 0`)
- **Supported Question Types (`SUPPORTED_QUESTION_TYPES`):**
  - `mcq`, `short`, `long`, `numerical`, `definition`, `fill_in_blank`
- **Question Item Schema (Strict allowed keys):**
  - Required: `question_id`, `question_number` (positive int), `question_type`, `question_text`, `marks` (`> 0`), `difficulty_level` (`Easy|Medium|Hard`)
  - Optional allowed: `section_id`, `options`, `correct_answer`, `subquestions`, `source_document_id`, `source_chunk_id`, `source_reference`, `chapter`, `topic`
- **Nested Subquestion Schema (Strict allowed keys):**
  - Required: `label`, `question_text`, `marks` (`> 0`); optional: `correct_answer`

---

## 2. Three-Stage Validation Pipeline & Responsibility Boundary

```
Raw LLM Output
  ├─> Stage 1: parse_llm_json_output()    -> code-fence strip, JSON syntax & root-dict check
  ├─> Stage 2: validate_exam_schema()     -> required keys, strict types, extra-field rejection, supported enums
  └─> Stage 3: validate_exam_semantics()  -> uniqueness (section_id, question_id, question_number, text),
                                             MCQ >= 4 distinct options + matched answer, fill_in_blank answer,
                                             subquestion marks sum consistency, source linkage warnings
```

- **Phase 6.4 vs. Phase 6.5 Boundary:** Phase 6.4 checks structural & per-question semantic validity **only** and intentionally does **not** enforce blueprint total-marks or section question-count equality against `paper_configurations` (handled in Phase 6.5).
- **Failure Integrity:** Invalid outputs never get silently stripped or converted into valid success responses. Callers receive `ValidatedExamGenerationResult(is_valid=False, validation_status="failed", validated_data=None, errors=[...], retry_count=...)` (or `LLMResponseError` when `raise_on_invalid=True`).

---

## 3. Bounded Repair Retry Integration

Integrated into [`exam_generation_service.py`](../backend/app/services/exam_generation_service.py) via `generate_validated_exam()`:
- Works standalone (`use_syllabus_retrieval=False`) or chained directly with Phase 6.3 syllabus-aware retrieval (`use_syllabus_retrieval=True`, preserving retrieved context across repair retries).
- `max_validation_retries` is strictly bounded (`0 <= retries <= 2`, default `1`) to prevent infinite retry loops.
- `build_validation_repair_prompt()` injects up to 10 concise error paths/messages within `LLM_MAX_INPUT_CHARS` and exposes zero API keys.
- Token `LLMUsage` and attempt counts accumulate cleanly across initial and repair calls.

---

## 4. Files Created & Modified

- **Created:** [`backend/app/services/exam_output_validator.py`](../backend/app/services/exam_output_validator.py)
- **Modified:** [`backend/app/services/prompt_templates.py`](../backend/app/services/prompt_templates.py) (aligned JSON output contract to Phase 6.4 strict schema & 6 question types)
- **Modified:** [`backend/app/services/exam_generation_service.py`](../backend/app/services/exam_generation_service.py) (`generate_validated_exam()`, `ValidatedExamGenerationResult`, `_prepare_syllabus_context_and_prompt()`, `_sum_usage()`)
- **Created:** [`tests/test_phase6_4_output_validation.py`](../tests/test_phase6_4_output_validation.py)
- **Created:** [`docs/phase6_4_structured_output_validation.md`](../docs/phase6_4_structured_output_validation.md)

---

## 5. Tests Executed & Exact Results

- **TDD Initial Failure:** Confirmed `ImportError` (`ValidatedExamGenerationResult`) prior to implementation.
- **Phase 6.4 Unit & Integration Suite ([`tests/test_phase6_4_output_validation.py`](../tests/test_phase6_4_output_validation.py)):** **`6` passed, `0` failed, `0` skipped**:
  - `ExamOutputValidatorUnitTestCase` (`4` passed): valid payload across all 6 question types (`mcq`, `short`, `long`, `numerical`, `definition`, `fill_in_blank`); empty/invalid JSON/non-dict root rejection; missing fields, boolean marks type mismatch, extra top/question keys, empty questions list; unsupported question types, invalid/duplicate/unmatched MCQ options & answers, `0` marks, invalid nested subquestion text/marks + subquestion marks sum mismatch (`semantic_validation`), duplicate question text/IDs.
  - `ValidatedExamGenerationIntegrationTestCase` (`2` passed with Phase 6.3 ChromaDB retrieval + mocked LLM provider — zero real Gemini calls): repair retry succeeding on attempt 2 with preserved Phase 6.3 attribution and accumulated token usage; bounded retry exhaustion returning `validation_status="failed"` + `raise_on_invalid=True` raising `LLMResponseError` with zero secret leakage.
- **Full Regression Suite (`python -m unittest discover -s tests -v`):** **`74` passed, `0` failed, `0` skipped** across Phases 2–6.4 (`11` test files).

---

## 6. Remaining Limitations

1. Blueprint matching against requested `paper_configurations` counts and `total_marks` belongs to Phase 6.5.
2. REST endpoint exposure (`/api/exams/generate`, DB persistence) and frontend rendering belong to Phases 6.6–6.7.
3. Optional source-attribution verification against retrieved chunk IDs inside the validator (rather than prompt warning only) can be tightened alongside Phase 6.5 blueprint rules.
