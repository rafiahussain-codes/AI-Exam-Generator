"""Phase 8.2 Saved Papers, Revision History & Restoration REST API endpoints."""

from __future__ import annotations

from pathlib import Path

from flask import Blueprint, current_app, jsonify, request, send_file
from flask.wrappers import Response

from app.database import get_db
from app.services.exceptions import NotFoundError, ValidationError
from app.services.paper_export_service import (
    export_paper_document,
    get_export_download_file,
    list_paper_exports,
    preview_export_readiness_and_pagination,
)
from app.services.paper_history_service import (
    compare_paper_revisions,
    create_paper_revision,
    get_paper,
    get_paper_revision,
    list_paper_revisions,
    list_papers,
    restore_paper_revision,
)
from app.services.paper_validation_service import (
    acknowledge_paper_warnings,
    get_saved_validation_report,
    validate_paper_revision,
)
from app.services.question_editor_service import (
    accept_question_proposal,
    add_paper_question,
    delete_paper_question,
    edit_paper_question,
    propose_question_regeneration,
    reject_question_proposal,
    update_paper_structure,
)
from app.services.subject_config_service import get_subject_configuration
from app.services.template_service import get_template

papers_bp = Blueprint("papers", __name__)


def _parse_int_arg(raw: str | None, name: str, default: int) -> int:
    if raw is None or raw == "":
        return default
    try:
        return int(str(raw).strip())
    except ValueError as exc:
        raise ValidationError(f"{name} query parameter must be an integer.") from exc


def _require_json_object() -> dict:
    if not request.is_json:
        raise ValidationError("Request body must be a valid JSON object.")
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        raise ValidationError("Request body must be a valid JSON object.")
    return payload


def _attach_selected_template(paper_data: dict) -> dict:
    db = get_db()
    tpl_id = paper_data.get("template_id")
    if tpl_id is not None:
        try:
            tpl = get_template(db, int(tpl_id))
            paper_data["selected_template"] = {
                "template_id": tpl["id"],
                "name": tpl["name"],
                "category": tpl["category"],
                "is_system": bool(tpl["is_system"]),
                "version_number": int(
                    paper_data.get("template_version_number") or tpl["current_version"]
                ),
                "configuration": tpl.get("configuration"),
            }
        except NotFoundError:
            pass
    subj_id = paper_data.get("subject_id")
    if subj_id is not None:
        try:
            paper_data["subject_config"] = get_subject_configuration(db, int(subj_id))
        except NotFoundError:
            pass
    return paper_data


@papers_bp.get("/papers")
def get_papers_list() -> tuple[Response, int]:
    """List saved papers with pagination and optional scope/status filters."""
    page = _parse_int_arg(request.args.get("page"), "page", 1)
    per_page = _parse_int_arg(request.args.get("per_page"), "per_page", 20)
    filters = {
        "class_id": request.args.get("class_id"),
        "subject_id": request.args.get("subject_id"),
        "curriculum_id": request.args.get("curriculum_id"),
        "configuration_id": request.args.get("configuration_id"),
        "status": request.args.get("status"),
        "search": request.args.get("search"),
    }
    result = list_papers(get_db(), filters=filters, page=page, per_page=per_page)
    return jsonify({"status": "success", "data": result["items"], "pagination": result["pagination"]}), 200


@papers_bp.get("/papers/<int:paper_id>")
def get_paper_detail(paper_id: int) -> tuple[Response, int]:
    """Retrieve saved paper metadata and its current revision."""
    data = _attach_selected_template(get_paper(get_db(), paper_id))
    return jsonify({"status": "success", "data": data}), 200


@papers_bp.get("/papers/<int:paper_id>/revisions")
def get_paper_revisions_list(paper_id: int) -> tuple[Response, int]:
    """List all historical revisions for a saved paper ordered newest first."""
    revisions = list_paper_revisions(get_db(), paper_id)
    return jsonify({"status": "success", "data": revisions}), 200


@papers_bp.get("/papers/<int:paper_id>/revisions/compare")
def get_compare_paper_revisions(paper_id: int) -> tuple[Response, int]:
    """Compare two historical revisions by stable question_id."""
    raw_from = request.args.get("from")
    raw_to = request.args.get("to")
    if raw_from in (None, "") or raw_to in (None, ""):
        raise ValidationError("Both 'from' and 'to' query parameters are required.")
    from_rev = _parse_int_arg(raw_from, "from", 0)
    to_rev = _parse_int_arg(raw_to, "to", 0)
    diff = compare_paper_revisions(get_db(), paper_id, from_rev, to_rev)
    return jsonify({"status": "success", "data": diff}), 200


@papers_bp.patch("/papers/<int:paper_id>/structure")
def patch_paper_structure(paper_id: int) -> tuple[Response, int]:
    """Update paper title/instructions or safely reorder sections and questions."""
    payload = _require_json_object()
    updated = _attach_selected_template(
        update_paper_structure(get_db(), paper_id, payload)
    )
    return (
        jsonify(
            {
                "status": "success",
                "message": f"Paper structure updated (Revision {updated['current_revision_number']}).",
                "data": updated,
            }
        ),
        200,
    )


@papers_bp.get("/papers/<int:paper_id>/revisions/<int:revision_number>")
def get_paper_revision_detail(
    paper_id: int, revision_number: int
) -> tuple[Response, int]:
    """Retrieve a specific historical revision snapshot for a saved paper."""
    rev = get_paper_revision(get_db(), paper_id, revision_number)
    return jsonify({"status": "success", "data": rev}), 200


@papers_bp.post("/papers/<int:paper_id>/revisions")
def post_create_paper_revision(paper_id: int) -> tuple[Response, int]:
    """Append a new revision for a saved paper without modifying prior revisions."""
    payload = _require_json_object()
    updated = _attach_selected_template(
        create_paper_revision(get_db(), paper_id, payload)
    )
    return (
        jsonify(
            {
                "status": "success",
                "message": f"Saved revision {updated['current_revision_number']} for paper #{paper_id}.",
                "data": updated,
            }
        ),
        201,
    )


@papers_bp.post("/papers/<int:paper_id>/restore/<int:revision_number>")
def post_restore_paper_revision(
    paper_id: int, revision_number: int
) -> tuple[Response, int]:
    """Restore an earlier revision non-destructively by creating a new revision."""
    change_note = None
    if request.is_json:
        body = request.get_json(silent=True)
        if isinstance(body, dict):
            change_note = body.get("change_note")
    updated = _attach_selected_template(
        restore_paper_revision(
            get_db(),
            paper_id,
            revision_number,
            change_note=change_note,
        )
    )
    return (
        jsonify(
            {
                "status": "success",
                "message": (
                    f"Restored revision {revision_number} as new revision "
                    f"{updated['current_revision_number']}."
                ),
                "data": updated,
            }
        ),
        201,
    )


@papers_bp.post("/papers/<int:paper_id>/validate")
def post_validate_paper(paper_id: int) -> tuple[Response, int]:
    """Run universal + subject-specific validation on current or requested paper revision."""
    revision_number = None
    include_ai_review = False
    if request.is_json:
        body = request.get_json(silent=True)
        if body is not None:
            if not isinstance(body, dict):
                raise ValidationError("Request body must be a JSON object.")
            if body.get("revision_number") is not None:
                raw_rev = body["revision_number"]
                if isinstance(raw_rev, bool) or not isinstance(raw_rev, int) or raw_rev <= 0:
                    raise ValidationError("revision_number must be a positive integer.")
                revision_number = int(raw_rev)
            if "include_ai_review" in body:
                if not isinstance(body["include_ai_review"], bool):
                    raise ValidationError("include_ai_review must be a boolean.")
                include_ai_review = body["include_ai_review"]

    report = validate_paper_revision(
        get_db(),
        paper_id,
        revision_number=revision_number,
        include_ai_review=include_ai_review,
        app_config=current_app.config,
    )
    return (
        jsonify(
            {
                "status": "success",
                "message": f"Validation completed for paper #{paper_id} revision {report['revision_number']}.",
                "data": report,
            }
        ),
        200,
    )


@papers_bp.get("/papers/<int:paper_id>/validation")
def get_paper_validation(paper_id: int) -> tuple[Response, int]:
    """Retrieve saved validation report for current or ?revision_number=N revision."""
    raw_rev = request.args.get("revision_number")
    rev_num = _parse_int_arg(raw_rev, "revision_number", 0) if raw_rev not in (None, "") else None
    result = get_saved_validation_report(get_db(), paper_id, revision_number=rev_num)
    return jsonify({"status": "success", "data": result}), 200


@papers_bp.get("/papers/<int:paper_id>/revisions/<int:revision_number>/validation")
def get_paper_revision_validation(
    paper_id: int, revision_number: int
) -> tuple[Response, int]:
    """Retrieve saved validation report for a specific revision."""
    result = get_saved_validation_report(
        get_db(), paper_id, revision_number=revision_number
    )
    return jsonify({"status": "success", "data": result}), 200


@papers_bp.post("/papers/<int:paper_id>/validation/acknowledge")
def post_acknowledge_paper_warnings(paper_id: int) -> tuple[Response, int]:
    """Acknowledge warning issue IDs on current or requested revision and recalculate readiness."""
    payload = _require_json_object()
    if "issue_ids" not in payload:
        raise ValidationError(
            "Request body must contain 'issue_ids'.",
            details={"issue_ids": "Provide a list of warning issue IDs."},
        )
    rev_num = None
    if payload.get("revision_number") is not None:
        raw_rev = payload["revision_number"]
        if isinstance(raw_rev, bool) or not isinstance(raw_rev, int) or raw_rev <= 0:
            raise ValidationError("revision_number must be a positive integer.")
        rev_num = int(raw_rev)

    report = acknowledge_paper_warnings(
        get_db(),
        paper_id,
        payload["issue_ids"],
        revision_number=rev_num,
    )
    return (
        jsonify(
            {
                "status": "success",
                "message": f"Warnings acknowledged for paper #{paper_id} revision {report['revision_number']}.",
                "data": report,
            }
        ),
        200,
    )


@papers_bp.patch("/papers/<int:paper_id>/questions/<question_id>")
def patch_paper_question(paper_id: int, question_id: str) -> tuple[Response, int]:
    """Manually edit a single question and save a new validated revision."""
    payload = _require_json_object()
    updated = _attach_selected_template(
        edit_paper_question(get_db(), paper_id, question_id, payload)
    )
    return (
        jsonify(
            {
                "status": "success",
                "message": f"Question {question_id} updated (Revision {updated['current_revision_number']}).",
                "data": updated,
            }
        ),
        200,
    )


@papers_bp.post("/papers/<int:paper_id>/questions")
def post_add_paper_question(paper_id: int) -> tuple[Response, int]:
    """Add a new question to an existing section and save a new validated revision."""
    payload = _require_json_object()
    updated = _attach_selected_template(
        add_paper_question(get_db(), paper_id, payload)
    )
    return (
        jsonify(
            {
                "status": "success",
                "message": f"Question added (Revision {updated['current_revision_number']}).",
                "data": updated,
            }
        ),
        201,
    )


@papers_bp.delete("/papers/<int:paper_id>/questions/<question_id>")
def delete_single_paper_question(
    paper_id: int, question_id: str
) -> tuple[Response, int]:
    """Delete one question and save a new validated revision without altering prior revisions."""
    expected_rev = None
    change_note = None
    raw_q_rev = request.args.get("expected_revision_number")
    if raw_q_rev not in (None, ""):
        expected_rev = _parse_int_arg(raw_q_rev, "expected_revision_number", 0)
    if request.is_json:
        body = request.get_json(silent=True)
        if isinstance(body, dict):
            if body.get("expected_revision_number") is not None:
                raw_rev = body["expected_revision_number"]
                if isinstance(raw_rev, bool) or not isinstance(raw_rev, int) or raw_rev <= 0:
                    raise ValidationError("expected_revision_number must be a positive integer.")
                expected_rev = int(raw_rev)
            change_note = body.get("change_note")

    updated = _attach_selected_template(
        delete_paper_question(
            get_db(),
            paper_id,
            question_id,
            expected_revision_number=expected_rev,
            change_note=change_note,
        )
    )
    return (
        jsonify(
            {
                "status": "success",
                "message": f"Question {question_id} deleted (Revision {updated['current_revision_number']}).",
                "data": updated,
            }
        ),
        200,
    )


@papers_bp.post("/papers/<int:paper_id>/questions/<question_id>/regenerate")
def post_regenerate_paper_question(
    paper_id: int, question_id: str
) -> tuple[Response, int]:
    """Generate a pending targeted AI regeneration proposal for one question."""
    payload = _require_json_object() if request.data else {}
    proposal = propose_question_regeneration(
        get_db(),
        paper_id,
        question_id,
        mode=str(payload.get("mode") or "improve_wording"),
        instruction=str(payload.get("instruction") or ""),
        target_question_type=payload.get("target_question_type"),
        target_marks=payload.get("target_marks"),
        target_difficulty=payload.get("target_difficulty"),
        app_config=current_app.config,
    )
    return (
        jsonify(
            {
                "status": "success",
                "message": f"AI proposal generated for question {question_id}. Review and accept to save.",
                "data": proposal,
            }
        ),
        200,
    )


@papers_bp.post("/papers/<int:paper_id>/proposals/<proposal_uid>/accept")
def post_accept_question_proposal(
    paper_id: int, proposal_uid: str
) -> tuple[Response, int]:
    """Accept a pending AI proposal and persist a new validated paper revision."""
    expected_rev = None
    change_note = None
    if request.is_json:
        body = request.get_json(silent=True)
        if isinstance(body, dict):
            if body.get("expected_revision_number") is not None:
                raw_rev = body["expected_revision_number"]
                if isinstance(raw_rev, bool) or not isinstance(raw_rev, int) or raw_rev <= 0:
                    raise ValidationError("expected_revision_number must be a positive integer.")
                expected_rev = int(raw_rev)
            change_note = body.get("change_note")

    updated = _attach_selected_template(
        accept_question_proposal(
            get_db(),
            paper_id,
            proposal_uid,
            expected_revision_number=expected_rev,
            change_note=change_note,
        )
    )
    return (
        jsonify(
            {
                "status": "success",
                "message": f"Accepted AI proposal as Revision {updated['current_revision_number']}.",
                "data": updated,
            }
        ),
        200,
    )


@papers_bp.post("/papers/<int:paper_id>/proposals/<proposal_uid>/reject")
def post_reject_question_proposal(
    paper_id: int, proposal_uid: str
) -> tuple[Response, int]:
    """Reject a pending AI proposal without modifying any paper revision."""
    rejected = reject_question_proposal(get_db(), paper_id, proposal_uid)
    return (
        jsonify(
            {
                "status": "success",
                "message": "AI proposal rejected without modifying the paper.",
                "data": rejected,
            }
        ),
        200,
    )


@papers_bp.post("/papers/<int:paper_id>/export/preview")
def post_preview_paper_export(paper_id: int) -> tuple[Response, int]:
    """Preview readiness and A4 pagination metrics for a specific paper revision before downloading."""
    payload = _require_json_object()
    storage_dir = Path(current_app.config["STORAGE_DIR"])
    has_override = "target_a4_pages" in payload
    result = preview_export_readiness_and_pagination(
        get_db(),
        paper_id,
        revision_number=payload.get("revision_number"),
        export_format=payload.get("format", "pdf"),
        document_type=payload.get("document_type", "student_paper"),
        storage_dir=storage_dir,
        target_a4_pages=payload.get("target_a4_pages"),
        has_target_override=has_override,
        app_config=current_app.config,
    )
    return jsonify({"status": "success", "data": result}), 200


@papers_bp.post("/papers/<int:paper_id>/export")
def post_export_paper(paper_id: int) -> tuple[Response, int]:
    """Generate a validated DOCX or PDF export for an exact saved revision and record metadata."""
    payload = _require_json_object()
    storage_dir = Path(current_app.config["STORAGE_DIR"])
    has_override = "target_a4_pages" in payload
    exported = export_paper_document(
        get_db(),
        paper_id,
        revision_number=payload.get("revision_number"),
        export_format=payload.get("format"),
        document_type=payload.get("document_type", "student_paper"),
        storage_dir=storage_dir,
        target_a4_pages=payload.get("target_a4_pages"),
        has_target_override=has_override,
        app_config=current_app.config,
    )
    return (
        jsonify(
            {
                "status": "success",
                "message": (
                    f"Exported {exported['document_type'].replace('_', ' ')} "
                    f"({exported['format'].upper()}) for Revision {exported['revision_number']}."
                ),
                "data": exported,
            }
        ),
        201,
    )


@papers_bp.get("/papers/<int:paper_id>/exports")
def get_paper_exports_list(paper_id: int) -> tuple[Response, int]:
    """List export metadata records for a saved paper without exposing server paths."""
    items = list_paper_exports(get_db(), paper_id)
    return jsonify({"status": "success", "data": items}), 200


@papers_bp.get("/papers/<int:paper_id>/exports/<export_uid>/download")
def get_paper_export_download(paper_id: int, export_uid: str) -> Response:
    """Download a previously exported DOCX or PDF artifact safely."""
    storage_dir = Path(current_app.config["STORAGE_DIR"])
    file_path, mime_type, filename = get_export_download_file(
        get_db(), paper_id, export_uid, storage_dir
    )
    response = send_file(
        file_path,
        mimetype=mime_type,
        as_attachment=True,
        download_name=filename,
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response
