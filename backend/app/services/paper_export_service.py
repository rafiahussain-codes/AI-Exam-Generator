"""Paper export orchestration, readiness enforcement, safe storage, and metadata persistence (Phase 9)."""

from __future__ import annotations

import copy
import re
import sqlite3
import tempfile
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from app.services.branding_service import get_branding_logo_file, get_branding_settings
from app.services.document_service import _safe_storage_path
from app.services.docx_export_service import render_answer_key_docx, render_student_paper_docx
from app.services.exceptions import ApiError, NotFoundError, ValidationError
from app.services.paper_history_service import (
    _validate_student_paper_json,
    get_paper,
    get_paper_revision,
    validate_target_a4_pages,
)
from app.services.paper_validation_service import (
    compute_export_readiness,
    get_saved_validation_report,
    validate_paper_revision,
)
from app.services.pdf_export_service import render_answer_key_pdf, render_student_paper_pdf
from app.services.subject_config_service import get_subject_configuration
from app.services.template_schema import build_default_template_config
from app.services.template_service import get_template

SUPPORTED_EXPORT_FORMATS: tuple[str, ...] = ("docx", "pdf")
SUPPORTED_DOCUMENT_TYPES: tuple[str, ...] = ("student_paper", "answer_key")
EXPORT_MIME_TYPES: dict[str, str] = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pdf": "application/pdf",
}
_SAFE_UID_RE = re.compile(r"^exp_[0-9a-f]{16,64}$")
_SAFE_SLUG_RE = re.compile(r"[^A-Za-z0-9_-]+")


def _exports_dir_for_paper(storage_dir: Path, paper_id: int) -> Path:
    base = (Path(storage_dir).resolve() / "exports" / f"paper_{int(paper_id)}").resolve()
    base.mkdir(parents=True, exist_ok=True)
    return base


def _build_safe_export_filename(
    *,
    title: str,
    revision_number: int,
    document_type: str,
    export_format: str,
    export_uid: str,
) -> str:
    slug = _SAFE_SLUG_RE.sub("_", str(title or "exam_paper")).strip("_")[:48] or "exam_paper"
    short_uid = export_uid.replace("exp_", "")[:8]
    return f"{slug}_rev{int(revision_number)}_{document_type}_{short_uid}.{export_format}"


def _validate_export_args(
    *,
    paper_id: Any,
    revision_number: Any,
    export_format: Any,
    document_type: Any,
) -> tuple[int, int, str, str]:
    if isinstance(paper_id, bool) or not isinstance(paper_id, int) or paper_id <= 0:
        raise ValidationError("paper_id must be a positive integer.")
    if (
        revision_number is None
        or isinstance(revision_number, bool)
        or not isinstance(revision_number, int)
        or revision_number <= 0
    ):
        raise ValidationError(
            "revision_number is required and must be a positive integer.",
            details={"revision_number": "Specify the exact paper revision to export."},
        )

    fmt = str(export_format or "").strip().lower()
    if fmt not in SUPPORTED_EXPORT_FORMATS:
        raise ValidationError(
            f"Unsupported export format '{export_format}'. Allowed formats: {', '.join(SUPPORTED_EXPORT_FORMATS)}.",
            details={"format": "Choose 'docx' or 'pdf'."},
        )

    doc_type = str(document_type or "").strip().lower()
    if doc_type not in SUPPORTED_DOCUMENT_TYPES:
        raise ValidationError(
            f"Unsupported document_type '{document_type}'. Allowed types: {', '.join(SUPPORTED_DOCUMENT_TYPES)}.",
            details={"document_type": "Choose 'student_paper' or 'answer_key'."},
        )

    return int(paper_id), int(revision_number), fmt, doc_type


def _compute_target_achieved(
    requested_a4_pages: int | None,
    actual_page_count: int | None,
    page_count_verified: bool,
) -> bool | None:
    if requested_a4_pages is None or not page_count_verified or actual_page_count is None:
        return None
    return int(actual_page_count) <= int(requested_a4_pages)


def _evaluate_revision_readiness(
    conn: sqlite3.Connection,
    paper_id: int,
    revision_number: int,
    *,
    app_config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute backend-authoritative validation readiness for the exact requested revision."""
    saved_rep = get_saved_validation_report(conn, paper_id, revision_number=revision_number)
    report = saved_rep.get("validation_report")
    if not isinstance(report, Mapping):
        report = validate_paper_revision(
            conn,
            paper_id,
            revision_number=revision_number,
            include_ai_review=False,
            app_config=app_config,
        )

    issues = list(report.get("issues") or [])
    ack_ids = list(saved_rep.get("acknowledged_warning_ids") or [])
    return compute_export_readiness(issues, ack_ids)


def _enforce_revision_readiness(
    conn: sqlite3.Connection,
    paper_id: int,
    revision_number: int,
    *,
    app_config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify backend-authoritative validation readiness for the exact requested revision."""
    readiness = _evaluate_revision_readiness(
        conn, paper_id, revision_number, app_config=app_config
    )
    if not readiness["is_export_ready"]:
        summary = readiness["summary"]
        if summary["errors"] > 0:
            msg = (
                f"Export blocked: revision {revision_number} has {summary['errors']} "
                f"blocking validation error(s). Fix them before exporting."
            )
        else:
            msg = (
                f"Export blocked: revision {revision_number} has {summary['unacknowledged_warnings']} "
                f"unacknowledged warning(s). Acknowledge warnings or resolve them before exporting."
            )
        raise ApiError(
            msg,
            status_code=422,
            error="Paper Not Ready for Export",
            details={
                "paper_id": paper_id,
                "revision_number": revision_number,
                "readiness": readiness,
            },
        )
    return readiness


def _resolve_export_context(
    conn: sqlite3.Connection,
    *,
    paper_id: int,
    revision_number: int,
    storage_dir: Path,
) -> dict[str, Any]:
    paper_data = get_paper(conn, paper_id, revision_number=revision_number)
    revision = get_paper_revision(conn, paper_id, revision_number)

    tpl_config = build_default_template_config()
    tpl_id = paper_data.get("template_id")
    if tpl_id is not None:
        try:
            tpl = get_template(conn, int(tpl_id))
            if isinstance(tpl.get("configuration"), Mapping):
                tpl_config = dict(tpl["configuration"])
        except NotFoundError:
            pass

    subject_cfg: dict[str, Any] | None = None
    if paper_data.get("subject_id") is not None:
        try:
            subject_cfg = get_subject_configuration(conn, int(paper_data["subject_id"]))
        except NotFoundError:
            subject_cfg = None

    branding = get_branding_settings(conn)
    logo_path: Path | None = None
    if branding.get("has_logo"):
        try:
            logo_path, _ = get_branding_logo_file(conn, storage_dir)
        except NotFoundError:
            logo_path = None

    return {
        "paper_data": paper_data,
        "revision": revision,
        "template_config": tpl_config,
        "subject_config": subject_cfg,
        "branding": branding,
        "logo_path": logo_path,
    }


def _serialize_export_row(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    req_pages = int(d["requested_a4_pages"]) if d.get("requested_a4_pages") is not None else None
    act_pages = int(d["actual_page_count"]) if d.get("actual_page_count") is not None else None
    verified = bool(d["page_count_verified"])
    pid = int(d["paper_id"])
    uid = str(d["export_uid"])
    return {
        "id": int(d["id"]),
        "export_uid": uid,
        "paper_id": pid,
        "revision_number": int(d["revision_number"]),
        "document_type": d["document_type"],
        "format": d["format"],
        "filename": d["filename"],
        "mime_type": d["mime_type"],
        "file_size_bytes": int(d["file_size_bytes"]),
        "page_size": "A4",
        "requested_a4_pages": req_pages,
        "actual_page_count": act_pages,
        "page_count_verified": verified,
        "pagination_target_achieved": _compute_target_achieved(
            req_pages, act_pages, verified
        ),
        "pagination_warning": d.get("pagination_warning") or "",
        "download_url": f"/api/papers/{pid}/exports/{uid}/download",
        "created_at": d["created_at"],
    }


def _render_to_path(
    *,
    ctx: Mapping[str, Any],
    export_format: str,
    document_type: str,
    output_path: Path,
    requested_a4_pages: int | None,
) -> dict[str, Any]:
    paper_data = ctx["paper_data"]
    revision = ctx["revision"]
    rev_paper = revision.get("paper") if isinstance(revision.get("paper"), Mapping) else {}
    paper_meta = {
        "title": rev_paper.get("examination_title") or paper_data["title"],
        "class_name": paper_data.get("class_name"),
        "subject_name": paper_data.get("subject_name"),
        "academic_session": paper_data.get("academic_session"),
        "total_marks": rev_paper.get("total_marks") or paper_data.get("total_marks"),
        "time_allowed": rev_paper.get("time_allowed_minutes") or paper_data.get("time_allowed"),
        "revision_number": revision["revision_number"],
    }

    if document_type == "student_paper":
        # Strict isolation: validate and deep-copy student_paper only; never pass answer_key
        clean_student_paper = _validate_student_paper_json(
            copy.deepcopy(revision["paper"])
        )
        if export_format == "docx":
            return render_student_paper_docx(
                student_paper=clean_student_paper,
                output_path=output_path,
                template_config=ctx["template_config"],
                branding=ctx["branding"],
                subject_config=ctx["subject_config"],
                paper_meta=paper_meta,
                blueprint=revision.get("blueprint"),
                logo_path=ctx["logo_path"],
                target_a4_pages=requested_a4_pages,
            )
        return render_student_paper_pdf(
            student_paper=clean_student_paper,
            output_path=output_path,
            template_config=ctx["template_config"],
            branding=ctx["branding"],
            subject_config=ctx["subject_config"],
            paper_meta=paper_meta,
            blueprint=revision.get("blueprint"),
            logo_path=ctx["logo_path"],
            target_a4_pages=requested_a4_pages,
        )

    # Dedicated isolated Answer Key path (paginates independently)
    clean_answer_key = copy.deepcopy(revision.get("answer_key") or [])
    if export_format == "docx":
        return render_answer_key_docx(
            answer_key=clean_answer_key,
            output_path=output_path,
            template_config=ctx["template_config"],
            branding=ctx["branding"],
            subject_config=ctx["subject_config"],
            paper_meta=paper_meta,
            logo_path=ctx["logo_path"],
        )
    return render_answer_key_pdf(
        answer_key=clean_answer_key,
        output_path=output_path,
        template_config=ctx["template_config"],
        branding=ctx["branding"],
        subject_config=ctx["subject_config"],
        paper_meta=paper_meta,
        logo_path=ctx["logo_path"],
    )


def preview_export_readiness_and_pagination(
    conn: sqlite3.Connection,
    paper_id: int,
    *,
    revision_number: int,
    export_format: str = "pdf",
    document_type: str = "student_paper",
    storage_dir: Path,
    target_a4_pages: Any = None,
    has_target_override: bool = False,
    app_config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Run readiness check and pre-download A4 pagination preview without saving a permanent file."""
    pid, rev_num, fmt, doc_type = _validate_export_args(
        paper_id=paper_id,
        revision_number=revision_number,
        export_format=export_format,
        document_type=document_type,
    )
    readiness = _evaluate_revision_readiness(
        conn, pid, rev_num, app_config=app_config
    )
    ctx = _resolve_export_context(
        conn, paper_id=pid, revision_number=rev_num, storage_dir=storage_dir
    )
    resolved_pages = (
        validate_target_a4_pages(target_a4_pages, "target_a4_pages")
        if has_target_override
        else ctx["revision"].get("target_a4_pages")
    )
    if doc_type == "answer_key":
        resolved_pages = None

    if not readiness["is_export_ready"]:
        return {
            "paper_id": pid,
            "revision_number": rev_num,
            "format": fmt,
            "document_type": doc_type,
            "is_export_ready": False,
            "readiness": readiness,
            "page_size": "A4",
            "requested_a4_pages": resolved_pages,
            "actual_page_count": None,
            "page_count_verified": False,
            "pagination_target_achieved": None,
            "pagination_warning": "",
            "font_warning": "",
            "applied_font_pt": None,
        }

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
        tmp_out = Path(tmp_dir) / f"preview.{fmt}"
        render_meta = _render_to_path(
            ctx=ctx,
            export_format=fmt,
            document_type=doc_type,
            output_path=tmp_out,
            requested_a4_pages=resolved_pages,
        )

    act_pages = render_meta.get("actual_page_count")
    verified = bool(render_meta.get("page_count_verified"))
    return {
        "paper_id": pid,
        "revision_number": rev_num,
        "format": fmt,
        "document_type": doc_type,
        "is_export_ready": True,
        "readiness": readiness,
        "page_size": render_meta.get("page_size", "A4"),
        "requested_a4_pages": resolved_pages,
        "actual_page_count": act_pages,
        "page_count_verified": verified,
        "pagination_target_achieved": _compute_target_achieved(
            resolved_pages, act_pages, verified
        ),
        "pagination_warning": render_meta.get("pagination_warning") or "",
        "font_warning": render_meta.get("font_warning") or "",
        "applied_font_pt": render_meta.get("applied_font_pt"),
    }


def export_paper_document(
    conn: sqlite3.Connection,
    paper_id: int,
    *,
    revision_number: int,
    export_format: str,
    document_type: str,
    storage_dir: Path,
    target_a4_pages: Any = None,
    has_target_override: bool = False,
    app_config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate readiness, render exact revision to DOCX/PDF, store safely, and record metadata."""
    pid, rev_num, fmt, doc_type = _validate_export_args(
        paper_id=paper_id,
        revision_number=revision_number,
        export_format=export_format,
        document_type=document_type,
    )
    _enforce_revision_readiness(conn, pid, rev_num, app_config=app_config)
    ctx = _resolve_export_context(
        conn, paper_id=pid, revision_number=rev_num, storage_dir=storage_dir
    )

    resolved_pages = (
        validate_target_a4_pages(target_a4_pages, "target_a4_pages")
        if has_target_override
        else ctx["revision"].get("target_a4_pages")
    )
    if doc_type == "answer_key":
        resolved_pages = None

    export_uid = f"exp_{uuid.uuid4().hex}"
    filename = _build_safe_export_filename(
        title=ctx["paper_data"]["title"],
        revision_number=rev_num,
        document_type=doc_type,
        export_format=fmt,
        export_uid=export_uid,
    )
    export_dir = _exports_dir_for_paper(storage_dir, pid)
    dest_path = _safe_storage_path(export_dir, filename)

    render_meta = _render_to_path(
        ctx=ctx,
        export_format=fmt,
        document_type=doc_type,
        output_path=dest_path,
        requested_a4_pages=resolved_pages,
    )
    if not dest_path.is_file():
        raise ApiError("Exported file was not created cleanly.", status_code=500, error="Export Error")

    file_size = int(dest_path.stat().st_size)
    mime_type = EXPORT_MIME_TYPES[fmt]
    actual_pages = render_meta.get("actual_page_count")
    verified_flag = 1 if render_meta.get("page_count_verified") else 0
    pag_warn = str(render_meta.get("pagination_warning") or "")

    with conn:
        conn.execute(
            """
            INSERT INTO paper_exports (
                export_uid,
                paper_id,
                revision_number,
                document_type,
                format,
                filename,
                mime_type,
                file_size_bytes,
                requested_a4_pages,
                actual_page_count,
                page_count_verified,
                pagination_warning
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                export_uid,
                pid,
                rev_num,
                doc_type,
                fmt,
                filename,
                mime_type,
                file_size,
                resolved_pages,
                actual_pages,
                verified_flag,
                pag_warn,
            ),
        )

    row = conn.execute(
        "SELECT * FROM paper_exports WHERE export_uid = ?;", (export_uid,)
    ).fetchone()
    assert row is not None
    serialized = _serialize_export_row(row)
    serialized["font_warning"] = render_meta.get("font_warning") or ""
    serialized["applied_font_pt"] = render_meta.get("applied_font_pt")
    return serialized


def list_paper_exports(conn: sqlite3.Connection, paper_id: int) -> list[dict[str, Any]]:
    """List export metadata records for a saved paper newest-first (never exposing server paths)."""
    if isinstance(paper_id, bool) or not isinstance(paper_id, int) or paper_id <= 0:
        raise ValidationError("paper_id must be a positive integer.")
    get_paper(conn, paper_id)
    rows = conn.execute(
        """
        SELECT *
        FROM paper_exports
        WHERE paper_id = ?
        ORDER BY created_at DESC, id DESC;
        """,
        (paper_id,),
    ).fetchall()
    return [_serialize_export_row(r) for r in rows]


def get_export_download_file(
    conn: sqlite3.Connection,
    paper_id: int,
    export_uid: str,
    storage_dir: Path,
) -> tuple[Path, str, str]:
    """Resolve and validate the stored export file path cleanly against path traversal."""
    if isinstance(paper_id, bool) or not isinstance(paper_id, int) or paper_id <= 0:
        raise ValidationError("paper_id must be a positive integer.")
    clean_uid = str(export_uid or "").strip()
    if not _SAFE_UID_RE.match(clean_uid):
        raise NotFoundError(f"Export record '{export_uid}' was not found.")

    row = conn.execute(
        "SELECT * FROM paper_exports WHERE paper_id = ? AND export_uid = ?;",
        (paper_id, clean_uid),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"Export record '{clean_uid}' for paper #{paper_id} was not found.")

    export_dir = _exports_dir_for_paper(storage_dir, paper_id)
    file_path = _safe_storage_path(export_dir, str(row["filename"]))
    if not file_path.is_file():
        raise NotFoundError(
            f"Exported file for '{clean_uid}' is missing from storage."
        )
    return file_path, str(row["mime_type"]), str(row["filename"])
