"""Phase 7.3 School Branding Settings & Logo REST API endpoints."""

from __future__ import annotations

import io
from pathlib import Path

from flask import Blueprint, current_app, jsonify, make_response, request, send_file
from flask.wrappers import Response

from app.database import get_db
from app.services.branding_service import (
    delete_branding_logo,
    get_branding_logo_file,
    get_branding_settings,
    update_branding_settings,
    upload_branding_logo,
)
from app.services.exceptions import ValidationError

branding_bp = Blueprint("branding", __name__)


def _storage_dir() -> Path:
    return Path(current_app.config["STORAGE_DIR"])


@branding_bp.get("/settings/branding")
def get_school_branding() -> tuple[Response, int]:
    """Return current Alams Schooling Pakistan branding settings."""
    data = get_branding_settings(get_db())
    return jsonify({"status": "success", "data": data}), 200


@branding_bp.put("/settings/branding")
def put_school_branding() -> tuple[Response, int]:
    """Update singleton institutional branding settings."""
    if not request.is_json:
        raise ValidationError("Request body must be a JSON object.")
    payload = request.get_json(silent=True)
    updated = update_branding_settings(get_db(), payload)
    return (
        jsonify(
            {
                "status": "success",
                "message": "School branding settings updated successfully.",
                "data": updated,
            }
        ),
        200,
    )


@branding_bp.post("/settings/branding/logo")
def post_school_branding_logo() -> tuple[Response, int]:
    """Upload or replace the institutional raster logo securely."""
    logo_file = request.files.get("logo")
    updated = upload_branding_logo(get_db(), logo_file, _storage_dir())
    return (
        jsonify(
            {
                "status": "success",
                "message": "School logo uploaded successfully.",
                "data": updated,
            }
        ),
        200,
    )


@branding_bp.get("/settings/branding/logo")
def get_school_branding_logo() -> Response:
    """Serve the stored institutional logo raster image safely without holding open file locks."""
    logo_path, mime_type = get_branding_logo_file(get_db(), _storage_dir())
    image_bytes = logo_path.read_bytes()
    resp = make_response(
        send_file(
            io.BytesIO(image_bytes),
            mimetype=mime_type,
            conditional=False,
            max_age=0,
        )
    )
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Cache-Control"] = "no-store"
    return resp


@branding_bp.delete("/settings/branding/logo")
def remove_school_branding_logo() -> tuple[Response, int]:
    """Delete the custom institutional logo and restore placeholder mode."""
    updated = delete_branding_logo(get_db(), _storage_dir())
    return (
        jsonify(
            {
                "status": "success",
                "message": "School logo removed successfully.",
                "data": updated,
            }
        ),
        200,
    )
