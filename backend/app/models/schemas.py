"""SQLite schema migrations and idempotent reference data seeding."""

from __future__ import annotations

import json
import logging
import sqlite3
from typing import Callable

from app.services.subject_config_service import DEFAULT_SUBJECT_DEFINITIONS
from app.services.template_schema import (
    DEFAULT_SCHOOL_NAME,
    build_system_template_definitions,
)

logger = logging.getLogger(__name__)

MigrationFn = Callable[[sqlite3.Connection], None]


def _migration_001_phase3_initial_schema(conn: sqlite3.Connection) -> None:
    """Create the approved Phase 3 normalized tables and indexes."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS classes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            grade_level INTEGER NOT NULL UNIQUE CHECK (grade_level BETWEEN 1 AND 12),
            is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
            created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
            updated_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
        );

        CREATE TABLE IF NOT EXISTS subjects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            code TEXT NOT NULL UNIQUE,
            is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
            created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
            updated_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
        );

        CREATE TABLE IF NOT EXISTS class_subjects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            class_id INTEGER NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
            subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
            is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
            created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
            UNIQUE (class_id, subject_id)
        );

        CREATE TABLE IF NOT EXISTS curricula (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            short_code TEXT NOT NULL UNIQUE,
            description TEXT NOT NULL DEFAULT '',
            is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
            created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
            updated_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
        );

        CREATE TABLE IF NOT EXISTS examination_patterns (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            code TEXT NOT NULL UNIQUE,
            description TEXT NOT NULL DEFAULT '',
            is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
            created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
            updated_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
        );

        CREATE TABLE IF NOT EXISTS paper_configurations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            academic_session TEXT NOT NULL,
            class_id INTEGER NOT NULL REFERENCES classes(id) ON DELETE RESTRICT,
            subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE RESTRICT,
            curriculum_id INTEGER NOT NULL REFERENCES curricula(id) ON DELETE RESTRICT,
            pattern_id INTEGER NOT NULL REFERENCES examination_patterns(id) ON DELETE RESTRICT,
            total_marks INTEGER NOT NULL CHECK (total_marks > 0),
            time_allowed_minutes INTEGER NOT NULL CHECK (time_allowed_minutes > 0),
            difficulty_level TEXT NOT NULL CHECK (difficulty_level IN ('Easy', 'Medium', 'Hard', 'Mixed')),
            mcq_count INTEGER NOT NULL DEFAULT 0 CHECK (mcq_count >= 0),
            short_question_count INTEGER NOT NULL DEFAULT 0 CHECK (short_question_count >= 0),
            long_question_count INTEGER NOT NULL DEFAULT 0 CHECK (long_question_count >= 0),
            instructions TEXT NOT NULL DEFAULT '',
            selected_chapter_ids TEXT NOT NULL DEFAULT '[]',
            template_id INTEGER,
            status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'ready', 'generated', 'archived')),
            created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
            updated_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
            FOREIGN KEY (class_id, subject_id)
                REFERENCES class_subjects(class_id, subject_id)
                ON DELETE RESTRICT
        );

        CREATE INDEX IF NOT EXISTS idx_class_subjects_class_id
            ON class_subjects(class_id);

        CREATE INDEX IF NOT EXISTS idx_paper_configurations_created_at
            ON paper_configurations(created_at DESC, id DESC);

        CREATE INDEX IF NOT EXISTS idx_paper_configurations_status
            ON paper_configurations(status);
        """
    )


def _migration_002_phase4_document_management(conn: sqlite3.Connection) -> None:
    """Create Phase 4 document metadata and extracted content tables."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            original_filename TEXT NOT NULL,
            stored_filename TEXT NOT NULL UNIQUE,
            extracted_filename TEXT,
            class_id INTEGER NOT NULL REFERENCES classes(id) ON DELETE RESTRICT,
            subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE RESTRICT,
            curriculum_id INTEGER NOT NULL REFERENCES curricula(id) ON DELETE RESTRICT,
            document_type TEXT NOT NULL CHECK (
                document_type IN (
                    'Syllabus',
                    'Textbook',
                    'Notes',
                    'Previous Examination Paper',
                    'Reference Material'
                )
            ),
            academic_year TEXT NOT NULL DEFAULT '',
            edition TEXT NOT NULL DEFAULT '',
            file_format TEXT NOT NULL CHECK (file_format IN ('pdf', 'docx', 'txt')),
            file_size INTEGER NOT NULL CHECK (file_size > 0),
            page_count INTEGER NOT NULL DEFAULT 0 CHECK (page_count >= 0),
            extracted_char_count INTEGER NOT NULL DEFAULT 0 CHECK (extracted_char_count >= 0),
            processing_status TEXT NOT NULL DEFAULT 'Uploaded' CHECK (
                processing_status IN (
                    'Uploaded',
                    'Processing',
                    'Processed',
                    'Failed',
                    'Requires Attention'
                )
            ),
            error_message TEXT NOT NULL DEFAULT '',
            uploaded_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
            processed_at TEXT,
            updated_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
            FOREIGN KEY (class_id, subject_id)
                REFERENCES class_subjects(class_id, subject_id)
                ON DELETE RESTRICT
        );

        CREATE TABLE IF NOT EXISTS document_contents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            document_id INTEGER NOT NULL UNIQUE REFERENCES documents(id) ON DELETE CASCADE,
            document_role TEXT NOT NULL CHECK (
                document_role IN ('syllabus_source', 'content_source', 'supplementary')
            ),
            extracted_text TEXT NOT NULL DEFAULT '',
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
            updated_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
        );

        CREATE INDEX IF NOT EXISTS idx_documents_class_subject
            ON documents(class_id, subject_id);

        CREATE INDEX IF NOT EXISTS idx_documents_type
            ON documents(document_type);

        CREATE INDEX IF NOT EXISTS idx_documents_status
            ON documents(processing_status);

        CREATE INDEX IF NOT EXISTS idx_documents_uploaded_at
            ON documents(uploaded_at DESC, id DESC);
        """
    )


def _migration_003_phase5_text_chunking(conn: sqlite3.Connection) -> None:
    """Create Phase 5.1 document_chunks table compatible with future ChromaDB indexing."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS document_chunks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chunk_uid TEXT NOT NULL UNIQUE,
            document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            class_id INTEGER NOT NULL REFERENCES classes(id) ON DELETE RESTRICT,
            subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE RESTRICT,
            curriculum_id INTEGER NOT NULL REFERENCES curricula(id) ON DELETE RESTRICT,
            document_type TEXT NOT NULL CHECK (
                document_type IN (
                    'Syllabus',
                    'Textbook',
                    'Notes',
                    'Previous Examination Paper',
                    'Reference Material'
                )
            ),
            document_role TEXT NOT NULL CHECK (
                document_role IN ('syllabus_source', 'content_source', 'supplementary')
            ),
            original_filename TEXT NOT NULL,
            chunk_index INTEGER NOT NULL CHECK (chunk_index >= 0),
            chunk_text TEXT NOT NULL,
            char_count INTEGER NOT NULL CHECK (char_count > 0),
            word_count INTEGER NOT NULL CHECK (word_count > 0),
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
            updated_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
            UNIQUE (document_id, chunk_index)
        );

        CREATE INDEX IF NOT EXISTS idx_document_chunks_document_id
            ON document_chunks(document_id, chunk_index);

        CREATE INDEX IF NOT EXISTS idx_document_chunks_class_subject
            ON document_chunks(class_id, subject_id);

        CREATE INDEX IF NOT EXISTS idx_document_chunks_role
            ON document_chunks(document_role);
        """
    )


def _migration_004_phase7_templates_and_branding(conn: sqlite3.Connection) -> None:
    """Create Phase 7 paper_templates, template_versions, school_settings tables and version linkage."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS paper_templates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            system_code TEXT UNIQUE,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            category TEXT NOT NULL,
            examination_pattern_id INTEGER REFERENCES examination_patterns(id) ON DELETE RESTRICT,
            class_id INTEGER REFERENCES classes(id) ON DELETE RESTRICT,
            subject_id INTEGER REFERENCES subjects(id) ON DELETE RESTRICT,
            is_system INTEGER NOT NULL DEFAULT 0 CHECK (is_system IN (0, 1)),
            is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
            current_version INTEGER NOT NULL DEFAULT 1 CHECK (current_version >= 1),
            created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
            updated_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
        );

        CREATE TABLE IF NOT EXISTS template_versions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            template_id INTEGER NOT NULL REFERENCES paper_templates(id) ON DELETE CASCADE,
            version_number INTEGER NOT NULL CHECK (version_number >= 1),
            configuration_json TEXT NOT NULL,
            change_note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
            UNIQUE (template_id, version_number)
        );

        CREATE TABLE IF NOT EXISTS school_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            school_name TEXT NOT NULL DEFAULT 'ALAMS SCHOOLING PAKISTAN',
            logo_filename TEXT,
            logo_mime_type TEXT,
            address TEXT NOT NULL DEFAULT '',
            contact_information TEXT NOT NULL DEFAULT '',
            default_academic_session TEXT NOT NULL DEFAULT '2026-2027',
            default_exam_heading TEXT NOT NULL DEFAULT 'Examination Paper',
            default_footer_text TEXT NOT NULL DEFAULT 'ALAMS SCHOOLING PAKISTAN',
            updated_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
        );

        CREATE INDEX IF NOT EXISTS idx_paper_templates_category_active
            ON paper_templates(category, is_active);

        CREATE INDEX IF NOT EXISTS idx_paper_templates_subject_pattern
            ON paper_templates(subject_id, examination_pattern_id);

        CREATE INDEX IF NOT EXISTS idx_template_versions_template_ver
            ON template_versions(template_id, version_number DESC);

        CREATE INDEX IF NOT EXISTS idx_paper_configurations_template_id
            ON paper_configurations(template_id);
        """
    )

    existing_cols = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(paper_configurations);").fetchall()
    }
    if "template_version_number" not in existing_cols:
        conn.execute(
            "ALTER TABLE paper_configurations ADD COLUMN template_version_number INTEGER;"
        )


def _migration_005_document_reusability_and_chapters(conn: sqlite3.Connection) -> None:
    """Add active/version tracking for documents, custom_instructions on configs, and document_chapters table."""
    doc_cols = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(documents);").fetchall()
    }
    if "is_active" not in doc_cols:
        conn.execute(
            "ALTER TABLE documents ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1));"
        )
    if "version_number" not in doc_cols:
        conn.execute(
            "ALTER TABLE documents ADD COLUMN version_number INTEGER NOT NULL DEFAULT 1 CHECK (version_number >= 1);"
        )

    cfg_cols = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(paper_configurations);").fetchall()
    }
    if "custom_instructions" not in cfg_cols:
        conn.execute(
            "ALTER TABLE paper_configurations ADD COLUMN custom_instructions TEXT NOT NULL DEFAULT '';"
        )

    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS document_chapters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            class_id INTEGER NOT NULL REFERENCES classes(id) ON DELETE RESTRICT,
            subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE RESTRICT,
            curriculum_id INTEGER NOT NULL REFERENCES curricula(id) ON DELETE RESTRICT,
            chapter_number TEXT NOT NULL DEFAULT '',
            chapter_title TEXT NOT NULL,
            normalized_label TEXT NOT NULL,
            document_role TEXT NOT NULL CHECK (
                document_role IN ('syllabus_source', 'content_source', 'supplementary')
            ),
            sort_order INTEGER NOT NULL DEFAULT 0,
            chunk_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
            UNIQUE (document_id, normalized_label)
        );

        CREATE INDEX IF NOT EXISTS idx_document_chapters_scope
            ON document_chapters(class_id, subject_id, curriculum_id, document_role);

        CREATE INDEX IF NOT EXISTS idx_document_chapters_doc_id
            ON document_chapters(document_id, sort_order);

        CREATE INDEX IF NOT EXISTS idx_documents_scope_active
            ON documents(class_id, subject_id, curriculum_id, is_active, document_type);
        """
    )


def _migration_006_token_usage_management(conn: sqlite3.Connection) -> None:
    """Create exam_generations and llm_usage_records tables for actual & estimated token usage tracking."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS exam_generations (
            generation_id TEXT PRIMARY KEY,
            config_id INTEGER REFERENCES paper_configurations(id) ON DELETE SET NULL,
            provider TEXT,
            model TEXT,
            final_status TEXT NOT NULL,
            syllabus_status TEXT,
            estimated_input_tokens INTEGER,
            estimated_output_tokens INTEGER,
            allocated_output_tokens INTEGER,
            total_api_calls INTEGER NOT NULL DEFAULT 0,
            repair_attempts INTEGER NOT NULL DEFAULT 0,
            actual_input_tokens INTEGER,
            actual_output_tokens INTEGER,
            thinking_tokens INTEGER,
            provider_total_tokens INTEGER,
            usage_available INTEGER NOT NULL DEFAULT 0 CHECK (usage_available IN (0, 1)),
            strategy_recommendation TEXT,
            error_summary TEXT,
            created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
            completed_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
        );

        CREATE TABLE IF NOT EXISTS llm_usage_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            generation_id TEXT NOT NULL REFERENCES exam_generations(generation_id) ON DELETE CASCADE,
            call_sequence INTEGER NOT NULL CHECK (call_sequence >= 1),
            stage TEXT NOT NULL CHECK (
                stage IN ('initial_generation', 'json_repair', 'validation_retry', 'blueprint_repair', 'other')
            ),
            attempt_number INTEGER NOT NULL CHECK (attempt_number >= 1),
            provider TEXT NOT NULL,
            model TEXT NOT NULL,
            provider_request_id TEXT,
            http_status INTEGER,
            finish_reason TEXT,
            request_status TEXT NOT NULL,
            estimated_input_tokens INTEGER,
            prompt_tokens INTEGER,
            candidates_tokens INTEGER,
            thoughts_tokens INTEGER,
            total_tokens INTEGER,
            raw_output_chars INTEGER NOT NULL DEFAULT 0,
            error_code TEXT,
            recorded_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
            UNIQUE (generation_id, call_sequence)
        );

        CREATE INDEX IF NOT EXISTS idx_exam_generations_config_created
            ON exam_generations(config_id, created_at DESC);

        CREATE INDEX IF NOT EXISTS idx_exam_generations_status
            ON exam_generations(final_status, created_at DESC);

        CREATE INDEX IF NOT EXISTS idx_llm_usage_records_generation
            ON llm_usage_records(generation_id, call_sequence ASC);

        CREATE INDEX IF NOT EXISTS idx_llm_usage_records_stage
            ON llm_usage_records(stage, recorded_at DESC);
        """
    )


def _migration_007_phase8_subject_configuration(conn: sqlite3.Connection) -> None:
    """Create centralized subject_configurations table while preserving existing data."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS subject_configurations (
            subject_id INTEGER PRIMARY KEY REFERENCES subjects(id) ON DELETE CASCADE,
            display_name TEXT NOT NULL,
            default_language TEXT NOT NULL DEFAULT 'English',
            text_direction TEXT NOT NULL DEFAULT 'ltr' CHECK (text_direction IN ('ltr', 'rtl')),
            supported_question_types_json TEXT NOT NULL DEFAULT '["mcq","short","long"]',
            available_pattern_codes_json TEXT NOT NULL DEFAULT '["SCHOOL","BOARD"]',
            validation_rules_json TEXT NOT NULL DEFAULT '{}',
            formatting_defaults_json TEXT NOT NULL DEFAULT '{}',
            updated_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
        );
        """
    )


def _migration_008_phase8_paper_persistence_and_revisions(conn: sqlite3.Connection) -> None:
    """Create generated_papers and paper_revisions tables for permanent storage and versioning."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS generated_papers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paper_uid TEXT NOT NULL UNIQUE,
            generation_id TEXT UNIQUE,
            configuration_id INTEGER REFERENCES paper_configurations(id) ON DELETE SET NULL,
            class_id INTEGER REFERENCES classes(id) ON DELETE RESTRICT,
            subject_id INTEGER REFERENCES subjects(id) ON DELETE RESTRICT,
            curriculum_id INTEGER REFERENCES curricula(id) ON DELETE RESTRICT,
            examination_pattern_id INTEGER REFERENCES examination_patterns(id) ON DELETE RESTRICT,
            template_id INTEGER REFERENCES paper_templates(id) ON DELETE SET NULL,
            template_version_number INTEGER,
            title TEXT NOT NULL,
            academic_session TEXT NOT NULL DEFAULT '',
            total_marks INTEGER NOT NULL CHECK (total_marks > 0),
            time_allowed INTEGER NOT NULL CHECK (time_allowed > 0),
            current_revision_number INTEGER NOT NULL DEFAULT 1 CHECK (current_revision_number >= 1),
            status TEXT NOT NULL DEFAULT 'draft_review' CHECK (
                status IN ('draft_review', 'needs_fixes', 'ready_for_export')
            ),
            is_export_ready INTEGER NOT NULL DEFAULT 0 CHECK (is_export_ready IN (0, 1)),
            created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
            updated_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
        );

        CREATE TABLE IF NOT EXISTS paper_revisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paper_id INTEGER NOT NULL REFERENCES generated_papers(id) ON DELETE CASCADE,
            revision_number INTEGER NOT NULL CHECK (revision_number >= 1),
            change_source TEXT NOT NULL CHECK (
                change_source IN ('ai_generation', 'manual_edit', 'ai_regeneration', 'revision_restore')
            ),
            change_note TEXT NOT NULL DEFAULT '',
            paper_json TEXT NOT NULL,
            answer_key_json TEXT NOT NULL,
            blueprint_json TEXT,
            validation_report_json TEXT,
            acknowledged_warning_ids_json TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
            UNIQUE (paper_id, revision_number)
        );

        CREATE INDEX IF NOT EXISTS idx_generated_papers_class_subject
            ON generated_papers(class_id, subject_id, updated_at DESC);

        CREATE INDEX IF NOT EXISTS idx_generated_papers_status
            ON generated_papers(status, updated_at DESC);

        CREATE INDEX IF NOT EXISTS idx_generated_papers_config_id
            ON generated_papers(configuration_id);

        CREATE INDEX IF NOT EXISTS idx_paper_revisions_paper_rev
            ON paper_revisions(paper_id, revision_number DESC);
        """
    )


def _migration_009_phase8_editor_proposals_and_change_sources(conn: sqlite3.Connection) -> None:
    """Expand paper_revisions.change_source safely and create paper_question_proposals table."""
    # Recreate paper_revisions safely preserving all rows, IDs, FKs, and unique constraints
    # (No child tables reference paper_revisions, so FKs stay enforced throughout.)
    conn.executescript(
        """
        DROP TABLE IF EXISTS paper_revisions_v9;

        CREATE TABLE paper_revisions_v9 (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paper_id INTEGER NOT NULL REFERENCES generated_papers(id) ON DELETE CASCADE,
            revision_number INTEGER NOT NULL CHECK (revision_number >= 1),
            change_source TEXT NOT NULL CHECK (
                change_source IN (
                    'ai_generation',
                    'manual_edit',
                    'question_added',
                    'question_deleted',
                    'ai_regeneration',
                    'revision_restore'
                )
            ),
            change_note TEXT NOT NULL DEFAULT '',
            paper_json TEXT NOT NULL,
            answer_key_json TEXT NOT NULL,
            blueprint_json TEXT,
            validation_report_json TEXT,
            acknowledged_warning_ids_json TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
            UNIQUE (paper_id, revision_number)
        );

        INSERT INTO paper_revisions_v9 (
            id,
            paper_id,
            revision_number,
            change_source,
            change_note,
            paper_json,
            answer_key_json,
            blueprint_json,
            validation_report_json,
            acknowledged_warning_ids_json,
            created_at
        )
        SELECT
            id,
            paper_id,
            revision_number,
            change_source,
            change_note,
            paper_json,
            answer_key_json,
            blueprint_json,
            validation_report_json,
            acknowledged_warning_ids_json,
            created_at
        FROM paper_revisions;

        DROP TABLE paper_revisions;
        ALTER TABLE paper_revisions_v9 RENAME TO paper_revisions;

        CREATE INDEX IF NOT EXISTS idx_paper_revisions_paper_rev
            ON paper_revisions(paper_id, revision_number DESC);

        CREATE TABLE IF NOT EXISTS paper_question_proposals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            proposal_uid TEXT NOT NULL UNIQUE,
            paper_id INTEGER NOT NULL REFERENCES generated_papers(id) ON DELETE CASCADE,
            base_revision_number INTEGER NOT NULL CHECK (base_revision_number >= 1),
            question_id TEXT NOT NULL,
            mode TEXT NOT NULL,
            instruction TEXT NOT NULL DEFAULT '',
            original_question_json TEXT NOT NULL,
            proposed_question_json TEXT NOT NULL,
            proposed_answer_key_json TEXT,
            rationale TEXT NOT NULL DEFAULT '',
            provider TEXT,
            model TEXT,
            generation_id TEXT,
            status TEXT NOT NULL DEFAULT 'pending' CHECK (
                status IN ('pending', 'accepted', 'rejected')
            ),
            accepted_revision_number INTEGER,
            created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
            resolved_at TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_paper_proposals_paper_status
            ON paper_question_proposals(paper_id, status, created_at DESC);
        """
    )


def _migration_010_phase9_export_and_page_count(conn: sqlite3.Connection) -> None:
    """Add target_a4_pages setting columns and paper_exports metadata table idempotently."""
    cfg_cols = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(paper_configurations);").fetchall()
    }
    if "target_a4_pages" not in cfg_cols:
        conn.execute(
            """
            ALTER TABLE paper_configurations
            ADD COLUMN target_a4_pages INTEGER DEFAULT NULL
            CHECK (target_a4_pages IS NULL OR (target_a4_pages BETWEEN 1 AND 6));
            """
        )

    gp_cols = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(generated_papers);").fetchall()
    }
    if "target_a4_pages" not in gp_cols:
        conn.execute(
            """
            ALTER TABLE generated_papers
            ADD COLUMN target_a4_pages INTEGER DEFAULT NULL
            CHECK (target_a4_pages IS NULL OR (target_a4_pages BETWEEN 1 AND 6));
            """
        )

    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS paper_exports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            export_uid TEXT NOT NULL UNIQUE,
            paper_id INTEGER NOT NULL REFERENCES generated_papers(id) ON DELETE CASCADE,
            revision_number INTEGER NOT NULL CHECK (revision_number >= 1),
            document_type TEXT NOT NULL CHECK (document_type IN ('student_paper', 'answer_key')),
            format TEXT NOT NULL CHECK (format IN ('docx', 'pdf')),
            filename TEXT NOT NULL,
            mime_type TEXT NOT NULL,
            file_size_bytes INTEGER NOT NULL DEFAULT 0 CHECK (file_size_bytes >= 0),
            requested_a4_pages INTEGER CHECK (
                requested_a4_pages IS NULL OR (requested_a4_pages BETWEEN 1 AND 6)
            ),
            actual_page_count INTEGER CHECK (
                actual_page_count IS NULL OR actual_page_count >= 1
            ),
            page_count_verified INTEGER NOT NULL DEFAULT 0 CHECK (page_count_verified IN (0, 1)),
            pagination_warning TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
        );

        CREATE INDEX IF NOT EXISTS idx_paper_exports_paper_rev
            ON paper_exports(paper_id, revision_number DESC, created_at DESC);
        """
    )


def _migration_011_phase9_optional_marks(conn: sqlite3.Connection) -> None:
    """Allow NULL total_marks on paper_configurations and generated_papers while preserving > 0 check."""
    fk_was_on = int(conn.execute("PRAGMA foreign_keys;").fetchone()[0])
    conn.execute("PRAGMA foreign_keys = OFF;")
    try:
        conn.executescript(
            """
            DROP TABLE IF EXISTS paper_configurations_v11;
            CREATE TABLE paper_configurations_v11 (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                academic_session TEXT NOT NULL,
                class_id INTEGER NOT NULL REFERENCES classes(id) ON DELETE RESTRICT,
                subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE RESTRICT,
                curriculum_id INTEGER NOT NULL REFERENCES curricula(id) ON DELETE RESTRICT,
                pattern_id INTEGER NOT NULL REFERENCES examination_patterns(id) ON DELETE RESTRICT,
                total_marks INTEGER CHECK (total_marks IS NULL OR total_marks > 0),
                time_allowed_minutes INTEGER NOT NULL CHECK (time_allowed_minutes > 0),
                difficulty_level TEXT NOT NULL CHECK (difficulty_level IN ('Easy', 'Medium', 'Hard', 'Mixed')),
                mcq_count INTEGER NOT NULL DEFAULT 0 CHECK (mcq_count >= 0),
                short_question_count INTEGER NOT NULL DEFAULT 0 CHECK (short_question_count >= 0),
                long_question_count INTEGER NOT NULL DEFAULT 0 CHECK (long_question_count >= 0),
                instructions TEXT NOT NULL DEFAULT '',
                selected_chapter_ids TEXT NOT NULL DEFAULT '[]',
                template_id INTEGER,
                status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'ready', 'generated', 'archived')),
                created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
                updated_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
                template_version_number INTEGER,
                custom_instructions TEXT NOT NULL DEFAULT '',
                target_a4_pages INTEGER DEFAULT NULL CHECK (target_a4_pages IS NULL OR (target_a4_pages BETWEEN 1 AND 6)),
                FOREIGN KEY (class_id, subject_id)
                    REFERENCES class_subjects(class_id, subject_id)
                    ON DELETE RESTRICT
            );

            INSERT INTO paper_configurations_v11 (
                id, title, academic_session, class_id, subject_id, curriculum_id, pattern_id,
                total_marks, time_allowed_minutes, difficulty_level, mcq_count,
                short_question_count, long_question_count, instructions, selected_chapter_ids,
                template_id, status, created_at, updated_at, template_version_number,
                custom_instructions, target_a4_pages
            )
            SELECT
                id, title, academic_session, class_id, subject_id, curriculum_id, pattern_id,
                total_marks, time_allowed_minutes, difficulty_level, mcq_count,
                short_question_count, long_question_count, instructions, selected_chapter_ids,
                template_id, status, created_at, updated_at, template_version_number,
                custom_instructions, target_a4_pages
            FROM paper_configurations;

            DROP TABLE paper_configurations;
            ALTER TABLE paper_configurations_v11 RENAME TO paper_configurations;

            CREATE INDEX IF NOT EXISTS idx_paper_configurations_created_at
                ON paper_configurations(created_at DESC, id DESC);
            CREATE INDEX IF NOT EXISTS idx_paper_configurations_status
                ON paper_configurations(status);

            DROP TABLE IF EXISTS generated_papers_v11;
            CREATE TABLE generated_papers_v11 (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                paper_uid TEXT NOT NULL UNIQUE,
                generation_id TEXT UNIQUE,
                configuration_id INTEGER REFERENCES paper_configurations(id) ON DELETE SET NULL,
                class_id INTEGER REFERENCES classes(id) ON DELETE RESTRICT,
                subject_id INTEGER REFERENCES subjects(id) ON DELETE RESTRICT,
                curriculum_id INTEGER REFERENCES curricula(id) ON DELETE RESTRICT,
                examination_pattern_id INTEGER REFERENCES examination_patterns(id) ON DELETE RESTRICT,
                template_id INTEGER REFERENCES paper_templates(id) ON DELETE SET NULL,
                template_version_number INTEGER,
                title TEXT NOT NULL,
                academic_session TEXT NOT NULL DEFAULT '',
                total_marks INTEGER CHECK (total_marks IS NULL OR total_marks > 0),
                time_allowed INTEGER NOT NULL CHECK (time_allowed > 0),
                current_revision_number INTEGER NOT NULL DEFAULT 1 CHECK (current_revision_number >= 1),
                status TEXT NOT NULL DEFAULT 'draft_review' CHECK (
                    status IN ('draft_review', 'needs_fixes', 'ready_for_export')
                ),
                is_export_ready INTEGER NOT NULL DEFAULT 0 CHECK (is_export_ready IN (0, 1)),
                created_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
                updated_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP),
                target_a4_pages INTEGER DEFAULT NULL CHECK (target_a4_pages IS NULL OR (target_a4_pages BETWEEN 1 AND 6))
            );

            INSERT INTO generated_papers_v11 (
                id, paper_uid, generation_id, configuration_id, class_id, subject_id,
                curriculum_id, examination_pattern_id, template_id, template_version_number,
                title, academic_session, total_marks, time_allowed, current_revision_number,
                status, is_export_ready, created_at, updated_at, target_a4_pages
            )
            SELECT
                id, paper_uid, generation_id, configuration_id, class_id, subject_id,
                curriculum_id, examination_pattern_id, template_id, template_version_number,
                title, academic_session, total_marks, time_allowed, current_revision_number,
                status, is_export_ready, created_at, updated_at, target_a4_pages
            FROM generated_papers;

            DROP TABLE generated_papers;
            ALTER TABLE generated_papers_v11 RENAME TO generated_papers;

            CREATE INDEX IF NOT EXISTS idx_generated_papers_class_subject
                ON generated_papers(class_id, subject_id, updated_at DESC);
            CREATE INDEX IF NOT EXISTS idx_generated_papers_status
                ON generated_papers(status, updated_at DESC);
            CREATE INDEX IF NOT EXISTS idx_generated_papers_config_id
                ON generated_papers(configuration_id);
            """
        )
    finally:
        if fk_was_on:
            conn.execute("PRAGMA foreign_keys = ON;")

    violations = conn.execute("PRAGMA foreign_key_check;").fetchall()
    if violations:
        raise RuntimeError(f"Foreign key check failed after Migration 011: {violations}")


MIGRATIONS: list[tuple[int, str, MigrationFn]] = [
    (1, "phase3_initial_schema", _migration_001_phase3_initial_schema),
    (2, "phase4_document_management", _migration_002_phase4_document_management),
    (3, "phase5_text_chunking", _migration_003_phase5_text_chunking),
    (4, "phase7_templates_and_branding", _migration_004_phase7_templates_and_branding),
    (5, "document_reusability_and_chapters", _migration_005_document_reusability_and_chapters),
    (6, "token_usage_management", _migration_006_token_usage_management),
    (7, "phase8_subject_configuration", _migration_007_phase8_subject_configuration),
    (8, "phase8_paper_persistence_and_revisions", _migration_008_phase8_paper_persistence_and_revisions),
    (9, "phase8_editor_proposals_and_change_sources", _migration_009_phase8_editor_proposals_and_change_sources),
    (10, "phase9_export_and_page_count", _migration_010_phase9_export_and_page_count),
    (11, "phase9_optional_marks", _migration_011_phase9_optional_marks),
]


def _ensure_migrations_table(conn: sqlite3.Connection) -> None:
    """Create the schema_migrations tracking table if it does not exist."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP)
        );
        """
    )


def get_schema_version(conn: sqlite3.Connection) -> int:
    """Return the highest applied migration version."""
    _ensure_migrations_table(conn)
    row = conn.execute(
        "SELECT COALESCE(MAX(version), 0) AS version FROM schema_migrations;"
    ).fetchone()
    return int(row["version"]) if row else 0


def apply_migrations(conn: sqlite3.Connection) -> int:
    """Apply all pending schema migrations safely and return the current version."""
    _ensure_migrations_table(conn)
    applied_rows = conn.execute("SELECT version FROM schema_migrations;").fetchall()
    applied_versions = {int(row["version"]) for row in applied_rows}

    for version, name, migration_fn in MIGRATIONS:
        if version in applied_versions:
            continue
        logger.info("Applying database migration %s (%s)", version, name)
        migration_fn(conn)
        conn.execute(
            "INSERT INTO schema_migrations (version, name) VALUES (?, ?);",
            (version, name),
        )
        conn.execute(f"PRAGMA user_version = {int(version)};")

    return get_schema_version(conn)


def seed_reference_data(conn: sqlite3.Connection) -> None:
    """Idempotently seed approved initial classes, subjects, curricula, and patterns.

    Only confirmed class-subject mappings are seeded (Class 9 -> Mathematics);
    other classes remain configurable without inventing unconfirmed mappings.
    """
    classes_seed = [(f"Class {grade}", grade) for grade in range(1, 10)]
    conn.executemany(
        "INSERT OR IGNORE INTO classes (name, grade_level) VALUES (?, ?);",
        classes_seed,
    )

    subjects_seed = [
        (item["name"], item["code"]) for item in DEFAULT_SUBJECT_DEFINITIONS
    ]
    conn.executemany(
        "INSERT OR IGNORE INTO subjects (name, code) VALUES (?, ?);",
        subjects_seed,
    )

    # Idempotently populate subject_configurations when Migration 7 is present
    has_subject_configs = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='subject_configurations';"
    ).fetchone()
    if has_subject_configs:
        subject_id_by_code = {
            row["code"]: int(row["id"])
            for row in conn.execute("SELECT id, code FROM subjects;").fetchall()
        }
        for item in DEFAULT_SUBJECT_DEFINITIONS:
            subject_id = subject_id_by_code.get(item["code"])
            if subject_id is None:
                continue
            conn.execute(
                """
                INSERT OR IGNORE INTO subject_configurations (
                    subject_id,
                    display_name,
                    default_language,
                    text_direction,
                    supported_question_types_json,
                    available_pattern_codes_json,
                    validation_rules_json,
                    formatting_defaults_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    subject_id,
                    item["display_name"],
                    item["default_language"],
                    item["text_direction"],
                    json.dumps(item["supported_question_types"]),
                    json.dumps(item["available_pattern_codes"]),
                    json.dumps(item["validation_rules"]),
                    json.dumps(item["formatting_defaults"]),
                ),
            )

    curricula_seed = [
        (
            "Punjab Curriculum and Textbook Board (PCTB)",
            "PCTB",
            "Punjab Curriculum and Textbook Board syllabus and textbook standard.",
        ),
    ]
    conn.executemany(
        "INSERT OR IGNORE INTO curricula (name, short_code, description) VALUES (?, ?, ?);",
        curricula_seed,
    )

    patterns_seed = [
        (
            "School Examination",
            "SCHOOL",
            "Internal school assessment pattern for term and monthly examinations.",
        ),
        (
            "Board Examination",
            "BOARD",
            "Standardized board examination format.",
        ),
    ]
    conn.executemany(
        "INSERT OR IGNORE INTO examination_patterns (name, code, description) VALUES (?, ?, ?);",
        patterns_seed,
    )

    # Seed only the confirmed initial class-subject mapping: Class 9 -> Mathematics
    class_9 = conn.execute(
        "SELECT id FROM classes WHERE grade_level = ?;", (9,)
    ).fetchone()
    math_subject = conn.execute(
        "SELECT id FROM subjects WHERE code = ?;", ("MATH",)
    ).fetchone()

    if class_9 and math_subject:
        conn.execute(
            "INSERT OR IGNORE INTO class_subjects (class_id, subject_id) VALUES (?, ?);",
            (class_9["id"], math_subject["id"]),
        )

    # Seed singleton institutional branding settings
    has_school_settings = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='school_settings';"
    ).fetchone()
    if has_school_settings:
        conn.execute(
            """
            INSERT OR IGNORE INTO school_settings (
                id,
                school_name,
                default_academic_session,
                default_exam_heading,
                default_footer_text
            )
            VALUES (1, ?, '2026-2027', 'Examination Paper', ?);
            """,
            (DEFAULT_SCHOOL_NAME, DEFAULT_SCHOOL_NAME),
        )

    # Idempotently seed protected system templates (Phase 7)
    has_templates_table = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='paper_templates';"
    ).fetchone()
    if not has_templates_table:
        return

    pattern_map = {
        row["code"]: int(row["id"])
        for row in conn.execute("SELECT id, code FROM examination_patterns;").fetchall()
    }
    subject_map = {
        row["code"]: int(row["id"])
        for row in conn.execute("SELECT id, code FROM subjects;").fetchall()
    }

    for sys_tpl in build_system_template_definitions():
        existing = conn.execute(
            "SELECT id FROM paper_templates WHERE system_code = ?;",
            (sys_tpl["system_code"],),
        ).fetchone()
        if existing is not None:
            continue

        pattern_id = (
            pattern_map.get(sys_tpl["pattern_code"]) if sys_tpl["pattern_code"] else None
        )
        subject_id = (
            subject_map.get(sys_tpl["subject_code"]) if sys_tpl["subject_code"] else None
        )
        cursor = conn.execute(
            """
            INSERT INTO paper_templates (
                system_code,
                name,
                description,
                category,
                examination_pattern_id,
                class_id,
                subject_id,
                is_system,
                is_active,
                current_version
            )
            VALUES (?, ?, ?, ?, ?, NULL, ?, 1, 1, 1);
            """,
            (
                sys_tpl["system_code"],
                sys_tpl["name"],
                sys_tpl["description"],
                sys_tpl["category"],
                pattern_id,
                subject_id,
            ),
        )
        tpl_id = int(cursor.lastrowid)
        conn.execute(
            """
            INSERT INTO template_versions (
                template_id,
                version_number,
                configuration_json,
                change_note
            )
            VALUES (?, 1, ?, 'Initial system template');
            """,
            (tpl_id, json.dumps(sys_tpl["configuration"])),
        )
