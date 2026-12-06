# ExamCraft AI — Phase 6.5: Examination Blueprint and Business Rules

**Organization:** Alams Schooling Pakistan  
**Phase Status:** COMPLETE  
**Scope:** Examination Blueprint Engine (`blueprint_service.py`), optional-question & mixed-type marks math, difficulty distribution rounding policy, prompt/orchestration integration (`prompt_templates.py`, `exam_generation_service.py`), and post-generation blueprint compliance verification. Phases 6.6–10 remain out of scope.

---

## 1. Blueprint Structure

Implemented in [`backend/app/services/blueprint_service.py`](../backend/app/services/blueprint_service.py):

- **`QuestionTypeSpec`:** `(question_type, question_count, marks_per_question)` allowing different marks and counts per question type within a section.
- **`BlueprintSection`:** `(section_id, section_title, instructions, question_type_specs, question_types, total_questions, questions_to_attempt, is_compulsory, section_total_marks, section_printed_marks, chapter_constraints)`.
  - Single-type sections enforce that all generated questions in that section match that single `question_type`.
  - Mixed-type sections set Phase 6.4 section `question_type="mixed"` and enforce exact per-type counts and per-type marks inside that section.
- **`ExaminationBlueprint`:** Stores paper-level metadata (`config_id`, `source_mode`, `class_id`/`class_name`, `subject_id`/`subject_name`, `curriculum_id`/`curriculum`, `examination_pattern`, `examination_title`, `total_marks`, `total_printed_marks`, `duration_minutes`, `difficulty_level`, `difficulty_targets`, `total_printed_questions`, `total_questions_to_attempt`, `sections`, `chapters_or_topics`, `selected_chapter_ids`, `instructions`, `saved_configuration_fields`, `supplied_blueprint_overrides`, `chapter_validation_status`, `warnings`).

---

## 2. Business Rules & Optional-Question Calculations

1. **Positive Marks & Counts:** `total_marks` (`1–500`), `duration_minutes` (`5–360`), per-type `question_count >= 1`, and `marks_per_question >= 1` are strictly enforced before RAG or LLM calls.
2. **Optional vs. Compulsory Rules:**
   - `1 <= questions_to_attempt <= total_questions`.
   - When `is_compulsory=True`, `questions_to_attempt` must equal `total_questions`.
   - **Mixed-Type Optional Restriction:** Optional sections (`questions_to_attempt < total_questions`) with unequal `marks_per_question` across question types are rejected cleanly with `ValidationError` because student-selected attempted marks would be mathematically ambiguous. Mixed types with unequal marks are supported cleanly in compulsory sections, or in optional sections where all items share equal marks per question.
3. **Printed vs. Attempted Marks:**
   - `section_printed_marks = sum(spec.question_count * spec.marks_per_question)`
   - `section_total_marks` (attempted marks) `= section_printed_marks` if compulsory, else `questions_to_attempt * marks_per_question`.
   - `sum(section.section_total_marks) == blueprint.total_marks` is strictly enforced without silently mutating `total_marks`.
   - Saved flat configurations (`mcq_count`, `short_question_count`, `long_question_count`) synthesize compulsory sections using defaults (`MCQ=1`, `Short=2`, `Long=5`, `Numerical=4`) or caller-supplied `section_marks` overrides; impossible combinations (e.g., `5×1 + 6×2 = 17 != 50`) are rejected immediately.

---

## 3. Difficulty Distribution & Rounding Policy

- **Scope Basis (`total_printed_questions`):** Difficulty counts and percentages apply to **all printed questions** on the paper (`sum(sec.total_questions)`), ensuring balanced difficulty across the full printed option pool when optional choices exist.
- **Supported Input Modes:**
  1. Single-level `difficulty_level` (`Easy`, `Medium`, `Hard`): assigns `100%` of printed questions to that level and rejects contradictory non-zero allocations for other difficulties.
  2. Exact count map (`{"Easy": cE, "Medium": cM, "Hard": cH}`): must sum strictly to `total_printed_questions`.
  3. Percentage map (`{"Easy": pE, "Medium": pM, "Hard": pH}` summing to `100`): converted into exact integer counts using **Largest Remainder (Hamilton) rounding** with deterministic tie-break order `("Medium", "Easy", "Hard")`, guaranteeing zero rounding drift (`sum == total_printed_questions`).

---

## 4. Blueprint Persistence & Schema Distinction (Zero Database Changes)

- **No DB changes in Phase 6.5:** Existing `paper_configurations` only persists flat counts (`mcq_count`, `short_question_count`, `long_question_count`), `selected_chapter_ids`, `total_marks`, `time_allowed_minutes`, and `difficulty_level`.
- `ExaminationBlueprint` cleanly tracks:
  - `saved_configuration_fields`: values loaded from SQLite `paper_configurations`.
  - `supplied_blueprint_overrides`: custom `sections`, `section_marks`, `difficulty_distribution`, and `chapters_or_topics` provided at generation time.
  - `source_mode`: `"saved_configuration"` | `"saved_configuration_with_overrides"` | `"custom_blueprint"`.
- *Future Persistence Approach (Phase 6.6+):* If saved custom section blueprints need database persistence later, an additive nullable `blueprint_json` TEXT column on `paper_configurations` (or snapshot column on `generated_papers` in Phase 6.6) can store custom section/difficulty specifications cleanly without breaking Phase 3–5 schemas.

---

## 5. Chapter Validation & Actual Data Reality

- Inspecting SQLite schema v3 confirmed **no `chapters` table exists** and `paper_configurations.selected_chapter_ids` defaults to `'[]'`.
- `_validate_chapter_metadata_ownership()` performs truthful checks without inventing schema records:
  - If numeric `selected_chapter_ids` are supplied without a `chapters` table, sets `chapter_validation_status="unverified_no_chapters_table"` and records a warning.
  - When string chapter constraints are supplied and indexed ChromaDB chunks carry populated `chapter` metadata, verifies the chapter exists in the target `(class_id, subject_id)` scope and rejects cross-class/subject mismatches (`ValidationError`). Otherwise reports `unverified_no_chapter_metadata`.

---

## 6. Integrated Generation Workflow (`exam_generation_service.py`)

`generate_blueprint_validated_exam()` executes:
1. Receive raw input or load saved SQLite configuration (`config_id`) + overrides.
2. `build_examination_blueprint()` & `validate_examination_blueprint()` (fail fast before RAG or LLM).
3. Phase 6.3 `retrieve_syllabus_aware_context()` (when `use_syllabus_retrieval=True`).
4. Phase 6.2 `build_prompt_bundle()` rendering section counts, optional attempt instructions, per-type marks, and difficulty targets.
5. Call configured `BaseLLMProvider` (`generate_validated_exam`).
6. Phase 6.4 `validate_exam_output()` (JSON -> Schema -> Semantics).
7. Phase 6.5 `validate_exam_against_blueprint()` (total marks, duration, sections, per-type counts & marks, attempted vs printed marks, difficulty targets).
8. Bounded repair retries (`max_validation_retries <= 2`) returning exact discrepancies without silently deleting questions or mutating `total_marks`.

---

## 7. Files Created & Modified

- **Created:** [`backend/app/services/blueprint_service.py`](../backend/app/services/blueprint_service.py)
- **Modified:** [`backend/app/services/exam_output_validator.py`](../backend/app/services/exam_output_validator.py) (allow section `question_type="mixed"` alongside `SUPPORTED_QUESTION_TYPES`)
- **Modified:** [`backend/app/services/prompt_templates.py`](../backend/app/services/prompt_templates.py) (render `section_blueprints` and `difficulty_targets`)
- **Modified:** [`backend/app/services/exam_generation_service.py`](../backend/app/services/exam_generation_service.py) (`generate_blueprint_validated_exam()`, `BlueprintExamGenerationResult`, `_blueprint_to_generation_input()`)
- **Created:** [`tests/test_phase6_5_blueprint.py`](../tests/test_phase6_5_blueprint.py)
- **Created:** [`docs/phase6_5_examination_blueprint.md`](../docs/phase6_5_examination_blueprint.md)

---

## 8. Testing Results

- **Initial TDD Failure Check:** Confirmed `ModuleNotFoundError: No module named 'app.services.blueprint_service'`.
- **Phase 6.5 Unit & Integration Suite ([`tests/test_phase6_5_blueprint.py`](../tests/test_phase6_5_blueprint.py)):** **`7` passed, `0` failed, `0` skipped** (`7.427s`) covering mixed types with different marks, optional-question attempted vs printed totals, Largest Remainder percentage rounding, invalid totals/counts/marks/optional ambiguity rejections, contradictory difficulty rejections, cross-class chapter rejection, saved SQLite `config_id` loading (`bad_cfg_id` blocked vs `overrides` succeeded), Phase 6.3 + 6.4 + 6.5 E2E with mocked LLM bounded repair recovery, and strict rejection after retry exhaustion.
- **Full Regression Suite (`python -m unittest discover -s tests -v`):** **`81` passed, `0` failed, `0` skipped** across Phases 2–6.5 (`13` test files, zero live Gemini API calls consumed).

---

## 9. Known Limitations

1. Strict chapter-ownership validation remains constrained until a `chapters` table and automatic chapter/topic extraction are introduced.
2. Custom section-level blueprints (`section_blueprints`, `difficulty_distribution`) are not yet persisted in `paper_configurations` (scheduled alongside Phase 6.6 API persistence).
3. REST API routes (`/api/exams/generate`, Phase 6.6) and frontend blueprint/preview UI (Phase 6.7) remain out of scope.
