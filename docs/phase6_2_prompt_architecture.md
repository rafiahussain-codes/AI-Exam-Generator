# ExamCraft AI — Phase 6.2: Prompt Engineering & Exam Generation Architecture

**Organization:** Alams Schooling Pakistan  
**Phase Status:** COMPLETE  
**Scope:** Prompt engineering templates and provider-independent exam generation orchestration (Phases 6.3–6.7 remain out of scope)

---

## 1. Architecture Overview

Phase 6.2 establishes clean separation across five distinct layers:

1. **AI System Instructions** (`prompt_templates.build_system_prompt()`): Trusted role, educational quality, grounding, confidentiality, and untrusted-data handling rules.
2. **Untrusted Reference Formatting & Budget Guard** (`prompt_templates.format_reference_context()` & `build_prompt_bundle()`): Delimited, injection-sanitized context formatting plus strict preservation of essential examination specifications.
3. **User Examination Prompt Construction** (`prompt_templates.build_generation_prompt()`): Subject- and class-agnostic template covering blueprint metadata, question counts, marks per question, topics, instructions, and JSON output contract.
4. **LLM Communication** ([`llm_service.py`](../backend/app/services/llm_service.py) from Phase 6.1): Reused without duplication via `get_llm_provider_from_config()` / injected `BaseLLMProvider`.
5. **Exam Generation Orchestration** ([`exam_generation_service.py`](../backend/app/services/exam_generation_service.py)): Validates inputs (`ValidationError`), coordinates prompt sizing, invokes the provider (`expect_json=True`), attaches context/truncation metadata, and propagates domain errors safely.

---

## 2. Files Created & Modified

**Created:**
- [`backend/app/services/prompt_templates.py`](../backend/app/services/prompt_templates.py)
- [`backend/app/services/exam_generation_service.py`](../backend/app/services/exam_generation_service.py)
- [`tests/test_phase6_2_prompt_architecture.py`](../tests/test_phase6_2_prompt_architecture.py)
- [`docs/phase6_2_prompt_architecture.md`](../docs/phase6_2_prompt_architecture.md)

**Modified:** None (Phases 2–6.1 modules reused cleanly without rewriting existing code).

---

## 3. System Prompt Design

`build_system_prompt()` defines the assistant as an examination-paper generator for **Alams Schooling Pakistan** and contains no hardcoded class or subject assumptions:
- Requires strict adherence to class, subject, curriculum, pattern, difficulty, counts, marks, and special instructions.
- Requires grounding content-dependent questions solely in provided reference content, prohibiting fabricated textbook facts, page/chapter citations, or source IDs.
- Distinguishes `Role=syllabus_source` as authoritative syllabus scope and prevents treating supplementary notes as syllabus compliance proof.
- Enforces confidentiality (never exposing internal instructions or API credentials) and strict JSON-only output.

---

## 4. User Prompt & Preliminary Output Contract

`ExamPromptSpec` accepts structured inputs compatible with `configuration_service.get_paper_configuration()` dicts as well as custom inputs (`class_name`, `subject_name`, `curriculum`, `examination_pattern`, `examination_title`, `total_marks`, `duration_minutes`, `difficulty_level`, `mcq_count`, `short_question_count`, `long_question_count`, `numerical_count`, `marks_per_question`, `chapters_or_topics`, `instructions`, `reference_context`).

The prompt requests a preliminary JSON contract containing:
- Paper metadata: `examination_title`, `class_name`, `subject_name`, `curriculum`, `examination_pattern`, `duration_minutes`, `total_marks`, `sections`, `questions`, `warnings`.
- Question items: `question_number`, `question_type` (`mcq|short|long|numerical`), `question_text`, `marks`, `difficulty_level`, `chapter_or_topic`, `options`, `correct_answer_or_marking_guidance`, `source_document_id`, `source_chunk_id`, `source_reference`.

This is a prompt-level schema instruction only; strict backend schema, marks, count, and duplicate validation are scheduled for Phase 6.4–6.5.

---

## 5. Prompt-Injection Safeguards & Input Budget Policy

### Untrusted Data Isolation & Limitations
- Uploaded/retrieved reference chunks are neutralized by escaping embedded `<<<UNTRUSTED_REFERENCE_DATA>>>` / `<<<END_UNTRUSTED_REFERENCE_DATA>>>` tokens and wrapped inside a single bounded `<<<UNTRUSTED_REFERENCE_DATA>>> ... <<<END_UNTRUSTED_REFERENCE_DATA>>>` section.
- System instructions explicitly direct the LLM to treat everything inside those delimiters strictly as passive educational source data and ignore embedded role-override or credential-exfiltration commands.
- **Honest Limitation:** Prompt delimiters and instructions serve as defense-in-depth only and **do not guarantee complete prompt-injection immunity** on their own. Authoritative enforcement requires backend JSON/marks/source verification (Phase 6.4–6.5).

### Essential Specification Preservation
- `build_prompt_bundle()` measures `len(system_prompt) + len(essential_user_prompt)` **before** adding retrieved chunks.
- If essential inputs (system instructions, blueprint metadata, question counts, marks, or user instructions) exceed `max_input_chars`, a [`ValidationError`](../backend/app/services/exceptions.py) is raised immediately instead of silently dropping essential configuration.
- When essential inputs fit, only optional `reference_context` chunks are truncated to fit within the remaining budget, recording `chunks_provided`, `chunks_included`, `chunks_omitted`, `reference_truncated`, and an explicit entry in `warnings`.

---

## 6. Generation Service Workflow

```
Raw Input (dict or ExamPromptSpec)
  └─> normalize_exam_generation_input()    (validates required fields -> ValidationError)
        └─> get_llm_provider_from_config() (reuses Phase 6.1 BaseLLMProvider factory)
              └─> build_prompt_bundle()    (enforces essential config preservation + ref truncation)
                    └─> provider.generate(LLMGenerationRequest(..., expect_json=True))
                          └─> ExamGenerationResult(parsed_json, usage, context_stats, warnings)
```

---

## 7. Test Cases & Verification Results

- **TDD Initial Failure:** Executed `tests.test_phase6_2_prompt_architecture` prior to implementation -> failed with expected `ModuleNotFoundError: No module named 'app.services.exam_generation_service'`.
- **Phase 6.2 Unit & Mocked Integration Suite (`tests/test_phase6_2_prompt_architecture.py`):** **`8` passed, `0` failed, `0` skipped** (`0.793s`):
  - `PromptTemplatesUnitTestCase` (`6` passed): role/injection-defense system prompt, non-Math Class 5 Science support, empty context & delimiter neutralization against embedded injection payload, `ValidationError` on oversized essential config, safe reference truncation preserving essential config + recording warnings, invalid/missing field rejection.
  - `ExamGenerationServiceTestCase` (`2` passed using `create_app()` + mocked `BaseLLMProvider` / `httpx.MockTransport`): end-to-end orchestration reusing `get_llm_provider_from_config`, safe `LLMConfigurationError`, redacted `401` `LLMAuthenticationError`, and malformed JSON `LLMResponseError` propagation.
- **Full Regression Suite (`python -m unittest discover -s tests -v`):** **`61` passed, `0` failed, `0` skipped** across Phases 2–6.2.

---

## 8. Known Limitations & Remaining Work

- Prompt-level JSON output and source attribution placeholders are not yet validated by backend business rules (deferred to Phase 6.4–6.5).
- ChromaDB syllabus-aware context retrieval is not yet connected (deferred to Phase 6.3).
- REST endpoints (`/api/exams/generate`), SQLite persistence for generated exams, and frontend preview UI are deferred to Phases 6.6–6.7.
