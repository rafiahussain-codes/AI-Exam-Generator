# ExamCraft AI — Paper Generation & Reindexing Timeout Investigation

## 1. Executive Summary

The frontend error:

```text
Request timed out after 30 seconds while contacting the backend server.
```

occurred when changing an existing document's type from `Notes` to `Syllabus` in the Document Library via full file replacement (`PUT /api/documents/2`), **not** during paper generation (`POST /api/exams/generate`, which uses `EXAM_GENERATION_TIMEOUT_MS = 120000`).

Two compounding issues caused the 30-second timeout:

1. **Cold CPU Embedding Model Initialization + Full Re-embedding:**
   - `SentenceTransformer('intfloat/multilingual-e5-small', device='cpu')` had no startup pre-warm. On the first indexing/retrieval request after backend startup, cold model loading took **47.15s** in `backend/logs/examcraft.log` (`09:34:08`–`09:34:55`) and **53.59s** in an isolated CPU benchmark, followed by **19.51s** to re-embed all 63 chunks of Document #2 (~**67.1s** total).
2. **Hardcoded 30-Second Frontend Timeouts & Missing Metadata-Only Update Endpoint:**
   - `frontend/js/api.js` hardcoded `timeoutMs: 30000` on `uploadDocument`, `replaceDocument` (`PUT`), `reprocessDocument` (`POST`), and `uploadBrandingLogo` (`POST`). Any request exceeding 30s triggered the browser `AbortController` timeout (`Request timed out after 30 seconds while contacting the backend server.`) even while the backend completed with `HTTP 200 OK` ~37s later.
   - Because there was no metadata-only `PATCH /api/documents/<id>` endpoint, changing a document's `document_type` from `Notes` to `Syllabus` forced full PDF file replacement, text re-extraction, re-chunking, and 63-chunk vector re-embedding.

---

## 2. Observed Database, Vector Store & Log State

- **Document #2 (`database/examcraft.db` & `vector_store/`):**
  - `id = 2`, `original_filename = 'Class_9_Mathematics_Definitions (2).pdf'`
  - Scope: `class_id = 9`, `subject_id = 1`, `curriculum_id = 1`
  - Current status: `document_type = 'Syllabus'`, `document_role = 'syllabus_source'`, `processing_status = 'Processed'`, `extracted_char_count = 34376`
  - Chunk / Vector parity: `chunk_cnt = 63` in SQLite, `63` vectors in ChromaDB collection `examcraft_document_chunks` with metadata `roles = {'syllabus_source'}`, `types = {'Syllabus'}`, `doc_ids = {2}`, `class_ids = {9}`, `subject_ids = {1}`.
- **Saved Configurations (`paper_configurations`) Context:**
  - Prior `422` errors logged at `09:31:37`–`09:32:35` in `backend/logs/examcraft.log` corresponded to configuration mark mismatches (e.g., Config #3 `total_marks = 50`, `mcq = 5`, `short = 6`, `long = 0`, requiring matching `section_marks` overrides such as `mcq_marks = 4`, `short_marks = 5`) and missing official syllabus while Document #2 was still marked `Notes`.

---

## 3. Implemented Fixes

### A. In-Place Metadata & Vector Role Synchronization (`PATCH /api/documents/<id>`)
- **`backend/app/services/vector_store_service.py`:** Added `sync_document_vector_metadata(conn, doc_id, ...)` to update existing ChromaDB vector metadata (`document_type`, `document_role`, `class_id`, `subject_id`, `curriculum_id`, `academic_year`, `edition`, etc.) via `collection.update(...)` without deleting or re-embedding chunks.
- **`backend/app/services/document_service.py`:** Added `update_document_metadata(conn, doc_id, metadata_payload, ...)` using `_validate_document_metadata(...)`. Updates `documents`, `document_contents.document_role`, `document_chunks` (columns and `metadata_json`), and calls `sync_document_vector_metadata(...)`. Ensures `Notes` keeps `document_role = 'supplementary'` and `Syllabus` sets `document_role = 'syllabus_source'`.
- **`backend/app/routes/documents.py`:** Added `PATCH /api/documents/<int:doc_id>` (`patch_document_metadata`) supporting JSON or form metadata updates.

### B. Background Embedding Pre-warm & Generation Telemetry
- **`backend/app/config.py`:** Added `PREWARM_EMBEDDING_MODEL` boolean flag (defaults to `True`).
- **`backend/app/services/embedding_service.py`:** Added `prewarm_embedding_model_async(model_name, device)` running on a daemon thread (`examcraft-emb-prewarm`) guarded by `_MODEL_CACHE_LOCK` so concurrent requests share the single cached `SentenceTransformer` instance.
- **`backend/app/__init__.py`:** Invokes `prewarm_embedding_model_async(...)` during `create_app()` when `not TESTING`, `PREWARM_EMBEDDING_MODEL=True`, and not inside the Werkzeug reloader parent process.
- **`backend/app/services/paper_generation_api_service.py`:** Added phase timing logs (`total`, `blueprint`, `pipeline`, `syllabus_status`, `attempts`) around `build_examination_blueprint` and `generate_blueprint_validated_exam`.

### C. Frontend Timeouts, Metadata-Only Editing & Error Clarity
- **`frontend/js/api.js`:**
  - Removed all hardcoded `timeoutMs: 30000` calls.
  - Defined explicit timeouts: `DEFAULT_TIMEOUT_MS = 10000`, `DOCUMENT_PROCESSING_TIMEOUT_MS = 180000` (upload, full replace, reprocess), `RETRIEVAL_TIMEOUT_MS = 90000` (metadata `PATCH`, retrieval search, logo upload), and `EXAM_GENERATION_TIMEOUT_MS = 120000` (preserving the Phase 6.7 120s contract).
  - Added `updateDocumentMetadata(id, data)` calling `PATCH /api/documents/<id>`.
  - Updated `AbortError` message to clarify client-side browser wait abortion vs server errors.
- **`frontend/js/documents.js`:** Updated the Edit/Replace Document form so submitting without choosing a new file calls `api.updateDocumentMetadata(...)` (`PATCH`) instead of re-uploading and re-embedding the file, while selecting a file still runs `api.replaceDocument(...)` (`PUT`).
- **`frontend/js/generator.js`:** Separated `HTTP 504` / `LLM Request Timeout` from client-side `AbortError` (`error.isTimeout`) in `formatGenerationError`, keeping duplicate-submission guard (`isGenerating`) and manual retry (`#retry-generate-btn`).

---

## 4. Verification Results

### Automated Unit & Integration Regression Suite
- Command: `.\backend\.venv\Scripts\python.exe -m unittest tests\test_timeout_and_syllabus_reindexing.py -v`
  - **Result:** `Ran 4 tests in 6.596s` — `OK` (0 failures, 0 skipped).
- Command: `.\backend\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v`
  - **Result:** `Ran 115 tests in 173.908s` — `OK` (0 failures, 0 skipped across all regression tests including Phase 6.7 and Phase 7.4).

### Live End-to-End Gemini Verification (Temporary Copy of `examcraft.db` + `vector_store/`)
- Verified against real `gemini-3.5-flash-lite` and Document #2 (`Class_9_Mathematics_Definitions (2).pdf`, 63 chunks):
  1. **Startup Pre-warm:** `create_app()` returned in `0.08s` (non-blocking); daemon thread `examcraft-emb-prewarm` loaded `intfloat/multilingual-e5-small` in `22.03s`.
  2. **Metadata Sync `Notes -> BLOCKED`:** `PATCH /api/documents/2` (`{"document_type": "Notes"}`) completed in `0.659s`, synced all `63` ChromaDB vectors to `role=['supplementary']`, and `POST /api/exams/generate` returned `HTTP 422 Missing Official Syllabus`.
  3. **Metadata Sync `Notes -> Syllabus`:** `PATCH /api/documents/2` (`{"document_type": "Syllabus"}`) completed in `0.231s` (compared to `67.1s` previously via `PUT` file replacement), updating all `63` vectors back to `role=['syllabus_source']`.
  4. **Warm Paper Generation:** `POST /api/exams/generate` (`config_id=3`, `mcq_marks=4`, `short_marks=5`) completed in `13.31s` (`HTTP 200`, `syllabus_status='syllabus_verified'`, `11` questions, `11` separated `answer_key` items, `0` leaked answers in `paper.questions`, `attempts=2`, `validation_status='valid'`, `10687` tokens; compared to `47.30s` cold).

---

## 5. Known Limitations & Operational Notes

- If a retrieval or generation request arrives within the first ~22–54 seconds of a fresh backend boot *before* the `examcraft-emb-prewarm` daemon thread finishes loading `intfloat/multilingual-e5-small`, that request still waits on `_MODEL_CACHE_LOCK` until loading finishes. Longer frontend timeouts (`180s` document processing, `90s` metadata/search, `120s` exam generation) prevent premature 30-second client aborts.
- Automated verification covered backend unit/integration tests, frontend static/contract checks, and live Flask `test_client()` generation against Gemini; an interactive headless/live browser click-through of the Document Library `PATCH` flow was not executed separately in this step.
