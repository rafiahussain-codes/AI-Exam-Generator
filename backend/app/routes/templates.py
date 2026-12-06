"""Phase 7.2 Examination Template CRUD, Versioning, and Lifecycle API endpoints."""

from __future__ import annotations

from flask import Blueprint, jsonify, request
from flask.wrappers import Response

from app.database import get_db
from app.services.exceptions import ValidationError
from app.services.template_service import (
    create_template,
    delete_template,
    duplicate_template,
    get_template,
    get_template_metadata_options,
    list_template_versions,
    list_templates,
    restore_template_version,
    set_template_active_state,
    update_template,
)

templates_bp = Blueprint("templates", __name__)


def _require_json_object() -> dict:
    if not request.is_json:
        raise ValidationError("Request body must be a valid JSON object.")
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        raise ValidationError("Request body must be a valid JSON object.")
    return payload


@templates_bp.get("/templates/meta")
def get_templates_meta() -> tuple[Response, int]:
    """Return template schema metadata, categories, layout options, and default config."""
    return jsonify({"status": "success", "data": get_template_metadata_options(get_db())}), 200


@templates_bp.get("/templates")
def get_templates_list() -> tuple[Response, int]:
    """List templates with optional search and category/scope filters."""
    filters = {
        "search": request.args.get("search"),
        "category": request.args.get("category"),
        "pattern_id": request.args.get("pattern_id"),
        "class_id": request.args.get("class_id"),
        "subject_id": request.args.get("subject_id"),
        "is_system": request.args.get("is_system"),
        "is_active": request.args.get("is_active"),
    }
    items = list_templates(get_db(), filters)
    return jsonify({"status": "success", "data": items}), 200


@templates_bp.get("/templates/<int:template_id>")
def get_template_detail(template_id: int) -> tuple[Response, int]:
    """Retrieve a single examination template and its current version configuration."""
    item = get_template(get_db(), template_id)
    return jsonify({"status": "success", "data": item}), 200


@templates_bp.post("/templates")
def post_create_template() -> tuple[Response, int]:
    """Create a custom examination template."""
    payload = _require_json_object()
    created = create_template(get_db(), payload)
    return (
        jsonify(
            {
                "status": "success",
                "message": "Custom examination template created successfully.",
                "data": created,
            }
        ),
        201,
    )


@templates_bp.put("/templates/<int:template_id>")
def put_update_template(template_id: int) -> tuple[Response, int]:
    """Update a custom template, creating a new immutable version."""
    payload = _require_json_object()
    updated = update_template(get_db(), template_id, payload)
    return (
        jsonify(
            {
                "status": "success",
                "message": f"Template updated to version {updated['current_version']}.",
                "data": updated,
            }
        ),
        200,
    )


@templates_bp.delete("/templates/<int:template_id>")
def remove_template(template_id: int) -> tuple[Response, int]:
    """Delete an unreferenced custom template."""
    deleted = delete_template(get_db(), template_id)
    return (
        jsonify(
            {
                "status": "success",
                "message": f"Deleted custom template '{deleted['name']}'.",
                "data": deleted,
            }
        ),
        200,
    )


@templates_bp.post("/templates/<int:template_id>/duplicate")
def post_duplicate_template(template_id: int) -> tuple[Response, int]:
    """Clone a system or custom template into an independent custom template."""
    payload = request.get_json(silent=True) if request.is_json else None
    cloned = duplicate_template(get_db(), template_id, payload)
    return (
        jsonify(
            {
                "status": "success",
                "message": f"Template duplicated as '{cloned['name']}'.",
                "data": cloned,
            }
        ),
        201,
    )


@templates_bp.post("/templates/<int:template_id>/activate")
def post_activate_template(template_id: int) -> tuple[Response, int]:
    """Activate a template."""
    item = set_template_active_state(get_db(), template_id, is_active=True)
    return (
        jsonify(
            {
                "status": "success",
                "message": f"Template '{item['name']}' activated.",
                "data": item,
            }
        ),
        200,
    )


@templates_bp.post("/templates/<int:template_id>/deactivate")
def post_deactivate_template(template_id: int) -> tuple[Response, int]:
    """Deactivate a template."""
    item = set_template_active_state(get_db(), template_id, is_active=False)
    return (
        jsonify(
            {
                "status": "success",
                "message": f"Template '{item['name']}' deactivated.",
                "data": item,
            }
        ),
        200,
    )


@templates_bp.get("/templates/<int:template_id>/versions")
def get_template_version_history(template_id: int) -> tuple[Response, int]:
    """Retrieve immutable version history for a template."""
    versions = list_template_versions(get_db(), template_id)
    return jsonify({"status": "success", "data": versions}), 200


@templates_bp.post("/templates/<int:template_id>/versions/<int:version_number>/restore")
def post_restore_template_version(
    template_id: int, version_number: int
) -> tuple[Response, int]:
    """Restore an older template version as a new immutable version."""
    restored = restore_template_version(get_db(), template_id, version_number)
    return (
        jsonify(
            {
                "status": "success",
                "message": f"Restored version {version_number} as version {restored['current_version']}.",
                "data": restored,
            }
        ),
        200,
    )
