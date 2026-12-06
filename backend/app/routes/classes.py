"""Classes, subjects, curricula, and examination patterns API endpoints."""

from __future__ import annotations

from flask import Blueprint, jsonify, request
from flask.wrappers import Response

from app.database import get_db
from app.services.class_service import (
    list_classes,
    list_curricula,
    list_examination_patterns,
    list_subjects_for_class,
)
from app.services.exceptions import ValidationError
from app.services.subject_config_service import (
    get_subject_configuration,
    list_class_subject_matrix,
    list_subject_configurations,
    set_class_subject_mappings,
    update_subject_configuration,
)

classes_bp = Blueprint("classes", __name__)


@classes_bp.get("/classes")
def get_classes() -> tuple[Response, int]:
    """List all active classes ordered by grade level."""
    items = list_classes(get_db())
    return jsonify({"status": "success", "data": items}), 200


@classes_bp.get("/classes/<int:class_id>/subjects")
def get_class_subjects(class_id: int) -> tuple[Response, int]:
    """List active subjects configured for a specific class."""
    items = list_subjects_for_class(get_db(), class_id)
    return jsonify({"status": "success", "data": items}), 200


@classes_bp.put("/classes/<int:class_id>/subjects")
def put_class_subjects(class_id: int) -> tuple[Response, int]:
    """Configure and confirm the active subjects taught in a specific class."""
    if not request.is_json:
        raise ValidationError("Request body must be a JSON object.")
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or "subject_ids" not in payload:
        raise ValidationError(
            "Request body must contain a 'subject_ids' array.",
            details={"subject_ids": "Provide 'subject_ids' as an array of integer IDs."},
        )
    updated = set_class_subject_mappings(get_db(), class_id, payload["subject_ids"])
    return (
        jsonify(
            {
                "status": "success",
                "message": f"Subjects updated for {updated['class_name']}.",
                "data": updated,
            }
        ),
        200,
    )


@classes_bp.get("/classes/subject-matrix")
def get_class_subject_matrix() -> tuple[Response, int]:
    """Return full class-subject availability matrix and optional unconfirmed PCTB hints."""
    matrix = list_class_subject_matrix(get_db())
    return jsonify({"status": "success", "data": matrix}), 200


@classes_bp.get("/subjects")
def get_subjects() -> tuple[Response, int]:
    """List all centralized subjects with metadata configuration."""
    include_inactive = (request.args.get("include_inactive") or "").strip().lower() in {
        "1",
        "true",
        "yes",
    }
    items = list_subject_configurations(get_db(), include_inactive=include_inactive)
    return jsonify({"status": "success", "data": items}), 200


@classes_bp.get("/subjects/<int:subject_id>")
def get_subject_detail(subject_id: int) -> tuple[Response, int]:
    """Retrieve one subject with its centralized configuration."""
    item = get_subject_configuration(get_db(), subject_id)
    return jsonify({"status": "success", "data": item}), 200


@classes_bp.patch("/subjects/<int:subject_id>")
def patch_subject_detail(subject_id: int) -> tuple[Response, int]:
    """Update centralized metadata or active status for a subject."""
    if not request.is_json:
        raise ValidationError("Request body must be a JSON object.")
    payload = request.get_json(silent=True)
    updated = update_subject_configuration(get_db(), subject_id, payload)
    return (
        jsonify(
            {
                "status": "success",
                "message": f"Subject '{updated['display_name']}' configuration updated.",
                "data": updated,
            }
        ),
        200,
    )


@classes_bp.get("/curricula")
def get_curricula() -> tuple[Response, int]:
    """List all active curricula."""
    items = list_curricula(get_db())
    return jsonify({"status": "success", "data": items}), 200


@classes_bp.get("/examination-patterns")
def get_examination_patterns() -> tuple[Response, int]:
    """List all active examination patterns."""
    items = list_examination_patterns(get_db())
    return jsonify({"status": "success", "data": items}), 200
