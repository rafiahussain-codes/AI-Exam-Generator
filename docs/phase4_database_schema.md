# ExamCraft AI — Phase 4 Document Management Schema (Migration 2)

**Organization:** Alams Schooling Pakistan  
**Database Engine:** SQLite (`database/examcraft.db`)  
**Schema Version:** `2`  

---

## 1. Storage Layout (`storage/`)

- **Original Uploaded Files:** `storage/documents/originals/<uuid4>.<ext>` (never uses client-supplied filenames on disk; never stores binary files in SQLite)
- **Extracted Plain Text:** `storage/documents/extracted/<uuid4>.txt` (UTF-8 output prepared for future Phase 5 RAG indexing)

---

## 2. New Tables

### 2.1 `documents`
Stores document metadata, safe server filenames, upload attributes, and processing state.

| Column | Data Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` | Unique document ID |
| `original_filename` | `TEXT` | `NOT NULL` | Sanitized client display filename |
| `stored_filename` | `TEXT` | `NOT NULL UNIQUE` | Server-generated `<uuid>.<ext>` |
| `extracted_filename` | `TEXT` | `NULL` | Server-generated `<uuid>.txt` |
| `class_id` | `INTEGER` | `NOT NULL REFERENCES classes(id) ON DELETE RESTRICT` | Target class |
| `subject_id` | `INTEGER` | `NOT NULL REFERENCES subjects(id) ON DELETE RESTRICT` | Target subject |
| `curriculum_id` | `INTEGER` | `NOT NULL REFERENCES curricula(id) ON DELETE RESTRICT` | Curriculum/board |
| `document_type` | `TEXT` | `NOT NULL CHECK (document_type IN ('Syllabus', 'Textbook', 'Notes', 'Previous Examination Paper', 'Reference Material'))` | Document category |
| `academic_year` | `TEXT` | `NOT NULL DEFAULT ''` | Optional academic year |
| `edition` | `TEXT` | `NOT NULL DEFAULT ''` | Optional textbook/syllabus edition |
| `file_format` | `TEXT` | `NOT NULL CHECK (file_format IN ('pdf', 'docx', 'txt'))` | Validated file extension |
| `file_size` | `INTEGER` | `NOT NULL CHECK (file_size > 0)` | File size in bytes |
| `page_count` | `INTEGER` | `NOT NULL DEFAULT 0 CHECK (page_count >= 0)` | Extracted page/section count |
| `extracted_char_count` | `INTEGER` | `NOT NULL DEFAULT 0 CHECK (extracted_char_count >= 0)` | Character count of extracted text |
| `processing_status` | `TEXT` | `NOT NULL DEFAULT 'Uploaded' CHECK (processing_status IN ('Uploaded', 'Processing', 'Processed', 'Failed', 'Requires Attention'))` | Processing lifecycle status |
| `error_message` | `TEXT` | `NOT NULL DEFAULT ''` | Diagnostic message when `Failed` or `Requires Attention` |
| `uploaded_at` | `TEXT` | `NOT NULL DEFAULT (CURRENT_TIMESTAMP)` | Upload timestamp |
| `processed_at` | `TEXT` | `NULL` | Last processing completion timestamp |
| `updated_at` | `TEXT` | `NOT NULL DEFAULT (CURRENT_TIMESTAMP)` | Last update timestamp |
| *(table)* | — | `FOREIGN KEY (class_id, subject_id) REFERENCES class_subjects(class_id, subject_id) ON DELETE RESTRICT` | Enforces configured class–subject mapping |

### 2.2 `document_contents`
Stores extracted text and document role classification (`syllabus_source` vs. `content_source` vs. `supplementary`) for clean separation between official syllabus definitions and textbook content.

| Column | Data Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` | Content record ID |
| `document_id` | `INTEGER` | `NOT NULL UNIQUE REFERENCES documents(id) ON DELETE CASCADE` | 1-to-1 link to `documents` |
| `document_role` | `TEXT` | `NOT NULL CHECK (document_role IN ('syllabus_source', 'content_source', 'supplementary'))` | Preserves Syllabus vs. Textbook distinction |
| `extracted_text` | `TEXT` | `NOT NULL DEFAULT ''` | Extracted plain text |
| `metadata_json` | `TEXT` | `NOT NULL DEFAULT '{}'` | Structural extraction metadata (e.g., page stats) |
| `created_at` | `TEXT` | `NOT NULL DEFAULT (CURRENT_TIMESTAMP)` | Creation timestamp |
| `updated_at` | `TEXT` | `NOT NULL DEFAULT (CURRENT_TIMESTAMP)` | Update timestamp |
