# ExamCraft AI — Phase 6.6: Paper Generation REST API

**Organization:** Alams Schooling Pakistan  
**Phase Status:** COMPLETE  
**Scope:** Flask REST API endpoints exposing the Phase 6.1–6.5 paper generation pipeline (`GET /api/exams/provider-status`, `POST /api/exams/generate`), strict request validation, HTTP error mapping, and student-paper vs. teacher answer-key separation. Phase 6.7 (Frontend Integration) remains separate.

---

## 1. Implemented Files

- [`backend/app/routes/exams.py`](../backend/app/routes/exams.py) — Flask blueprint `exams_bp` (`/api/exams/provider-status`, `/api/exams/generate`).
- [`backend/app/routes/__init__.py`](../backend/app/routes/__init__.py) — Registers `exams_bp` under `/api`.
- [`backend/app/services/paper_generation_api_service.py`](../backend/app/services/paper_generation_api_service.py) — Strict request parsing, fail-fast orchestration, blueprint serialization, and student/answer-key splitting.
- [`tests/test_phase6_6_paper_generation_api.py`](../tests/test_phase6_6_paper_generation_api.py) — TDD API contract, security, error-mapping, and separation tests.

---

## 2. API Endpoints & Exact Schemas

### 2.1 `GET /api/exams/provider-status`

Returns safe, secret-free LLM provider readiness metadata (never exposes `LLM_API_KEY`).

**Response `200 OK`:**
```json
{
  "status": "success",
  "data": {
    "configured": true,
    "provider": "gemini",
    "model": "gemini-3.5-flash-lite",
    "timeout_seconds": 45.0,
    "max_retries": 2,
    "max_output_tokens": 4096,
    "max_input_chars": 24000,
    "temperature": 0.2,
    "supported_providers": ["gemini"]
  }
}
```

### 2.2 `POST /api/exams/generate`

Requires `Content-Type: application/json` with a JSON object. Unknown top-level fields and unknown `overrides` keys are rejected with `400 Bad Request`.

**Request Body Schema:**
- `config_id` (`int >= 1`, mutually exclusive with `blueprint`): Saved `paper_configurations.id`.
- `blueprint` (`object`, mutually exclusive with `config_id`): Full custom blueprint matching `build_examination_blueprint()`.
- `overrides` (`object`, optional): Allowed keys only: `section_marks`, `marks_per_question`, `difficulty_distribution`, `chapters_or_topics`, `selected_chapter_ids`, `sections`, `total_marks`, `duration_minutes`, `time_allowed_minutes`, `difficulty_level`, `mcq_count`, `short_question_count`, `long_question_count`, `numerical_count`, `instructions`, `examination_title`.
- `allow_supplementary_only` (`boolean`, optional, default `false`).
- `use_syllabus_retrieval` (`boolean`, optional, default `true`).
- `max_distance` (`number`, optional, `0.0 < value <= 2.0`).
- `syllabus_top_k` (`int`, optional, `1..RETRIEVAL_MAX_TOP_K`).
- `textbook_top_k` (`int`, optional, `1..RETRIEVAL_MAX_TOP_K`).
- `supplementary_top_k` (`int`, optional, `1..RETRIEVAL_MAX_TOP_K`).
- `max_validation_retries` (`int`, optional, `0..2`, default `1`).
- `temperature` (`number`, optional, `0.0..2.0`).
- `max_output_tokens` (`int`, optional, `256..32768`).

**Success Response `200 OK`:**
```json
{
  "status": "success",
  "success": true,
  "message": "Examination paper generated and validated successfully.",
  "data": {
    "paper": {
      "class_name": "Class 9",
      "subject_name": "Mathematics",
      "curriculum": "PCTB",
      "examination_pattern": "School",
      "examination_title": "Class 9 Mathematics Mid-Term",
      "total_marks": 50,
      "time_allowed_minutes": 90,
      "selected_chapters": ["Chapter 1"],
      "sections": [
        {
          "section_id": "SEC-A",
          "section_title": "Section A — Objective (MCQs)",
          "instructions": "Attempt all MCQs.",
          "question_type": "mcq",
          "section_marks": 20
        }
      ],
      "questions": [
        {
          "question_id": "Q1",
          "question_number": 1,
          "section_id": "SEC-A",
          "question_type": "mcq",
          "question_text": "...",
          "marks": 4,
          "difficulty_level": "Easy",
          "options": ["...", "...", "...", "..."],
          "source_document_id": 1,
          "source_chunk_id": "doc1_chunk_0",
          "source_reference": "Unit 1 Matrices",
          "chapter": "Chapter 1",
          "topic": "Matrices"
        }
      ],
      "warnings": []
    },
    "answer_key": [
      {
        "question_id": "Q1",
        "question_number": 1,
        "section_id": "SEC-A",
        "question_type": "mcq",
        "marks": 4,
        "correct_answer": "Value 1A",
        "subquestion_answers": []
      }
    ],
    "blueprint": {
      "source_mode": "saved_configuration_with_overrides",
      "config_id": 1,
      "class_id": 9,
      "class_name": "Class 9",
      "subject_id": 1,
      "subject_name": "Mathematics",
      "curriculum_id": 1,
      "curriculum": "PCTB",
      "examination_pattern": "School",
      "examination_title": "Class 9 Mathematics Mid-Term",
      "total_marks": 50,
      "total_printed_marks": 50,
      "duration_minutes": 90,
      "difficulty_level": "Mixed",
      "difficulty_targets": null,
      "total_printed_questions": 11,
      "total_questions_to_attempt": 11,
      "chapters_or_topics": ["Chapter 1"],
      "selected_chapter_ids": [],
      "instructions": "Attempt all questions carefully.",
      "chapter_validation_status": "verified_against_indexed_metadata",
      "sections": []
    },
    "blueprint_summary": {
      "total_printed_questions": 11,
      "expected_printed_questions": 11,
      "attempted_marks": 50.0,
      "expected_attempted_marks": 50,
      "difficulty_actual": {"Easy": 2, "Medium": 9, "Hard": 0},
      "difficulty_target": null
    },
    "syllabus_status": "syllabus_verified",
    "warnings": [],
    "conflicts": [],
    "source_attribution": [],
    "context_stats": {},
    "generation_meta": {
      "provider": "gemini",
      "model": "gemini-3.5-flash-lite",
      "attempts": 1,
      "retry_count": 0,
      "validation_status": "valid",
      "usage": {
        "prompt_tokens": 150,
        "completion_tokens": 220,
        "total_tokens": 370
      }
    }
  }
}
```

> **Student/Teacher Separation Guarantee:** `correct_answer` is stripped from `data.paper.questions` and `data.paper.questions[*].subquestions` and returned exclusively in `data.answer_key`. Items with no returned `correct_answer` or subquestion answers are omitted from `data.answer_key` rather than fabricated.

---

## 3. Error Response Format & Status Mapping

All error responses use the standard Flask `ApiError` JSON envelope:
```json
{
  "status": "error",
  "error": "<Error Type>",
  "message": "<Human-readable detail>",
  "details": {}
}
```

| HTTP Status | `error` Value | Trigger Condition |
| :--- | :--- | :--- |
| `400` | `Validation Error` | Non-JSON body, missing/both `config_id` and `blueprint`, unknown top-level/override fields, invalid parameter types or ranges |
| `402` | `LLM Quota Exceeded` | Upstream provider quota/billing exhaustion |
| `404` | `Not Found` | Referenced `config_id` not present in SQLite |
| `422` | `Blueprint Validation Error` | Blueprint marks/sections/difficulty/chapter rules invalid |
| `422` | `Missing Official Syllabus` | No `syllabus_source` document found while `allow_supplementary_only=false` (`details.syllabus_status = "missing_syllabus_blocked"`) |
| `422` | `Exam Output Validation Error` | LLM response or generated exam failed schema/semantic/blueprint validation after bounded retries |
| `429` | `LLM Rate Limit Exceeded` | Upstream rate limit persisted after retries |
| `502` | `LLM Authentication Error` | Upstream provider rejected credentials |
| `503` | `LLM Configuration Error` / `LLM Provider Unavailable` | Provider missing/misconfigured or upstream unreachable |
| `504` | `LLM Request Timeout` | Upstream LLM request exceeded configured timeout |

---

## 4. Testing and Quality Assurance

- **Phase 6.6 Unit & API Integration Suite:** `.\backend\.venv\Scripts\python.exe -m unittest tests\test_phase6_6_paper_generation_api.py -v`
  - **Result:** `Ran 7 tests in 4.378s — OK` (`0` failures, `0` skipped; uses deterministic `_StubExamLLMProvider`, `_StubCollection`, and `_FakeSentenceTransformer`).
  - Covered: provider status & zero-secret exposure, malformed/unsupported field rejection, missing `config_id` (`404`), pre-LLM/pre-RAG invalid blueprint rejection (`422`), missing official syllabus blocking (`422`) and `allow_supplementary_only=true` opt-in (`200` + warning), saved config + overrides end-to-end separation (`data.paper` vs `data.answer_key`), custom optional section + subquestions, CORS headers, and all HTTP error mappings (`402`, `422`, `429`, `502`, `503`, `504`).
- **Complete Backend Regression Suite:** `.\backend\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v`
  - **Result:** `Ran 88 tests in 27.062s — OK` (`0` failures, `0` skipped across all 14 test modules).
