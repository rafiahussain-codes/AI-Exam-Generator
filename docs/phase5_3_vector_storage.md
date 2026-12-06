# ExamCraft AI — Phase 5.3 ChromaDB Vector Storage Architecture

**Organization:** Alams Schooling Pakistan  
**Vector Store:** ChromaDB (`chromadb.PersistentClient`)  
**Storage Directory:** `vector_store/` (configured via `VECTOR_STORE_DIR`)  
**Collection Name:** `examcraft_document_chunks` (configured via `CHROMA_COLLECTION_NAME`, distance metric: `cosine`)

---

## 1. Architecture Overview

1. **Relational Source of Truth (SQLite):** `database/examcraft.db` stores `documents`, `document_contents`, and `document_chunks` (including deterministic `chunk_uid = doc_<doc_id>_chunk_<chunk_index>`).
2. **File Storage (`storage/`):** Original PDF/DOCX/TXT files and extracted `.txt` files remain in `storage/documents/`.
3. **Vector Storage (ChromaDB in `vector_store/`):** Stores 384-dimensional embeddings (`intfloat/multilingual-e5-small`), chunk text (`documents`), and scalar metadata (`metadatas`) indexed by `chunk_uid`.

---

## 2. Collection & Metadata Design

Each record in `examcraft_document_chunks` stores:

- **`id`:** Deterministic `chunk_uid` (e.g., `doc_2_chunk_0`)
- **`embedding`:** Normalized 384-dimensional `float` vector
- **`document`:** Extracted chunk text
- **`metadata`:** Scalar fields derived strictly from actual SQLite/extraction data:
  - `chunk_uid` (`str`)
  - `document_id` (`int`)
  - `class_id` (`int`)
  - `subject_id` (`int`)
  - `curriculum_id` (`int`)
  - `document_type` (`str`: `Syllabus`, `Textbook`, `Notes`, `Previous Examination Paper`, `Reference Material`)
  - `document_role` (`str`: `syllabus_source`, `content_source`, or `supplementary`)
  - `chunk_index` (`int`)
  - `original_filename` (`str`)
  - Optional actual attributes when non-empty: `class_name`, `subject_name`, `curriculum_code`, `academic_year`, `edition`, `file_format`, `page_count`, `chapter`, `topic`

---

## 3. Indexing & Lifecycle Guarantees

- **Idempotent Upsert + Stale Pruning:** `index_document_vectors()` generates embeddings via Phase 5.2, upserts new/updated chunks into ChromaDB, and removes any leftover stale IDs for `document_id` so re-indexing or replacing a document with fewer chunks never leaves duplicate or stale vectors.
- **Document Replacement / Reprocessing:** If an already-indexed document is replaced (`PUT /api/documents/<id>`) or reprocessed (`POST /api/documents/<id>/process` or `/reprocess`), ChromaDB is automatically updated when extraction succeeds, or cleared if extraction yields `Failed` / `Requires Attention`.
- **Document Deletion:** Deleting a document (`DELETE /api/documents/<id>`) removes all associated vectors from ChromaDB alongside its SQLite records and `storage/` files.

---

## 4. API Endpoints (Phase 5.3)

- `POST /api/documents/<int:doc_id>/index` — Generates embeddings from Phase 5.1 chunks and upserts them into ChromaDB. Returns `document_id`, `chunks_processed`, `vectors_stored`, `stale_vectors_removed`, `indexing_status`, and metadata without exposing raw embedding arrays.
- `GET /api/documents/<int:doc_id>/index` — Returns current ChromaDB indexing status, `vectors_count`, and `document_roles` for `doc_id`.

---

## 5. Running Tests

```powershell
cd "D:\ExamCraft AI"
.\backend\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
