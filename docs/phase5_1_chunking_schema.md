# ExamCraft AI — Phase 5.1 Text Chunking Schema (Migration 3)

**Organization:** Alams Schooling Pakistan  
**Database Engine:** SQLite (`database/examcraft.db`)  
**Schema Version:** `3`  

---

## 1. `document_chunks` Table

Stores ordered, overlapping text chunks derived from `Processed` documents alongside full curriculum/role metadata. Embeddings are **not** stored in SQLite; `chunk_uid` serves as the future ChromaDB document identifier in Phase 5.2/5.3.

| Column | Data Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` | Internal chunk row ID |
| `chunk_uid` | `TEXT` | `NOT NULL UNIQUE` | Unique identifier compatible with ChromaDB |
| `document_id` | `INTEGER` | `NOT NULL REFERENCES documents(id) ON DELETE CASCADE` | Parent document |
| `class_id` | `INTEGER` | `NOT NULL REFERENCES classes(id) ON DELETE RESTRICT` | Target class |
| `subject_id` | `INTEGER` | `NOT NULL REFERENCES subjects(id) ON DELETE RESTRICT` | Target subject |
| `curriculum_id` | `INTEGER` | `NOT NULL REFERENCES curricula(id) ON DELETE RESTRICT` | Curriculum/board |
| `document_type` | `TEXT` | `NOT NULL CHECK (...)` | `Syllabus`, `Textbook`, `Notes`, `Previous Examination Paper`, `Reference Material` |
| `document_role` | `TEXT` | `NOT NULL CHECK (...)` | `syllabus_source`, `content_source`, or `supplementary` |
| `original_filename` | `TEXT` | `NOT NULL` | Sanitized source document filename |
| `chunk_index` | `INTEGER` | `NOT NULL CHECK (chunk_index >= 0)` | 0-based sequential chunk index |
| `chunk_text` | `TEXT` | `NOT NULL` | Non-empty chunk text content |
| `char_count` | `INTEGER` | `NOT NULL CHECK (char_count > 0)` | Character length of `chunk_text` |
| `word_count` | `INTEGER` | `NOT NULL CHECK (word_count > 0)` | Word count of `chunk_text` |
| `metadata_json` | `TEXT` | `NOT NULL DEFAULT '{}'` | Additional metadata (academic year, edition, chunking params, etc.) |
| `created_at` | `TEXT` | `NOT NULL DEFAULT (CURRENT_TIMESTAMP)` | Creation timestamp |
| `updated_at` | `TEXT` | `NOT NULL DEFAULT (CURRENT_TIMESTAMP)` | Last update timestamp |
| *(table)* | — | `UNIQUE (document_id, chunk_index)` | Ensures deterministic chunk ordering per document |
