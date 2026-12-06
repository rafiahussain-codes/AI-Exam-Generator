"""Health-check API endpoint."""

from __future__ import annotations

from flask import Blueprint, jsonify
from flask.wrappers import Response

health_bp = Blueprint("health", __name__)


@health_bp.get("/health")
def health_check() -> tuple[Response, int]:
    """Return service health status for readiness and frontend connectivity checks."""
    return (
        jsonify(
            {
                "status": "success",
                "message": "ExamCraft AI backend is running",
            }
        ),
        200,
    )
