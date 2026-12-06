"""Document storage, validation, CRUD, and processing orchestration service."""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from werkzeug.datastructures import FileStorage

from app.services.chunking_service import (
    DEFAULT_CHUNK_OVERLAP,
    DEFAULT_CHUNK_SIZE,
    chunk_and_store_document,
    clear_document_chunks,
)
from app.services.class_service import class_subject_exists, record_exists
from app.services.exceptions import ApiError, NotFoundError, ValidationError
from app.services.extraction_service import extract_text_from_file
from app.services.vector_store_service import (
    DEFAULT_COLLECTION_NAME,
    get_indexed_vector_counts_by_document,
    has_document_vectors,
    index_document_vectors,
    remove_document_vectors_if_present,
    sync_document_vector_metadata,
)

logger = logging.getLogger(__name__)

ALLOWED_FORMATS: tuple[str, ...] = ("pdf", "docx", "txt")
DOCUMENT_TYPES: tuple[str, ...] = (
    "Syllabus",
    "Textbook",
    "Notes",
    "Previous Examination Paper",
    "Reference Material",
)
DOCUMENT_ROLE_MAP: dict[str, str] = {
    "Syllabus": "syllabus_source",
    "Textbook": "content_source",
    "Notes": "supplementary",
    "Previous Examination Paper": "supplementary",
    "Reference Material": "supplementary",
}
PROCESSING_STATUSES: tuple[str, ...] = (
    "Uploaded",
    "Processing",
    "Processed",
    "Failed",
    "Requires Attention",
)

_DOCUMENT_LIST_SQL = """
    SELECT
        d.id,
        d.original_filename,
        d.class_id,
        c.name AS class_name,
        c.grade_level,
        d.subject_id,
        s.name AS subject_name,
        s.code AS subject_code,
        d.curriculum_id,
        cur.name AS curriculum_name,
        cur.short_code AS curriculum_code,
        d.document_type,
        COALESCE(dc.document_role, 'supplementary') AS document_role,
        d.academic_year,
        d.edition,
        d.file_format,
        d.file_size,
        d.page_count,
        d.extracted_char_count,
        d.processing_status,
        d.error_message,
        COALESCE(d.is_active, 1) AS is_active,
        COALESCE(d.version_number, 1) AS version_number,
        d.uploaded_at,
        d.processed_at,
        d.updated_at,
        (
            SELECT COUNT(*)
            FROM document_chunks AS dch
            WHERE dch.document_id = d.id
        ) AS chunk_count,
        (
            SELECT COUNT(*)
            FROM document_chapters AS dchp
            WHERE dchp.document_id = d.id
        ) AS chapter_count
    FROM documents AS d
    INNER JOIN classes AS c ON c.id = d.class_id
    INNER JOIN subjects AS s ON s.id = d.subject_id
    INNER JOIN curricula AS cur ON cur.id = d.curriculum_id
    LEFT JOIN document_contents AS dc ON dc.document_id = d.id
"""


def get_document_metadata_options(max_upload_size_mb: int) -> dict[str, Any]:
    """Return allowed document types, formats, statuses, and upload limit."""
    return {
        "document_types": list(DOCUMENT_TYPES),
        "document_roles": DOCUMENT_ROLE_MAP,
        "allowed_formats": list(ALLOWED_FORMATS),
        "processing_statuses": list(PROCESSING_STATUSES),
        "max_upload_size_mb": max_upload_size_mb,
    }


def _get_storage_dirs(storage_dir: Path) -> tuple[Path, Path]:
    """Ensure and return resolved original and extracted document directories."""
    base = storage_dir.resolve()
    originals_dir = base / "documents" / "originals"
    extracted_dir = base / "documents" / "extracted"
    originals_dir.mkdir(parents=True, exist_ok=True)
    extracted_dir.mkdir(parents=True, exist_ok=True)
    return originals_dir, extracted_dir


def _safe_storage_path(base_dir: Path, filename: str) -> Path:
    """Resolve a filename inside base_dir, preventing path traversal."""
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        raise ApiError("Invalid storage filename reference.", status_code=500)
    resolved_base = base_dir.resolve()
    target = (resolved_base / filename).resolve()
    if not target.is_relative_to(resolved_base):
        raise ApiError("Unsafe storage path blocked.", status_code=500)
    return target


def _safe_delete_file(base_dir: Path, filename: str | None) -> None:
    """Delete a managed file inside base_dir without affecting unrelated files."""
    if not filename:
        return
    try:
        target = _safe_storage_path(base_dir, filename)
    except ApiError:
        logger.warning("Skipped unsafe delete path: %s", filename)
        return
    if target.is_file():
        target.unlink()


def _sanitize_display_filename(raw_name: str | None) -> str:
    """Extract a clean, safe display filename without directory components."""
    if not raw_name:
        return ""
    leaf = Path(raw_name.replace("\\", "/")).name
    cleaned = re.sub(r"[\x00-\x1f\x7f]+", "", leaf).strip()
    if cleaned in {"", ".", ".."}:
        return ""
    return cleaned[:255]


def _parse_positive_int(
    raw: Any, field: str, errors: dict[str, str]
) -> int | None:
    """Parse a required positive integer from form data."""
    if raw is None or str(raw).strip() == "":
        errors[field] = f"{field} is required."
        return None
    try:
        value = int(str(raw).strip())
    except ValueError:
        errors[field] = f"{field} must be a valid integer."
        return None
    if value <= 0:
        errors[field] = f"{field} must be greater than 0."
        return None
    return value


def _parse_optional_text(
    raw: Any, field: str, errors: dict[str, str], *, max_length: int
) -> str:
    """Validate an optional string field from form data."""
    if raw is None:
        return ""
    cleaned = str(raw).strip()
    if len(cleaned) > max_length:
        errors[field] = f"{field} must be at most {max_length} characters."
        return ""
    return cleaned


def _validate_uploaded_file(
    file_storage: FileStorage | None, max_upload_bytes: int, errors: dict[str, str]
) -> tuple[str, str, int]:
    """Validate uploaded FileStorage presence, extension, and byte size."""
    if file_storage is None or not file_storage.filename:
        errors["file"] = "A document file (PDF, DOCX, or TXT) is required."
        return "", "", 0

    display_name = _sanitize_display_filename(file_storage.filename)
    if not display_name:
        errors["file"] = "Uploaded filename is invalid."
        return "", "", 0

    suffix = Path(display_name).suffix.lower().lstrip(".")
    if suffix not in ALLOWED_FORMATS:
        errors["file"] = (
            f"Unsupported file format '.{suffix or 'unknown'}'. "
            f"Allowed formats: {', '.join(fmt.upper() for fmt in ALLOWED_FORMATS)}."
        )
        return "", "", 0

    stream = file_storage.stream
    stream.seek(0, os.SEEK_END)
    file_size = int(stream.tell())
    stream.seek(0)

    if file_size <= 0:
        errors["file"] = "Uploaded file is empty (0 bytes)."
        return "", "", 0

    if file_size > max_upload_bytes:
        max_mb = max_upload_bytes // (1024 * 1024)
        errors["file"] = f"Uploaded file exceeds maximum allowed size of {max_mb} MB."
        return "", "", 0

    return display_name, suffix, file_size


def _validate_document_metadata(
    conn: sqlite3.Connection,
    form_data: dict[str, Any],
    *,
    defaults: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate document metadata and foreign key relationships."""
    errors: dict[str, str] = {}
    base = defaults or {}

    raw_class = form_data.get("class_id", base.get("class_id"))
    raw_subject = form_data.get("subject_id", base.get("subject_id"))
    raw_curriculum = form_data.get("curriculum_id", base.get("curriculum_id"))
    raw_type = form_data.get("document_type", base.get("document_type"))
    raw_year = form_data.get("academic_year", base.get("academic_year", ""))
    raw_edition = form_data.get("edition", base.get("edition", ""))

    class_id = _parse_positive_int(raw_class, "class_id", errors)
    subject_id = _parse_positive_int(raw_subject, "subject_id", errors)
    curriculum_id = _parse_positive_int(raw_curriculum, "curriculum_id", errors)

    document_type = str(raw_type or "").strip()
    if document_type not in DOCUMENT_TYPES:
        errors["document_type"] = (
            f"document_type must be one of: {', '.join(DOCUMENT_TYPES)}."
        )

    academic_year = _parse_optional_text(
        raw_year, "academic_year", errors, max_length=30
    )
    edition = _parse_optional_text(raw_edition, "edition", errors, max_length=100)

    if class_id is not None and not record_exists(conn, "classes", class_id):
        errors["class_id"] = "Selected class does not exist."
    if subject_id is not None and not record_exists(conn, "subjects", subject_id):
        errors["subject_id"] = "Selected subject does not exist."
    if curriculum_id is not None and not record_exists(conn, "curricula", curriculum_id):
        errors["curriculum_id"] = "Selected curriculum does not exist."

    if (
        class_id is not None
        and subject_id is not None
        and "class_id" not in errors
        and "subject_id" not in errors
        and not class_subject_exists(conn, class_id, subject_id)
    ):
        errors["subject_id"] = (
            "Selected subject is not configured for the selected class."
        )

    return {
        "errors": errors,
        "class_id": class_id,
        "subject_id": subject_id,
        "curriculum_id": curriculum_id,
        "document_type": document_type,
        "academic_year": academic_year,
        "edition": edition,
    }


def _serialize_document_row(
    row: sqlite3.Row,
    *,
    include_text: bool = False,
    vectors_count: int | None = None,
) -> dict[str, Any]:
    """Convert a SQLite document row into an API-safe dictionary."""
    item = dict(row)
    item["is_active"] = bool(item.get("is_active", 1))
    item["version_number"] = int(item.get("version_number", 1))
    if vectors_count is not None:
        item["vectors_count"] = int(vectors_count)
        item["is_indexed"] = int(vectors_count) > 0
    if include_text:
        raw_meta = item.pop("metadata_json", "{}") or "{}"
        try:
            item["extraction_metadata"] = json.loads(raw_meta)
        except (TypeError, json.JSONDecodeError):
            item["extraction_metadata"] = {}
    return item


def _get_internal_document_row(
    conn: sqlite3.Connection, doc_id: int
) -> sqlite3.Row:
    """Fetch internal document record including managed filenames."""
    row = conn.execute(
        "SELECT * FROM documents WHERE id = ?;",
        (doc_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"Document with id {doc_id} was not found.")
    return row


def get_document_detail(
    conn: sqlite3.Connection,
    doc_id: int,
    *,
    vector_store_dir: Path | None = None,
    collection_name: str = DEFAULT_COLLECTION_NAME,
    anonymized_telemetry: bool = False,
) -> dict[str, Any]:
    """Return full document metadata and extracted text content by ID."""
    row = conn.execute(
        """
        SELECT
            d.id,
            d.original_filename,
            d.class_id,
            c.name AS class_name,
            c.grade_level,
            d.subject_id,
            s.name AS subject_name,
            s.code AS subject_code,
            d.curriculum_id,
            cur.name AS curriculum_name,
            cur.short_code AS curriculum_code,
            d.document_type,
            COALESCE(dc.document_role, 'supplementary') AS document_role,
            d.academic_year,
            d.edition,
            d.file_format,
            d.file_size,
            d.page_count,
            d.extracted_char_count,
            d.processing_status,
            d.error_message,
            COALESCE(d.is_active, 1) AS is_active,
            COALESCE(d.version_number, 1) AS version_number,
            d.uploaded_at,
            d.processed_at,
            d.updated_at,
            COALESCE(dc.extracted_text, '') AS extracted_text,
            COALESCE(dc.metadata_json, '{}') AS metadata_json,
            (
                SELECT COUNT(*)
                FROM document_chunks AS dch
                WHERE dch.document_id = d.id
            ) AS chunk_count,
            (
                SELECT COUNT(*)
                FROM document_chapters AS dchp
                WHERE dchp.document_id = d.id
            ) AS chapter_count
        FROM documents AS d
        INNER JOIN classes AS c ON c.id = d.class_id
        INNER JOIN subjects AS s ON s.id = d.subject_id
        INNER JOIN curricula AS cur ON cur.id = d.curriculum_id
        LEFT JOIN document_contents AS dc ON dc.document_id = d.id
        WHERE d.id = ?;
        """,
        (doc_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"Document with id {doc_id} was not found.")
    vec_count: int | None = None
    if vector_store_dir:
        counts = get_indexed_vector_counts_by_document(
            vector_store_dir,
            collection_name,
            [doc_id],
            anonymized_telemetry=anonymized_telemetry,
        )
        vec_count = counts.get(int(doc_id), 0)
    return _serialize_document_row(row, include_text=True, vectors_count=vec_count)


def list_documents(
    conn: sqlite3.Connection,
    filters: dict[str, Any] | None = None,
    *,
    vector_store_dir: Path | None = None,
    collection_name: str = DEFAULT_COLLECTION_NAME,
    anonymized_telemetry: bool = False,
) -> list[dict[str, Any]]:
    """List documents matching optional search and filter parameters."""
    params: list[Any] = []
    clauses: list[str] = []
    opts = filters or {}

    search = str(opts.get("search") or "").strip()
    if search:
        escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        clauses.append(
            "(d.original_filename LIKE ? ESCAPE '\\' "
            "OR d.edition LIKE ? ESCAPE '\\' "
            "OR d.academic_year LIKE ? ESCAPE '\\')"
        )
        params.extend([pattern, pattern, pattern])

    for col_name, param_key in (
        ("d.class_id", "class_id"),
        ("d.subject_id", "subject_id"),
        ("d.curriculum_id", "curriculum_id"),
    ):
        raw_val = str(opts.get(param_key) or "").strip()
        if raw_val:
            try:
                clauses.append(f"{col_name} = ?")
                params.append(int(raw_val))
            except ValueError as exc:
                raise ValidationError(f"{param_key} filter must be an integer.") from exc

    doc_type = str(opts.get("document_type") or "").strip()
    if doc_type:
        if doc_type not in DOCUMENT_TYPES:
            raise ValidationError("Invalid document_type filter.")
        clauses.append("d.document_type = ?")
        params.append(doc_type)

    proc_status = str(opts.get("processing_status") or "").strip()
    if proc_status:
        if proc_status not in PROCESSING_STATUSES:
            raise ValidationError("Invalid processing_status filter.")
        clauses.append("d.processing_status = ?")
        params.append(proc_status)

    raw_active = opts.get("is_active")
    if raw_active is not None and str(raw_active).strip() != "":
        low = str(raw_active).strip().lower()
        if low in {"1", "true", "yes"}:
            clauses.append("COALESCE(d.is_active, 1) = 1")
        elif low in {"0", "false", "no"}:
            clauses.append("COALESCE(d.is_active, 1) = 0")
        else:
            raise ValidationError("Invalid is_active filter.")

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = f"{_DOCUMENT_LIST_SQL} {where_sql} ORDER BY d.uploaded_at DESC, d.id DESC;"
    rows = conn.execute(sql, tuple(params)).fetchall()

    vec_counts: dict[int, int] | None = None
    if vector_store_dir and rows:
        vec_counts = get_indexed_vector_counts_by_document(
            vector_store_dir,
            collection_name,
            [int(r["id"]) for r in rows],
            anonymized_telemetry=anonymized_telemetry,
        )

    return [
        _serialize_document_row(
            row,
            vectors_count=(vec_counts.get(int(row["id"]), 0) if vec_counts is not None else None),
        )
        for row in rows
    ]


def process_document(
    conn: sqlite3.Connection,
    doc_id: int,
    storage_dir: Path,
    *,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
    vector_store_dir: Path | None = None,
    collection_name: str = DEFAULT_COLLECTION_NAME,
    anonymized_telemetry: bool = False,
    embedding_settings: dict[str, Any] | None = None,
    auto_index: bool = False,
) -> dict[str, Any]:
    """Run text extraction and chunking for a stored document and update status/content."""
    doc_row = _get_internal_document_row(conn, doc_id)
    originals_dir, extracted_dir = _get_storage_dirs(storage_dir)
    original_path = _safe_storage_path(originals_dir, doc_row["stored_filename"])

    conn.execute(
        """
        UPDATE documents
        SET processing_status = 'Processing',
            error_message = '',
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?;
        """,
        (doc_id,),
    )
    conn.commit()

    result = extract_text_from_file(original_path, doc_row["file_format"])
    document_role = DOCUMENT_ROLE_MAP.get(doc_row["document_type"], "supplementary")

    old_extracted = doc_row["extracted_filename"]
    new_extracted_filename = old_extracted

    if result.status == "Processed":
        if not new_extracted_filename:
            new_extracted_filename = f"{uuid.uuid4().hex}.txt"
        extracted_path = _safe_storage_path(extracted_dir, new_extracted_filename)
        extracted_path.write_text(result.text, encoding="utf-8")
    else:
        _safe_delete_file(extracted_dir, old_extracted)
        new_extracted_filename = None

    metadata_json = json.dumps(result.metadata)
    conn.execute(
        """
        INSERT INTO document_contents (
            document_id, document_role, extracted_text, metadata_json
        )
        VALUES (?, ?, ?, ?)
        ON CONFLICT(document_id) DO UPDATE SET
            document_role = excluded.document_role,
            extracted_text = excluded.extracted_text,
            metadata_json = excluded.metadata_json,
            updated_at = CURRENT_TIMESTAMP;
        """,
        (doc_id, document_role, result.text, metadata_json),
    )

    conn.execute(
        """
        UPDATE documents
        SET extracted_filename = ?,
            page_count = ?,
            extracted_char_count = ?,
            processing_status = ?,
            error_message = ?,
            processed_at = CURRENT_TIMESTAMP,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?;
        """,
        (
            new_extracted_filename,
            result.page_count,
            len(result.text),
            result.status,
            result.error_message,
            doc_id,
        ),
    )
    conn.commit()

    if result.status == "Processed" and result.text.strip():
        chunk_and_store_document(
            conn,
            doc_id,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
        )
        if vector_store_dir and (
            auto_index
            or has_document_vectors(
                vector_store_dir,
                collection_name,
                doc_id,
                anonymized_telemetry=anonymized_telemetry,
            )
        ):
            emb_cfg = dict(embedding_settings or {})
            try:
                index_document_vectors(
                    conn,
                    doc_id,
                    persist_directory=vector_store_dir,
                    collection_name=collection_name,
                    anonymized_telemetry=anonymized_telemetry,
                    chunk_size=chunk_size,
                    chunk_overlap=chunk_overlap,
                    **emb_cfg,
                )
            except Exception:
                remove_document_vectors_if_present(
                    vector_store_dir,
                    collection_name,
                    doc_id,
                    anonymized_telemetry=anonymized_telemetry,
                )
                raise
    else:
        clear_document_chunks(conn, doc_id)
        conn.commit()
        remove_document_vectors_if_present(
            vector_store_dir,
            collection_name,
            doc_id,
            anonymized_telemetry=anonymized_telemetry,
        )

    logger.info(
        "Processed document id=%s format=%s status=%s chars=%s",
        doc_id,
        doc_row["file_format"],
        result.status,
        len(result.text),
    )
    return get_document_detail(
        conn,
        doc_id,
        vector_store_dir=vector_store_dir,
        collection_name=collection_name,
        anonymized_telemetry=anonymized_telemetry,
    )


def upload_document(
    conn: sqlite3.Connection,
    form_data: dict[str, Any],
    file_storage: FileStorage | None,
    *,
    storage_dir: Path,
    max_upload_bytes: int,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
    vector_store_dir: Path | None = None,
    collection_name: str = DEFAULT_COLLECTION_NAME,
    anonymized_telemetry: bool = False,
    embedding_settings: dict[str, Any] | None = None,
    auto_index: bool = False,
) -> dict[str, Any]:
    """Validate, store, register metadata, and extract text for an uploaded document."""
    validated = _validate_document_metadata(conn, form_data)
    errors = validated["errors"]

    display_name, file_format, file_size = _validate_uploaded_file(
        file_storage, max_upload_bytes, errors
    )

    if errors:
        raise ValidationError("Invalid document upload request.", details=errors)

    originals_dir, _ = _get_storage_dirs(storage_dir)
    stored_filename = f"{uuid.uuid4().hex}.{file_format}"
    target_path = _safe_storage_path(originals_dir, stored_filename)

    assert file_storage is not None
    file_storage.stream.seek(0)
    file_storage.save(str(target_path))

    try:
        cursor = conn.execute(
            """
            INSERT INTO documents (
                original_filename,
                stored_filename,
                class_id,
                subject_id,
                curriculum_id,
                document_type,
                academic_year,
                edition,
                file_format,
                file_size,
                processing_status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Uploaded');
            """,
            (
                display_name,
                stored_filename,
                validated["class_id"],
                validated["subject_id"],
                validated["curriculum_id"],
                validated["document_type"],
                validated["academic_year"],
                validated["edition"],
                file_format,
                file_size,
            ),
        )
        conn.commit()
        doc_id = int(cursor.lastrowid)
    except Exception:
        _safe_delete_file(originals_dir, stored_filename)
        raise

    return process_document(
        conn,
        doc_id,
        storage_dir,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        vector_store_dir=vector_store_dir,
        collection_name=collection_name,
        anonymized_telemetry=anonymized_telemetry,
        embedding_settings=embedding_settings,
        auto_index=auto_index,
    )


def replace_document(
    conn: sqlite3.Connection,
    doc_id: int,
    form_data: dict[str, Any],
    file_storage: FileStorage | None,
    *,
    storage_dir: Path,
    max_upload_bytes: int,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
    vector_store_dir: Path | None = None,
    collection_name: str = DEFAULT_COLLECTION_NAME,
    anonymized_telemetry: bool = False,
    embedding_settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Replace an existing document's file (and optional metadata) and reprocess."""
    existing = _get_internal_document_row(conn, doc_id)
    validated = _validate_document_metadata(
        conn, form_data, defaults=dict(existing)
    )
    errors = validated["errors"]

    display_name, file_format, file_size = _validate_uploaded_file(
        file_storage, max_upload_bytes, errors
    )

    if errors:
        raise ValidationError("Invalid document replacement request.", details=errors)

    originals_dir, extracted_dir = _get_storage_dirs(storage_dir)
    new_stored_filename = f"{uuid.uuid4().hex}.{file_format}"
    new_target_path = _safe_storage_path(originals_dir, new_stored_filename)

    assert file_storage is not None
    file_storage.stream.seek(0)
    file_storage.save(str(new_target_path))

    old_stored_filename = existing["stored_filename"]
    old_extracted_filename = existing["extracted_filename"]

    try:
        conn.execute(
            """
            UPDATE documents
            SET original_filename = ?,
                stored_filename = ?,
                extracted_filename = NULL,
                class_id = ?,
                subject_id = ?,
                curriculum_id = ?,
                document_type = ?,
                academic_year = ?,
                edition = ?,
                file_format = ?,
                file_size = ?,
                version_number = COALESCE(version_number, 1) + 1,
                page_count = 0,
                extracted_char_count = 0,
                processing_status = 'Uploaded',
                error_message = '',
                processed_at = NULL,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?;
            """,
            (
                display_name,
                new_stored_filename,
                validated["class_id"],
                validated["subject_id"],
                validated["curriculum_id"],
                validated["document_type"],
                validated["academic_year"],
                validated["edition"],
                file_format,
                file_size,
                doc_id,
            ),
        )
        conn.commit()
    except Exception:
        _safe_delete_file(originals_dir, new_stored_filename)
        raise

    _safe_delete_file(originals_dir, old_stored_filename)
    _safe_delete_file(extracted_dir, old_extracted_filename)

    return process_document(
        conn,
        doc_id,
        storage_dir,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        vector_store_dir=vector_store_dir,
        collection_name=collection_name,
        anonymized_telemetry=anonymized_telemetry,
        embedding_settings=embedding_settings,
    )


def update_document_metadata(
    conn: sqlite3.Connection,
    doc_id: int,
    metadata_payload: dict[str, Any],
    *,
    vector_store_dir: Path | None = None,
    collection_name: str = DEFAULT_COLLECTION_NAME,
    anonymized_telemetry: bool = False,
) -> dict[str, Any]:
    """Safely update document metadata and sync SQLite/ChromaDB roles without re-uploading."""
    existing = _get_internal_document_row(conn, doc_id)
    if not isinstance(metadata_payload, dict) or not metadata_payload:
        raise ValidationError(
            "Invalid document metadata update request.",
            details={"metadata": "Provide at least one metadata field to update."},
        )

    validated = _validate_document_metadata(
        conn,
        metadata_payload,
        defaults=dict(existing),
    )
    if validated["errors"]:
        raise ValidationError(
            "Invalid document metadata update request.",
            details=validated["errors"],
        )

    new_role = DOCUMENT_ROLE_MAP[validated["document_type"]]
    is_active_int = int(existing["is_active"]) if "is_active" in existing.keys() else 1
    if "is_active" in metadata_payload and metadata_payload.get("is_active") is not None:
        raw_active = metadata_payload.get("is_active")
        if isinstance(raw_active, bool):
            is_active_int = 1 if raw_active else 0
        elif str(raw_active).strip().lower() in {"1", "true", "yes"}:
            is_active_int = 1
        elif str(raw_active).strip().lower() in {"0", "false", "no"}:
            is_active_int = 0
        else:
            raise ValidationError(
                "Invalid document metadata update request.",
                details={"is_active": "is_active must be a boolean."},
            )

    conn.execute(
        """
        UPDATE documents
        SET class_id = ?,
            subject_id = ?,
            curriculum_id = ?,
            document_type = ?,
            academic_year = ?,
            edition = ?,
            is_active = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?;
        """,
        (
            validated["class_id"],
            validated["subject_id"],
            validated["curriculum_id"],
            validated["document_type"],
            validated["academic_year"],
            validated["edition"],
            is_active_int,
            doc_id,
        ),
    )
    conn.execute(
        """
        UPDATE document_contents
        SET document_role = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE document_id = ?;
        """,
        (new_role, doc_id),
    )
    has_chaps_table = bool(
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='document_chapters';"
        ).fetchone()
    )
    if has_chaps_table:
        conn.execute(
            """
            UPDATE document_chapters
            SET class_id = ?,
                subject_id = ?,
                curriculum_id = ?,
                document_role = ?
            WHERE document_id = ?;
            """,
            (
                validated["class_id"],
                validated["subject_id"],
                validated["curriculum_id"],
                new_role,
                doc_id,
            ),
        )

    chunk_rows = conn.execute(
        "SELECT id, metadata_json FROM document_chunks WHERE document_id = ?;",
        (doc_id,),
    ).fetchall()
    if chunk_rows:
        scope_row = conn.execute(
            """
            SELECT c.name AS class_name, s.name AS subject_name, cur.short_code AS curriculum_code
            FROM documents AS d
            INNER JOIN classes AS c ON c.id = d.class_id
            INNER JOIN subjects AS s ON s.id = d.subject_id
            INNER JOIN curricula AS cur ON cur.id = d.curriculum_id
            WHERE d.id = ?;
            """,
            (doc_id,),
        ).fetchone()
        for ch in chunk_rows:
            try:
                meta = json.loads(ch["metadata_json"] or "{}")
            except (TypeError, json.JSONDecodeError):
                meta = {}
            if not isinstance(meta, dict):
                meta = {}
            if scope_row is not None:
                meta["class_name"] = scope_row["class_name"]
                meta["subject_name"] = scope_row["subject_name"]
                meta["curriculum_code"] = scope_row["curriculum_code"]
            meta["academic_year"] = validated["academic_year"]
            meta["edition"] = validated["edition"]
            conn.execute(
                """
                UPDATE document_chunks
                SET class_id = ?,
                    subject_id = ?,
                    curriculum_id = ?,
                    document_type = ?,
                    document_role = ?,
                    metadata_json = ?
                WHERE id = ?;
                """,
                (
                    validated["class_id"],
                    validated["subject_id"],
                    validated["curriculum_id"],
                    validated["document_type"],
                    new_role,
                    json.dumps(meta),
                    ch["id"],
                ),
            )

    conn.commit()
    synced_vectors = sync_document_vector_metadata(
        conn,
        doc_id,
        persist_directory=vector_store_dir,
        collection_name=collection_name,
        anonymized_telemetry=anonymized_telemetry,
    )
    logger.info(
        "Updated document metadata id=%s type=%s role=%s synced_vectors=%s",
        doc_id,
        validated["document_type"],
        new_role,
        synced_vectors,
    )
    return get_document_detail(
        conn,
        doc_id,
        vector_store_dir=vector_store_dir,
        collection_name=collection_name,
        anonymized_telemetry=anonymized_telemetry,
    )


def list_scope_chapters(
    conn: sqlite3.Connection,
    *,
    class_id: int | None = None,
    subject_id: int | None = None,
    curriculum_id: int | None = None,
    include_inactive: bool = False,
) -> list[dict[str, Any]]:
    """Return deduplicated chapter records discovered from stored documents in a scope."""
    clauses = ["d.processing_status = 'Processed'"]
    params: list[Any] = []
    if not include_inactive:
        clauses.append("COALESCE(d.is_active, 1) = 1")
    if class_id is not None:
        clauses.append("dc_ch.class_id = ?")
        params.append(int(class_id))
    if subject_id is not None:
        clauses.append("dc_ch.subject_id = ?")
        params.append(int(subject_id))
    if curriculum_id is not None:
        clauses.append("dc_ch.curriculum_id = ?")
        params.append(int(curriculum_id))

    rows = conn.execute(
        f"""
        SELECT
            dc_ch.id,
            dc_ch.document_id,
            d.original_filename,
            dc_ch.chapter_number,
            dc_ch.chapter_title,
            dc_ch.normalized_label,
            dc_ch.document_role,
            dc_ch.sort_order,
            dc_ch.chunk_count
        FROM document_chapters AS dc_ch
        INNER JOIN documents AS d ON d.id = dc_ch.document_id
        WHERE {' AND '.join(clauses)}
        ORDER BY
            CAST(NULLIF(dc_ch.chapter_number, '') AS INTEGER) ASC,
            dc_ch.sort_order ASC,
            dc_ch.id ASC;
        """,
        tuple(params),
    ).fetchall()

    merged: dict[str, dict[str, Any]] = {}
    ordered_keys: list[str] = []
    for row in rows:
        num = str(row["chapter_number"] or "").strip().lower()
        key = f"num:{num}" if num else f"lbl:{row['normalized_label']}"
        entry = merged.get(key)
        if entry is None:
            entry = {
                "chapter_id": int(row["id"]),
                "chapter_ids": [int(row["id"])],
                "chapter_number": row["chapter_number"],
                "chapter_title": row["chapter_title"],
                "normalized_label": row["normalized_label"],
                "in_syllabus": row["document_role"] == "syllabus_source",
                "in_textbook": row["document_role"] == "content_source",
                "in_supplementary": row["document_role"] == "supplementary",
                "document_roles": [row["document_role"]],
                "document_ids": [int(row["document_id"])],
                "chunk_count": int(row["chunk_count"] or 0),
                "sort_order": int(row["sort_order"] or 0),
            }
            merged[key] = entry
            ordered_keys.append(key)
        else:
            entry["chapter_ids"].append(int(row["id"]))
            if row["document_role"] == "syllabus_source":
                entry["in_syllabus"] = True
            if row["document_role"] == "content_source":
                entry["in_textbook"] = True
            if row["document_role"] == "supplementary":
                entry["in_supplementary"] = True
            if row["document_role"] not in entry["document_roles"]:
                entry["document_roles"].append(row["document_role"])
            if int(row["document_id"]) not in entry["document_ids"]:
                entry["document_ids"].append(int(row["document_id"]))
            entry["chunk_count"] += int(row["chunk_count"] or 0)
            if len(str(row["chapter_title"])) > len(str(entry["chapter_title"])):
                entry["chapter_title"] = row["chapter_title"]
                entry["normalized_label"] = row["normalized_label"]

    return [merged[k] for k in ordered_keys]


def get_scope_readiness_summary(
    conn: sqlite3.Connection,
    *,
    class_id: int,
    subject_id: int,
    curriculum_id: int,
    vector_store_dir: Path | None = None,
    collection_name: str = DEFAULT_COLLECTION_NAME,
    anonymized_telemetry: bool = False,
) -> dict[str, Any]:
    """Summarize reusable active documents, indexing readiness, generation scenario, and chapters for a scope."""
    docs = list_documents(
        conn,
        {
            "class_id": str(class_id),
            "subject_id": str(subject_id),
            "curriculum_id": str(curriculum_id),
            "is_active": "1",
        },
        vector_store_dir=vector_store_dir,
        collection_name=collection_name,
        anonymized_telemetry=anonymized_telemetry,
    )
    processed_docs = [d for d in docs if d["processing_status"] == "Processed"]
    syllabus_docs = [d for d in processed_docs if d["document_role"] == "syllabus_source"]
    textbook_docs = [d for d in processed_docs if d["document_role"] == "content_source"]
    supplementary_docs = [d for d in processed_docs if d["document_role"] == "supplementary"]

    if syllabus_docs and textbook_docs:
        scenario = "syllabus_and_textbook"
    elif syllabus_docs:
        scenario = "syllabus_only"
    elif textbook_docs or supplementary_docs:
        scenario = "textbook_or_supplementary_only"
    else:
        scenario = "no_documents"

    chapters = list_scope_chapters(
        conn,
        class_id=class_id,
        subject_id=subject_id,
        curriculum_id=curriculum_id,
    )

    warnings: list[str] = []
    if scenario == "syllabus_only":
        total_syl_chars = sum(int(d.get("extracted_char_count") or 0) for d in syllabus_docs)
        if total_syl_chars < 500:
            warnings.append(
                "Only an official syllabus with limited detailed text is active for this scope. "
                "Upload a textbook in Document Library for richer chapter questions; AI will not invent textbook details."
            )
    elif scenario == "textbook_or_supplementary_only":
        warnings.append(
            "No official syllabus (syllabus_source) is active for this scope. "
            "Textbook-only generation is restricted to supplementary technical testing and is not officially syllabus-compliant."
        )
    elif scenario == "no_documents":
        warnings.append(
            "No processed active documents found for this Class, Subject, and Curriculum. Upload syllabus/textbook documents once in Document Library."
        )

    unindexed_processed = [
        d["original_filename"]
        for d in processed_docs
        if d.get("vectors_count") == 0 and int(d.get("chunk_count") or 0) > 0
    ]
    if unindexed_processed:
        warnings.append(
            f"{len(unindexed_processed)} processed document(s) are pending vector sync and will be indexed automatically during generation."
        )

    return {
        "class_id": int(class_id),
        "subject_id": int(subject_id),
        "curriculum_id": int(curriculum_id),
        "scenario": scenario,
        "official_syllabus_available": len(syllabus_docs) > 0,
        "textbook_available": len(textbook_docs) > 0,
        "supplementary_available": len(supplementary_docs) > 0,
        "reusable_documents_count": len(processed_docs),
        "active_documents": processed_docs,
        "chapters": chapters,
        "warnings": warnings,
    }


def delete_document(
    conn: sqlite3.Connection,
    doc_id: int,
    storage_dir: Path,
    *,
    vector_store_dir: Path | None = None,
    collection_name: str = DEFAULT_COLLECTION_NAME,
    anonymized_telemetry: bool = False,
) -> dict[str, Any]:
    """Delete a document record, its managed storage files, and any ChromaDB vectors."""
    existing = _get_internal_document_row(conn, doc_id)
    originals_dir, extracted_dir = _get_storage_dirs(storage_dir)

    conn.execute("DELETE FROM documents WHERE id = ?;", (doc_id,))
    conn.commit()

    _safe_delete_file(originals_dir, existing["stored_filename"])
    _safe_delete_file(extracted_dir, existing["extracted_filename"])
    remove_document_vectors_if_present(
        vector_store_dir,
        collection_name,
        doc_id,
        anonymized_telemetry=anonymized_telemetry,
    )

    return {
        "id": int(existing["id"]),
        "original_filename": existing["original_filename"],
    }
