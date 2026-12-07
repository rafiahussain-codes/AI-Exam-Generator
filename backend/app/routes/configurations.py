"""Paper configuration draft CRUD API endpoints."""

from __future__ import annotations

from flask import Blueprint, jsonify, request
from flask.wrappers import Response

from app.database import get_db
from app.services.configuration_service import (
    associate_configuration_template,
    create_paper_configuration,
    delete_paper_configuration,
    get_paper_configuration,
    list_paper_configurations,
    update_paper_configuration,
)
from app.services.exceptions import ValidationError

configurations_bp = Blueprint("configurations", __name__)


@configurations_bp.post("/paper-configurations")
def post_paper_configuration() -> tuple[Response, int]:
    """Validate and save a draft examination paper configuration."""
    payload = request.get_json(silent=False) if request.is_json else None
    created = create_paper_configuration(get_db(), payload)
    return (
        jsonify(
            {
                "status": "success",
                "message": (
                    "Draft examination paper configuration saved. "
                    "AI question generation will be implemented in Phase 6."
                ),
                "data": created,
            }
        ),
        201,
    )


@configurations_bp.get("/paper-configurations")
def get_paper_configurations() -> tuple[Response, int]:
    """List saved examination paper configurations."""
    items = list_paper_configurations(get_db())
    return jsonify({"status": "success", "data": items}), 200


@configurations_bp.get("/paper-configurations/<int:config_id>")
def get_paper_configuration_detail(config_id: int) -> tuple[Response, int]:
    """Retrieve a single examination paper configuration by ID."""
    item = get_paper_configuration(get_db(), config_id)
    return jsonify({"status": "success", "data": item}), 200


@configurations_bp.put("/paper-configurations/<int:config_id>")
def put_paper_configuration(config_id: int) -> tuple[Response, int]:
    """Update an existing draft examination paper configuration in place."""
    payload = request.get_json(silent=False) if request.is_json else None
    updated = update_paper_configuration(get_db(), config_id, payload)
    return (
        jsonify(
            {
                "status": "success",
                "message": "Examination paper configuration updated successfully.",
                "data": updated,
            }
        ),
        200,
    )


@configurations_bp.patch("/paper-configurations/<int:config_id>/template")
def patch_configuration_template(config_id: int) -> tuple[Response, int]:
    """Associate an active template or clear the template association on a saved configuration."""
    if not request.is_json:
        raise ValidationError("Request body must be a JSON object.")
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or "template_id" not in payload:
        raise ValidationError("Request body must contain 'template_id' (integer or null).")

    raw_tpl_id = payload["template_id"]
    if raw_tpl_id is not None:
        if isinstance(raw_tpl_id, bool) or not isinstance(raw_tpl_id, int) or raw_tpl_id <= 0:
            raise ValidationError("template_id must be a positive integer or null.")

    updated = associate_configuration_template(get_db(), config_id, raw_tpl_id)
    return (
        jsonify(
            {
                "status": "success",
                "message": "Template association updated successfully.",
                "data": updated,
            }
        ),
        200,
    )


@configurations_bp.delete("/paper-configurations/<int:config_id>")
def remove_paper_configuration(config_id: int) -> tuple[Response, int]:
    """Delete a saved examination paper configuration by ID."""
    deleted = delete_paper_configuration(get_db(), config_id)
    return (
        jsonify(
            {
                "status": "success",
                "message": "Paper configuration deleted successfully.",
                "data": deleted,
            }
        ),
        200,
    )
