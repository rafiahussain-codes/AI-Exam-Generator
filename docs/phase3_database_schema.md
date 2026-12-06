# ExamCraft AI — Phase 3 Database Schema Specification

**Organization:** Alams Schooling Pakistan  
**Database Engine:** SQLite (`database/examcraft.db`)  
**Foreign Keys:** Enforced (`PRAGMA foreign_keys = ON;`)  
**Schema Version:** `1` (tracked via `schema_migrations` and `PRAGMA user_version`)

---

## 1. Tables

### 1.1 `schema_migrations`
Tracks applied database migrations to guarantee idempotent, non-destructive upgrades.

| Column | Data Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `version` | `INTEGER` | `PRIMARY KEY` | Sequential migration number |
| `name` | `TEXT` | `NOT NULL` | Human-readable migration name |
| `applied_at` | `TEXT` | `NOT NULL DEFAULT (CURRENT_TIMESTAMP)` | UTC timestamp of application |

### 1.2 `classes`
Stores supported academic classes (Classes 1–9 initially).

| Column | Data Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` | Class identifier |
| `name` | `TEXT` | `NOT NULL UNIQUE` | Display name (e.g., `Class 9`) |
| `grade_level` | `INTEGER` | `NOT NULL UNIQUE CHECK (grade_level BETWEEN 1 AND 12)` | Numeric grade ordering |
| `is_active` | `INTEGER` | `NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))` | Active flag |
| `created_at` | `TEXT` | `NOT NULL DEFAULT (CURRENT_TIMESTAMP)` | Creation timestamp |
| `updated_at` | `TEXT` | `NOT NULL DEFAULT (CURRENT_TIMESTAMP)` | Update timestamp |

### 1.3 `subjects`
Stores the configurable subject catalogue.

| Column | Data Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` | Subject identifier |
| `name` | `TEXT` | `NOT NULL UNIQUE` | Subject display name |
| `code` | `TEXT` | `NOT NULL UNIQUE` | Short subject code |
| `is_active` | `INTEGER` | `NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))` | Active flag |
| `created_at` | `TEXT` | `NOT NULL DEFAULT (CURRENT_TIMESTAMP)` | Creation timestamp |
| `updated_at` | `TEXT` | `NOT NULL DEFAULT (CURRENT_TIMESTAMP)` | Update timestamp |

### 1.4 `class_subjects`
Junction table explicitly defining which subjects belong to each class.

| Column | Data Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` | Mapping identifier |
| `class_id` | `INTEGER` | `NOT NULL REFERENCES classes(id) ON DELETE CASCADE` | Foreign key to `classes` |
| `subject_id` | `INTEGER` | `NOT NULL REFERENCES subjects(id) ON DELETE CASCADE` | Foreign key to `subjects` |
| `is_active` | `INTEGER` | `NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))` | Active flag |
| `created_at` | `TEXT` | `NOT NULL DEFAULT (CURRENT_TIMESTAMP)` | Creation timestamp |
| *(table)* | — | `UNIQUE (class_id, subject_id)` | Prevents duplicate mappings; enables composite FK |

### 1.5 `curricula`
Stores supported examination curricula/boards.

| Column | Data Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` | Curriculum identifier |
| `name` | `TEXT` | `NOT NULL UNIQUE` | Full curriculum name |
| `short_code` | `TEXT` | `NOT NULL UNIQUE` | Abbreviation (e.g., `PCTB`) |
| `description` | `TEXT` | `NOT NULL DEFAULT ''` | Optional notes |
| `is_active` | `INTEGER` | `NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))` | Active flag |
| `created_at` | `TEXT` | `NOT NULL DEFAULT (CURRENT_TIMESTAMP)` | Creation timestamp |
| `updated_at` | `TEXT` | `NOT NULL DEFAULT (CURRENT_TIMESTAMP)` | Update timestamp |

### 1.6 `examination_patterns`
Stores supported examination patterns (e.g., School vs. Board).

| Column | Data Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` | Pattern identifier |
| `name` | `TEXT` | `NOT NULL UNIQUE` | Pattern display name |
| `code` | `TEXT` | `NOT NULL UNIQUE` | Pattern short code |
| `description` | `TEXT` | `NOT NULL DEFAULT ''` | Pattern notes |
| `is_active` | `INTEGER` | `NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))` | Active flag |
| `created_at` | `TEXT` | `NOT NULL DEFAULT (CURRENT_TIMESTAMP)` | Creation timestamp |
| `updated_at` | `TEXT` | `NOT NULL DEFAULT (CURRENT_TIMESTAMP)` | Update timestamp |

### 1.7 `paper_configurations`
Stores validated examination paper configuration drafts (and links cleanly to future Phase 4 chapters & Phase 6 templates/generation).

| Column | Data Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` | Configuration identifier |
| `title` | `TEXT` | `NOT NULL` | Examination paper title |
| `academic_session` | `TEXT` | `NOT NULL` | Academic session (e.g., `2026-2027`) |
| `class_id` | `INTEGER` | `NOT NULL REFERENCES classes(id) ON DELETE RESTRICT` | Target class |
| `subject_id` | `INTEGER` | `NOT NULL REFERENCES subjects(id) ON DELETE RESTRICT` | Target subject |
| `curriculum_id` | `INTEGER` | `NOT NULL REFERENCES curricula(id) ON DELETE RESTRICT` | Target curriculum |
| `pattern_id` | `INTEGER` | `NOT NULL REFERENCES examination_patterns(id) ON DELETE RESTRICT` | Target examination pattern |
| `total_marks` | `INTEGER` | `NOT NULL CHECK (total_marks > 0)` | Total marks (`> 0`) |
| `time_allowed_minutes` | `INTEGER` | `NOT NULL CHECK (time_allowed_minutes > 0)` | Duration in minutes (`> 0`) |
| `difficulty_level` | `TEXT` | `NOT NULL CHECK (difficulty_level IN ('Easy', 'Medium', 'Hard', 'Mixed'))` | Target difficulty |
| `mcq_count` | `INTEGER` | `NOT NULL DEFAULT 0 CHECK (mcq_count >= 0)` | Number of MCQs |
| `short_question_count` | `INTEGER` | `NOT NULL DEFAULT 0 CHECK (short_question_count >= 0)` | Number of short questions |
| `long_question_count` | `INTEGER` | `NOT NULL DEFAULT 0 CHECK (long_question_count >= 0)` | Number of long questions |
| `instructions` | `TEXT` | `NOT NULL DEFAULT ''` | Special paper instructions |
| `selected_chapter_ids` | `TEXT` | `NOT NULL DEFAULT '[]'` | JSON list reserved for Phase 4 chapters |
| `template_id` | `INTEGER` | `NULL` | Reserved FK placeholder for Phase 6 templates |
| `status` | `TEXT` | `NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'ready', 'generated', 'archived'))` | Lifecycle status |
| `created_at` | `TEXT` | `NOT NULL DEFAULT (CURRENT_TIMESTAMP)` | Creation timestamp |
| `updated_at` | `TEXT` | `NOT NULL DEFAULT (CURRENT_TIMESTAMP)` | Update timestamp |
| *(table)* | — | `FOREIGN KEY (class_id, subject_id) REFERENCES class_subjects(class_id, subject_id) ON DELETE RESTRICT` | Enforces valid class–subject pairing |

---

## 2. Initial Seed Records

1. **`classes` (9 records):** `Class 1` (`grade_level=1`) through `Class 9` (`grade_level=9`).
2. **`subjects` (6 records):**
   - `Mathematics` (`MATH`)
   - `English` (`ENG`)
   - `Urdu` (`URD`)
   - `Science` (`SCI`)
   - `Computer Science` (`CS`)
   - `Other` (`OTHER`)
3. **`class_subjects` (1 confirmed record):**
   - `Class 9` ↔ `Mathematics` (confirmed first end-to-end test target; no unconfirmed mappings assumed for Classes 1–8 or other subjects).
4. **`curricula` (1 record):**
   - `Punjab Curriculum and Textbook Board (PCTB)` (`PCTB`)
5. **`examination_patterns` (2 records):**
   - `School Examination` (`SCHOOL`)
   - `Board Examination` (`BOARD`)
