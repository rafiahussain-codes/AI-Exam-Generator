"""Institutional branding settings and secure raster logo storage (Phase 7.3)."""

from __future__ import annotations

import sqlite3
import struct
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from werkzeug.datastructures import FileStorage

from app.services.document_service import (
    _safe_delete_file,
    _safe_storage_path,
    _sanitize_display_filename,
)
from app.services.exceptions import NotFoundError, ValidationError
from app.services.template_schema import DEFAULT_SCHOOL_NAME, validate_safe_text

MAX_LOGO_BYTES: int = 2 * 1024 * 1024  # 2 MB
ALLOWED_LOGO_FORMATS: dict[str, str] = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
}


def _logo_storage_dir(storage_dir: Path) -> Path:
    target = (storage_dir.resolve() / "branding" / "logos").resolve()
    target.mkdir(parents=True, exist_ok=True)
    return target


def _ensure_branding_row(conn: sqlite3.Connection) -> sqlite3.Row:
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
    row = conn.execute("SELECT * FROM school_settings WHERE id = 1;").fetchone()
    assert row is not None
    return row


def _serialize_branding_row(row: sqlite3.Row) -> dict[str, Any]:
    has_logo = bool(row["logo_filename"])
    return {
        "school_name": row["school_name"],
        "has_logo": has_logo,
        "logo_url": "/api/settings/branding/logo" if has_logo else None,
        "logo_mime_type": row["logo_mime_type"] if has_logo else None,
        "address": row["address"] or "",
        "contact_information": row["contact_information"] or "",
        "default_academic_session": row["default_academic_session"] or "",
        "default_exam_heading": row["default_exam_heading"] or "",
        "default_footer_text": row["default_footer_text"] or "",
        "updated_at": row["updated_at"],
    }


def get_branding_settings(conn: sqlite3.Connection) -> dict[str, Any]:
    """Retrieve institutional branding settings without exposing internal file paths."""
    row = _ensure_branding_row(conn)
    return _serialize_branding_row(row)


def update_branding_settings(conn: sqlite3.Connection, payload: Any) -> dict[str, Any]:
    """Validate and update singleton institutional branding settings."""
    if not isinstance(payload, Mapping):
        raise ValidationError("Request body must be a JSON object.")

    existing = _ensure_branding_row(conn)
    errors: dict[str, str] = {}

    school_name = validate_safe_text(
        payload.get("school_name", existing["school_name"]),
        "school_name",
        errors,
        max_length=160,
        allow_empty=False,
    )
    address = (
        validate_safe_text(
            payload.get("address", existing["address"]),
            "address",
            errors,
            max_length=300,
            allow_empty=True,
        )
        or ""
    )
    contact_information = (
        validate_safe_text(
            payload.get("contact_information", existing["contact_information"]),
            "contact_information",
            errors,
            max_length=200,
            allow_empty=True,
        )
        or ""
    )
    default_academic_session = (
        validate_safe_text(
            payload.get("default_academic_session", existing["default_academic_session"]),
            "default_academic_session",
            errors,
            max_length=50,
            allow_empty=True,
        )
        or ""
    )
    default_exam_heading = (
        validate_safe_text(
            payload.get("default_exam_heading", existing["default_exam_heading"]),
            "default_exam_heading",
            errors,
            max_length=160,
            allow_empty=True,
        )
        or ""
    )
    default_footer_text = (
        validate_safe_text(
            payload.get("default_footer_text", existing["default_footer_text"]),
            "default_footer_text",
            errors,
            max_length=200,
            allow_empty=True,
        )
        or ""
    )

    if errors:
        raise ValidationError(
            "Invalid school branding settings: " + "; ".join(f"{k}: {v}" for k, v in errors.items()),
            details=errors,
        )

    conn.execute(
        """
        UPDATE school_settings
        SET school_name = ?,
            address = ?,
            contact_information = ?,
            default_academic_session = ?,
            default_exam_heading = ?,
            default_footer_text = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = 1;
        """,
        (
            school_name,
            address,
            contact_information,
            default_academic_session,
            default_exam_heading,
            default_footer_text,
        ),
    )
    conn.commit()
    return get_branding_settings(conn)


def _validate_png_bytes(data: bytes) -> bool:
    if len(data) < 32 or not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return False
    if data[12:16] != b"IHDR":
        return False
    width, height = struct.unpack(">II", data[16:24])
    return 1 <= width <= 10000 and 1 <= height <= 10000 and b"IEND" in data[-32:]


def _validate_webp_bytes(data: bytes) -> bool:
    if len(data) < 20 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return False
    chunk_tag = data[12:16]
    return chunk_tag in {b"VP8 ", b"VP8L", b"VP8X"}


def _validate_jpeg_bytes(data: bytes) -> bool:
    if len(data) < 16 or not data.startswith(b"\xff\xd8\xff"):
        return False
    if not data.rstrip(b"\x00").endswith(b"\xff\xd9"):
        return False
    # Scan for at least one Start-Of-Frame marker (SOF0/SOF1/SOF2) with non-zero dimensions
    idx = 2
    n = len(data)
    while idx + 4 < n:
        if data[idx] != 0xFF:
            idx += 1
            continue
        while idx < n and data[idx] == 0xFF:
            idx += 1
        if idx >= n:
            break
        marker = data[idx]
        idx += 1
        if marker in (0xD8, 0xD9, 0x00) or (0xD0 <= marker <= 0xD7):
            continue
        if marker == 0xDA:  # Start of Scan (entropy data follows)
            break
        if idx + 2 > n:
            return False
        seg_len = struct.unpack(">H", data[idx : idx + 2])[0]
        if seg_len < 2 or idx + seg_len > n:
            return False
        if marker in (0xC0, 0xC1, 0xC2) and seg_len >= 7:
            height, width = struct.unpack(">HH", data[idx + 3 : idx + 7])
            return 1 <= width <= 10000 and 1 <= height <= 10000
        idx += seg_len
    return False


def _validate_raster_logo(file_storage: FileStorage | None) -> tuple[str, str, bytes]:
    if file_storage is None or not file_storage.filename:
        raise ValidationError("A raster image logo file (PNG, JPEG, or WEBP) is required.")

    display_name = _sanitize_display_filename(file_storage.filename)
    if not display_name:
        raise ValidationError("Uploaded logo filename is invalid.")

    suffix = Path(display_name).suffix.lower().lstrip(".")
    expected_mime = ALLOWED_LOGO_FORMATS.get(suffix)
    if not expected_mime:
        raise ValidationError(
            "Unsupported logo format. Only PNG, JPEG, and WEBP images are allowed (SVG/HTML blocked)."
        )

    raw_bytes = file_storage.read(MAX_LOGO_BYTES + 1)
    if not raw_bytes:
        raise ValidationError("Uploaded logo file is empty.")
    if len(raw_bytes) > MAX_LOGO_BYTES:
        raise ValidationError("Uploaded logo file exceeds the 2 MB size limit.")

    validators = {
        "image/png": _validate_png_bytes,
        "image/jpeg": _validate_jpeg_bytes,
        "image/webp": _validate_webp_bytes,
    }
    if not validators[expected_mime](raw_bytes):
        raise ValidationError(
            f"Uploaded file content does not match a valid {suffix.upper()} raster image signature."
        )

    canonical_ext = "jpg" if suffix == "jpeg" else suffix
    return canonical_ext, expected_mime, raw_bytes


def upload_branding_logo(
    conn: sqlite3.Connection, file_storage: FileStorage | None, storage_dir: Path
) -> dict[str, Any]:
    """Validate, store securely outside SQLite, and attach an institutional raster logo."""
    existing = _ensure_branding_row(conn)
    ext, mime_type, raw_bytes = _validate_raster_logo(file_storage)

    logos_dir = _logo_storage_dir(storage_dir)
    new_filename = f"logo_{uuid.uuid4().hex}.{ext}"
    dest_path = _safe_storage_path(logos_dir, new_filename)
    dest_path.write_bytes(raw_bytes)

    old_filename = existing["logo_filename"]
    try:
        conn.execute(
            """
            UPDATE school_settings
            SET logo_filename = ?,
                logo_mime_type = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = 1;
            """,
            (new_filename, mime_type),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        _safe_delete_file(logos_dir, new_filename)
        raise

    if old_filename and old_filename != new_filename:
        _safe_delete_file(logos_dir, old_filename)

    return get_branding_settings(conn)


def get_branding_logo_file(
    conn: sqlite3.Connection, storage_dir: Path
) -> tuple[Path, str]:
    """Return validated filesystem path and MIME type for serving the school logo."""
    row = _ensure_branding_row(conn)
    logo_filename = row["logo_filename"]
    mime_type = row["logo_mime_type"] or "image/png"
    if not logo_filename:
        raise NotFoundError("No school logo has been configured.")

    logos_dir = _logo_storage_dir(storage_dir)
    logo_path = _safe_storage_path(logos_dir, logo_filename)
    if not logo_path.is_file():
        raise NotFoundError("Configured school logo asset could not be located.")
    return logo_path, mime_type


def delete_branding_logo(
    conn: sqlite3.Connection, storage_dir: Path
) -> dict[str, Any]:
    """Remove any custom logo asset and revert branding to the placeholder state."""
    row = _ensure_branding_row(conn)
    old_filename = row["logo_filename"]

    conn.execute(
        """
        UPDATE school_settings
        SET logo_filename = NULL,
            logo_mime_type = NULL,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = 1;
        """
    )
    conn.commit()

    if old_filename:
        logos_dir = _logo_storage_dir(storage_dir)
        _safe_delete_file(logos_dir, old_filename)

    return get_branding_settings(conn)
