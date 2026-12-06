# ExamCraft AI — Phase 6.3: Syllabus-Aware Retrieval

**Organization:** Alams Schooling Pakistan  
**Phase Status:** COMPLETE  
**Scope:** Syllabus-first multi-role retrieval orchestration reusing `retrieval_service.py` and integrated with Phase 6.2 (`exam_generation_service.py`). Phases 6.4–6.7 remain out of scope.

---

## 1. Retrieval Architecture

`syllabus_retrieval_service.py` orchestrates semantic retrieval without rebuilding ChromaDB or regenerating embeddings:

```
Config Input (class_id, subject_id, curriculum_id, topics/chapter, allow_supplementary_only)
  ├─> Validate SQLite IDs & class_subjects mapping (ValidationError on mismatch)
  ├─> Step 1: search_documents(..., document_role="syllabus_source")
  │     ├─> 0 hits & allow_supplementary_only=False -> ValidationError (blocked)
  │     └─> 0 hits & allow_supplementary_only=True  -> "missing_syllabus_supplementary_only" + warning
  ├─> Step 2: search_documents(..., document_role="content_source") (anchored to syllabus topics)
  ├─> Step 3: search_documents(..., document_role="supplementary")
  ├─> Step 4: _detect_and_filter_scope_conflicts() (exclusion phrases & mismatched unit numbers)
  ├─> Step 5: Deduplicate by chunk_id preserving authority order & full source attribution
  └─> Step 6: pack_priority_context() -> syllabus_source > content_source > supplementary
        └─> Handed off to Phase 6.2 build_prompt_bundle() & generate_exam_questions()
```

---

## 2. Source Hierarchy & Metadata Filters

- **`syllabus_source` (`Syllabus`):** Authoritative source defining examinable topics and units. Never silently overridden by textbooks or notes.
- **`content_source` (`Textbook`):** Provides definitions, explanations, and worked examples anchored to established syllabus scope.
- **`supplementary` (`Notes`, `Previous Examination Paper`, `Reference Material`):** Supporting context only; lowest priority during budget trimming and never presented as official syllabus.
- **Metadata Filters:** Reuses `retrieval_service.search_documents()` with `class_id`, `subject_id`, `curriculum_id`, `document_role`, optional `chapter`, `topic`, `top_k`, and `max_distance`. Searches never broaden silently across other classes, subjects, or curricula when results are empty.
- **Attribution Preserved:** Every kept item retains `document_id`, `chunk_id`, `chunk_index`, `document_role`, `document_type`, `filename`, `class_id`, `class_name`, `subject_id`, `subject_name`, `curriculum_id`, `curriculum_code`, `chapter`, `topic`, `cosine_distance`, and `cosine_similarity` without fabricating IDs.

---

## 3. Missing Syllabus Policy & Conflict Handling

1. **Missing Official Syllabus:** Normal generation raises `ValidationError` (`missing_syllabus_blocked`) when `document_role="syllabus_source"` yields no indexed hits. Passing explicit `allow_supplementary_only=true` allows technical testing only with `syllabus_status="missing_syllabus_supplementary_only"` and an unverified-compliance warning.
2. **Conflict & Gap Checks:**
   - Flags `missing_textbook_content` when syllabus chunks exist without matching `content_source` chunks.
   - Flags and excludes candidate textbook/supplementary chunks carrying explicit syllabus exclusion markers (e.g., `"excluded from smart syllabus"`) or unambiguous numbered `Unit N` / `Chapter N` references absent from retrieved syllabus units.
   - Detects and warns on missing `chapter`/`topic` chunk metadata and unresolvable numeric `selected_chapter_ids` (no `chapters` table exists in SQLite schema v3).

---

## 4. Context Budget Management

`pack_priority_context()` orders chunks strictly by role authority (`syllabus_source` -> `content_source` -> `supplementary`) inside the remaining `LLM_MAX_INPUT_CHARS` character budget after preserving essential configuration and system instructions:
- Authoritative `syllabus_source` chunks are kept first; if essential config or required syllabus chunks exceed available budget (`require_all_syllabus=True`), `ValidationError` is raised instead of silently truncating.
- Lower-priority `supplementary` and overflow `content_source` chunks are excluded first, recording excluded IDs in `retrieval_stats` and `warnings`.

---

## 5. Files Created & Modified

- **Created:** [`backend/app/services/syllabus_retrieval_service.py`](../backend/app/services/syllabus_retrieval_service.py)
- **Modified:** [`backend/app/services/exam_generation_service.py`](../backend/app/services/exam_generation_service.py) (`generate_exam_with_syllabus_retrieval()`, extended `ExamGenerationResult` with `syllabus_status`, `conflicts`, `source_attribution`)
- **Created:** [`tests/test_phase6_3_syllabus_retrieval.py`](../tests/test_phase6_3_syllabus_retrieval.py)
- **Created:** [`docs/phase6_3_syllabus_aware_retrieval.md`](../docs/phase6_3_syllabus_aware_retrieval.md)

---

## 6. Test Cases & Verification Results

- **TDD Initial Failure:** Confirmed `ImportError` (`generate_exam_with_syllabus_retrieval`) prior to implementation.
- **Phase 6.3 Unit & Integration Suite ([`tests/test_phase6_3_syllabus_retrieval.py`](../tests/test_phase6_3_syllabus_retrieval.py)):** **`7` passed, `0` failed, `0` skipped** (`13.328s`) using temporary SQLite DBs, real isolated ChromaDB collections, `_DeterministicAxisEncoder` stub embeddings, and mocked LLM provider (`MockP63Provider`):
  - Unit (`3` passed): priority context budget dropping `supplementary` before `textbook`/`syllabus`, `ValidationError` on syllabus exceeding budget, unmapped class-subject rejection, cross-role duplicate chunk deduplication, `VectorStoreError` propagation.
  - Integration (`4` passed): syllabus-first ordering + Class 8/English/FBISE/Unit-10 isolation + full attribution metadata; missing syllabus blocking vs explicit `allow_supplementary_only=True` warning; out-of-syllabus conflict exclusion, `missing_textbook_content`, missing chapter metadata warning, and clean empty retrieval; end-to-end integration with Phase 6.2 `generate_exam_with_syllabus_retrieval()`.
- **Full Regression Suite (`python -m unittest discover -s tests -v`):** **`68` passed, `0` failed, `0` skipped** across Phases 2–6.3.

---

## 7. Remaining Limitations

1. Heuristic unit/exclusion conflict detection cannot guarantee exhaustive semantic verification when chapters are not explicitly tagged or when topic overlap is implicit.
2. SQLite schema v3 has no `chapters` table and Document ID 2 chunks carry `chapter=null` / `topic=null`; `selected_chapter_ids` cannot yet be mapped automatically to chapter names.
3. No real `Syllabus` (`syllabus_source`) or `Textbook` (`content_source`) PDFs have been uploaded to `database/examcraft.db` yet (only Document ID 2 `Notes` exists).
