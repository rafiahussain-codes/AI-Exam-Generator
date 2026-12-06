"""Dashboard API endpoints."""

from __future__ import annotations

from flask import Blueprint, jsonify
from flask.wrappers import Response

from app.database import get_db
from app.services.dashboard_service import get_dashboard_stats

dashboard_bp = Blueprint("dashboard", __name__)


@dashboard_bp.get("/dashboard/stats")
def dashboard_stats() -> tuple[Response, int]:
    """Return live dashboard statistics and recent paper configuration activity."""
    stats = get_dashboard_stats(get_db())
    return jsonify({"status": "success", "data": stats}), 200
