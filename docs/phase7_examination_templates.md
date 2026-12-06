# ExamCraft AI — Phase 7: Examination Templates & School Branding

**Organization:** Alams Schooling Pakistan  
**Phase Status:** COMPLETE (Backend, Migration, Branding, Frontend Views, Static & HTTP/API Integration Verified; Browser UI E2E Requires Manual Run)  
**Scope:** Reusable Examination Template Library, Versioned Template Configuration Schema, Template Designer & Sample Preview, Institutional School Branding & Raster Logo Upload, Template Versioning, and Non-Regenerating Generation Integration. Phases 8–10 remain untouched.

---

## 1. Architecture & Decoupling Principle

Phase 7 enforces strict separation between **AI question generation** and **presentation formatting**:

$$\text{Validated Exam Data} + \text{Selected Template} + \text{School Branding} \rightarrow \text{Formatted Presentation Preview}$$

- **AI Generation (`Phase 6.1–6.6`):** Produces template-independent JSON separated into student-facing `data.paper` and teacher-facing `data.answer_key`. The LLM is never instructed to emit HTML, CSS, or layout markup.
- **Template Engine (`Phase 7`):** Stores reusable page/header/footer/typography/question-layout/subject-specific settings in SQLite (`paper_templates`, `template_versions`) alongside institutional defaults (`school_settings`).
- **Template Switching:** Changing templates on the Generate Paper screen re-renders `data.paper` client-side via `ExamCraftPaperViewer.applyTemplatePresentation()` without calling `/api/exams/generate` or the LLM again, while keeping `data.answer_key` strictly isolated.

---

## 2. Database Schema & Migration 4

Implemented in [`backend/app/models/schemas.py`](../backend/app/models/schemas.py) (`_migration_004_phase7_templates_and_branding`):

1. **`paper_templates`:**
   - `id` (PK), `system_code` (`TEXT UNIQUE`, `NULL` for custom templates), `name`, `description`, `category`, `examination_pattern_id` (`FK -> examination_patterns(id)`), `class_id` (`FK -> classes(id)`), `subject_id` (`FK -> subjects(id)`), `is_system` (`0|1`), `is_active` (`0|1`), `current_version` (`INTEGER >= 1`), `created_at`, `updated_at`.
2. **`template_versions`:**
   - `id` (PK), `template_id` (`FK -> paper_templates(id) ON DELETE CASCADE`), `version_number` (`INTEGER >= 1`), `configuration_json` (`TEXT`), `change_note` (`TEXT`), `created_at`.
   - `UNIQUE (template_id, version_number)`.
3. **`school_settings`:**
   - Singleton (`id INTEGER PRIMARY KEY CHECK (id = 1)`), `school_name` (default `'ALAMS SCHOOLING PAKISTAN'`), `logo_filename` (internal UUID filename only), `logo_mime_type`, `address`, `contact_information`, `default_academic_session`, `default_exam_heading`, `default_footer_text`, `updated_at`.
4. **`paper_configurations` Integration:**
   - Reuses existing nullable `template_id INTEGER`.
   - Adds nullable `template_version_number INTEGER` guarded by `PRAGMA table_info(paper_configurations)` so legacy v3 rows (`template_id = NULL`) remain preserved untouched.
5. **Indexes Created:**
   - `idx_paper_templates_category_active` on `paper_templates(category, is_active)`
   - `idx_paper_templates_subject_pattern` on `paper_templates(subject_id, examination_pattern_id)`
   - `idx_template_versions_template_ver` on `template_versions(template_id, version_number DESC)`
   - `idx_paper_configurations_template_id` on `paper_configurations(template_id)`

**Migration Execution:** Migrations run automatically and idempotently on Flask startup (`initialize_database()`). Upgrading from schema v3 -> v4 preserves existing drafts cleanly.

---

## 3. Versioned Template Configuration Schema (`v1.0`)

Validated strictly by [`backend/app/services/template_schema.py`](../backend/app/services/template_schema.py):
- `schema_version`: `"1.0"`
- `page`: `size` (`A4`, `Letter`, `Legal`), `orientation` (`portrait`, `landscape`), `margins` (`top`, `bottom`, `left`, `right`: `5–50` mm)
- `header`: boolean toggles for `show_school_name`, `show_logo`, `show_exam_title`, `show_academic_session`, `show_class`, `show_subject`, `show_student_name`, `show_roll_number`, `show_date`, `show_time_allowed`, `show_total_marks`
- `footer`: `show_page_number`, `show_school_name`, `show_exam_identifier`, sanitized plain-text `custom_text` (`<= 200` chars)
- `typography`: `font_family` (`serif`, `sans-serif`, `urdu_nastaliq`, `monospace_mixed`), `school_name_size` (`12–32`), `heading_size` (`11–28`), `section_heading_size` (`10–24`), `question_size` (`9–18`), `instruction_size` (`8–16`), `line_spacing` (`1.0–2.5`), `paragraph_spacing` (`0–24`)
- `question_layout`: `numbering_style` (`numeric`, `alphabetic`, `roman`, `urdu`), `show_marks`, `show_section_headings`, `mcq_layout` (`vertical`, `two_column`, `inline_table`), `short_question_layout` (`standard`, `compact`, `lined`), `long_question_layout` (`standard`, `structured`, `lined`), `numerical_layout` (`standard`, `boxed_working`, `grid_table`), `answer_lines`, `answer_line_count` (`1–15`), `table_support`
- `subject_options`:
  - `math`: `working_space`, `formula_friendly`, `numerical_spacing`
  - `english`: `comprehension_layout`, `grammar_section`, `writing_space`
  - `urdu`: `direction` (`ltr`/`rtl`), `alignment` (`left`/`right`), `numbering_style` (`numeric`/`urdu`), `urdu_font_scale` (`1.0–1.5`)
  - `science`: `diagram_space`, `table_support`, `definition_highlight`
  - `computer_science`: `code_block_support`, `output_question_support`, `table_support`
- `branding`: `use_school_defaults`, optional `custom_school_name`, optional `custom_footer_text`

Unknown keys at any nesting level and dangerous HTML/script patterns (`<script`, `</`, `<svg`, `<iframe`, `javascript:`, `on*=`) are rejected with `400 Validation Error`.

---

## 4. Seeded System Templates & Versioning Behavior

Ten distinct protected system templates (`is_system = 1`) are seeded idempotently via `system_code`:
1. `SYS_SCHOOL_STANDARD` — Standard School Examination
2. `SYS_BOARD_STANDARD` — Board Examination Format
3. `SYS_OBJECTIVE_MCQ` — Objective / MCQ Examination
4. `SYS_SUBJECTIVE_EXAM` — Subjective Examination
5. `SYS_MATHEMATICS` — Mathematics Examination (`MATH`, working space & boxed numericals)
6. `SYS_ENGLISH` — English Examination (`ENG`, comprehension/grammar/writing space)
7. `SYS_URDU` — Urdu Examination (`URD`, RTL direction, right alignment, Urdu numbering & scaling)
8. `SYS_SCIENCE` — Science Examination (`SCI`, diagram space, tables, definitions)
9. `SYS_COMPUTER_SCIENCE` — Computer Science Examination (`CS`, code blocks, output tracing, tables)
10. `SYS_GENERAL_PURPOSE` — General Purpose Examination (`OTHER`)

**Protection & Versioning Rules:**
- Direct edits (`PUT`) and deletion (`DELETE`) on `is_system = 1` templates return `403 System Template Protected`.
- `POST /api/templates/<id>/duplicate` clones any system or custom template into an editable custom template (`is_system = 0`, `current_version = 1`).
- Editing a custom template creates an immutable new row in `template_versions` (`version_number = current_version + 1`), keeping earlier versions unchanged.
- Deleting a custom template referenced by `paper_configurations` is blocked with `409 Template Referenced`.
- Restoring an older version appends a new immutable version (`v(N+1)`) copied from the selected snapshot.

---

## 5. School Branding & Logo Security

Implemented in [`backend/app/services/branding_service.py`](../backend/app/services/branding_service.py) and [`backend/app/routes/branding.py`](../backend/app/routes/branding.py):
- Defaults to `school_name = "ALAMS SCHOOLING PAKISTAN"` with clean placeholder when no logo is uploaded.
- **Raster Upload Enforcement:**
  - Allowed formats: PNG (`image/png`), JPEG (`image/jpeg`), WEBP (`image/webp`) only.
  - Size cap: `2 MB` (`2 * 1024 * 1024` bytes).
  - Validates both file extension and actual binary signatures/frame headers (`IHDR`+`IEND`, JPEG SOF+EOI, RIFF/WEBP VP8 chunks). Rejects SVG, HTML, spoofed text files, and oversized binaries with `400 Validation Error`.
  - Saves assets outside SQLite under `STORAGE_DIR/branding/logos/` with randomized UUID filenames (`logo_<hex>.<ext>`), path traversal guards (`_safe_storage_path`), and immediate file handle release when serving via `io.BytesIO`.
  - API responses expose `logo_url: "/api/settings/branding/logo"` (`has_logo: true|false`) and never expose internal filesystem paths.

---

## 6. REST API Endpoints

### Templates ([`backend/app/routes/templates.py`](../backend/app/routes/templates.py))
- `GET /api/templates/meta` — Supported categories, scope lists, layout enums, defaults.
- `GET /api/templates` — Filterable list (`search`, `category`, `subject_id`, `class_id`, `pattern_id`, `is_system`, `is_active`).
- `GET /api/templates/<id>` — Template details + current configuration.
- `POST /api/templates` — Create custom template (`201`).
- `PUT /api/templates/<id>` — Update custom template creating new version (`200`; `403` on system template).
- `DELETE /api/templates/<id>` — Delete unreferenced custom template (`200`; `403` system; `409` referenced).
- `POST /api/templates/<id>/duplicate` — Clone template into independent custom copy (`201`).
- `POST /api/templates/<id>/activate` / `deactivate` — Toggle `is_active` (`200`).
- `GET /api/templates/<id>/versions` — Immutable version history (`200`).
- `POST /api/templates/<id>/versions/<version_number>/restore` — Restore historical version as new version (`200`).

### Branding ([`backend/app/routes/branding.py`](../backend/app/routes/branding.py))
- `GET /api/settings/branding` — Retrieve singleton school settings.
- `PUT /api/settings/branding` — Update school settings.
- `POST /api/settings/branding/logo` — Upload/replace raster logo (`multipart/form-data`, field `logo`).
- `GET /api/settings/branding/logo` — Serve logo bytes cleanly (`404` when unset; `X-Content-Type-Options: nosniff`).
- `DELETE /api/settings/branding/logo` — Remove logo and restore placeholder.

### Configuration & Generation Association ([`configurations.py`](../backend/app/routes/configurations.py), [`paper_generation_api_service.py`](../backend/app/services/paper_generation_api_service.py))
- `PATCH /api/paper-configurations/<config_id>/template` — `{"template_id": <int|null>}` associates an active template (and pins `template_version_number`) or clears it.
- `POST /api/paper-configurations` — Accepts optional `template_id`.
- `POST /api/exams/generate` — Accepts optional `template_id` (or reads associated `config.template_id`), returning additive `data.selected_template` cleanly without altering required Phase 6.6 fields or LLM prompts.

---

## 7. Frontend Implementation & Answer-Key Isolation

- **Template Library, Preview, Version History & Designer:** [`frontend/js/templates.js`](../frontend/js/templates.js), [`frontend/css/templates.css`](../frontend/css/templates.css), [`frontend/index.html`](../frontend/index.html).
  - Previews display static sample data and carry the explicit banner: `SAMPLE TEMPLATE PREVIEW — NOT A GENERATED EXAMINATION`.
- **School Branding Screen:** [`frontend/js/branding.js`](../frontend/js/branding.js) integrated into `#view-settings`.
- **Generate Paper Integration & Presentation Layer:** [`frontend/js/generator.js`](../frontend/js/generator.js), [`frontend/js/paper_viewer.js`](../frontend/js/paper_viewer.js), [`frontend/js/api.js`](../frontend/js/api.js), [`frontend/js/app.js`](../frontend/js/app.js).
  - Switching `#gen-template-select` after generation updates `#student-paper-container` immediately via `ExamCraftPaperViewer.renderGeneratedExamResult()` using cached `lastGeneratedResponse` without triggering any new `/api/exams/generate` request.
  - All user/template/branding strings render exclusively through `document.createElement` and `textContent` (zero `innerHTML` sinks).
  - `data.answer_key` stays strictly isolated inside `#answer-key-container` and is never rendered into student paper views or student print output (`printing-student-paper`).

---

## 8. Testing and Quality Assurance

### Baseline Verification
- Verified prior baseline before Phase 7 edits: `94` tests passing across `15` test modules (`54.341s`).

### TDD Red → Green Evidence
1. **Phase 7.1 (`tests/test_phase7_1_template_schema.py`):** Initial Red run failed (`ModuleNotFoundError: app.services.template_schema`). After implementing `template_schema.py` and Migration 4, plus adding a v3-to-v4 legacy upgrade test, `seed_reference_data` was hardened for pre-v4 tables and all `6` schema/migration tests passed.
2. **Phase 7.2 (`tests/test_phase7_2_template_api.py`):** Initial Red run failed (`4` tests: `404 != 200` / `404 != 201` / `KeyError: 'data'`). After implementing `template_service.py`, `routes/templates.py`, and configuration association, all `4` tests passed.
3. **Phase 7.3 (`tests/test_phase7_3_branding_api.py`):** Initial Red run failed (`3` tests: `404 != 200` / `404 != 400`). After implementing `branding_service.py` and fixing Windows logo handle locking in `routes/branding.py` (`io.BytesIO`), all `3` tests passed.
4. **Phase 7.4–7.6 (`tests/test_phase7_4_frontend_integration.py`):** Initial Red run failed (`3` static frontend failures). After implementing frontend views/modules, all `4` tests passed.

### Latest Executed Automated Commands & Results
- **Phase 7 Suite (`7.1–7.4`):**
  - Command: `.\backend\.venv\Scripts\python.exe -m unittest tests\test_phase7_1_template_schema.py tests\test_phase7_2_template_api.py tests\test_phase7_3_branding_api.py tests\test_phase7_4_frontend_integration.py -v`
  - Result: **`Ran 17 tests in 10.307s — OK`** (`0` failed, `0` skipped).
- **Complete Regression Suite (Phases 1–7, all 19 test files):**
  - Command: `.\backend\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v`
  - Result: **`Ran 111 tests in 60.640s — OK`** (`0` failed, `0` skipped; generation API test uses deterministic `_StubExamLLMProvider`, `_StubCollection`, and `_FakeSentenceTransformer` test doubles).

### Browser E2E Testing Status
- **Not Executed:** `node`, `npm`, `playwright`, `selenium`, and `chrome_devtools` MCP browser tools are not available in this environment. No browser DOM runtime E2E steps were executed; only Python unit, API integration, HTTP serving, and static HTML/JS/CSS safety contract checks ran automatically.

---

## 9. Known Limitations

- **Browser Runtime Verification Pending Manual Acceptance:** Real DOM events, CSS visual rendering across viewports, Urdu font rendering availability on the target OS, and `window.print()` preview require manual verification in Chrome or Microsoft Edge.
- **No Persistent Exam Archive / Export Yet:** Exporting formatted DOCX/PDF papers and archiving generated examinations remain scoped for Phase 8 / Phase 9.

---

## 10. Manual Browser Acceptance Checklist

1. Start backend (`.\backend\.venv\Scripts\python.exe backend\run.py`) and static frontend (`.\backend\.venv\Scripts\python.exe -m http.server 5500 --bind 127.0.0.1 -d frontend`).
2. Open `http://127.0.0.1:5500` in Chrome or Edge.
3. Click **Template Library** -> confirm all 10 system templates load -> filter by Subject (`Urdu`, `Mathematics`) and Search -> click **Preview** and confirm `SAMPLE TEMPLATE PREVIEW — NOT A GENERATED EXAMINATION` appears (including RTL layout on Urdu).
4. Click **Duplicate** on a system template -> confirm Designer opens with an editable custom clone -> change margins (`25` mm), typography, or subject options -> click **Create Custom Template** / **Save as New Version** -> open **Versions** and confirm `v1` and `v2` persist cleanly across page reload -> verify **Edit** and **Delete** are absent on system templates and deletion prompts confirmation on custom templates.
5. Open **Settings** -> verify default `ALAMS SCHOOLING PAKISTAN` -> upload a valid PNG/JPEG/WEBP logo -> confirm SVG/text files are rejected -> verify logo persists across reload -> click **Save Branding Settings**.
6. Open **Generate Examination Paper** -> select a configuration and choose a template in **Section 4** -> click **Generate Paper** (with valid syllabus or `allow_supplementary_only` checked) -> confirm paper renders with branding/logo/template styles -> switch `#gen-template-select` (e.g., Standard -> Mathematics -> Urdu) -> confirm Network tab shows **zero new `POST /api/exams/generate` calls**, questions remain identical, and `Answer Key` stays strictly isolated from `Student Paper` and Student Print preview.
