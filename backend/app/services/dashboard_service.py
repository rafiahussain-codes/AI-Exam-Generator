"""Dashboard statistics and recent activity aggregation service."""

from __future__ import annotations

import sqlite3
from typing import Any

from app.services.configuration_service import list_paper_configurations


def get_dashboard_stats(conn: sqlite3.Connection) -> dict[str, Any]:
    """Return live dashboard counts and recent paper configuration activity."""
    total_classes = conn.execute(
        "SELECT COUNT(*) AS count FROM classes WHERE is_active = 1;"
    ).fetchone()["count"]

    total_subjects = conn.execute(
        "SELECT COUNT(*) AS count FROM subjects WHERE is_active = 1;"
    ).fetchone()["count"]

    configured_class_subjects = conn.execute(
        "SELECT COUNT(*) AS count FROM class_subjects WHERE is_active = 1;"
    ).fetchone()["count"]

    uploaded_documents = conn.execute(
        "SELECT COUNT(*) AS count FROM documents;"
    ).fetchone()["count"]

    generated_papers = conn.execute(
        "SELECT COUNT(*) AS count FROM paper_configurations WHERE status = 'generated';"
    ).fetchone()["count"]

    draft_configurations = conn.execute(
        "SELECT COUNT(*) AS count FROM paper_configurations WHERE status = 'draft';"
    ).fetchone()["count"]

    recent_activity = list_paper_configurations(conn, limit=5)

    return {
        "total_classes": int(total_classes),
        "total_subjects": int(total_subjects),
        "configured_class_subjects": int(configured_class_subjects),
        "uploaded_documents": int(uploaded_documents),
        "generated_papers": int(generated_papers),
        "draft_configurations": int(draft_configurations),
        "recent_activity": recent_activity,
    }
