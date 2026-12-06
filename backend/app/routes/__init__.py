"""Blueprint registration for ExamCraft AI API routes."""

from __future__ import annotations

from flask import Flask

from app.routes.branding import branding_bp
from app.routes.classes import classes_bp
from app.routes.configurations import configurations_bp
from app.routes.dashboard import dashboard_bp
from app.routes.documents import documents_bp
from app.routes.exams import exams_bp
from app.routes.health import health_bp
from app.routes.papers import papers_bp
from app.routes.retrieval import retrieval_bp
from app.routes.templates import templates_bp


def register_blueprints(app: Flask) -> None:
    """Attach all API blueprints to the Flask application."""
    app.register_blueprint(health_bp, url_prefix="/api")
    app.register_blueprint(dashboard_bp, url_prefix="/api")
    app.register_blueprint(classes_bp, url_prefix="/api")
    app.register_blueprint(configurations_bp, url_prefix="/api")
    app.register_blueprint(documents_bp, url_prefix="/api")
    app.register_blueprint(exams_bp, url_prefix="/api")
    app.register_blueprint(retrieval_bp, url_prefix="/api")
    app.register_blueprint(templates_bp, url_prefix="/api")
    app.register_blueprint(branding_bp, url_prefix="/api")
    app.register_blueprint(papers_bp, url_prefix="/api")
