"""Flask application factory for ExamCraft AI backend."""

from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from flask import Flask, jsonify
from flask.wrappers import Response
from flask_cors import CORS
from werkzeug.exceptions import HTTPException

from app.config import Config
from app.database import init_app as init_database
from app.routes import register_blueprints
from app.services.embedding_service import prewarm_embedding_model_async
from app.services.exceptions import ApiError


def _configure_logging(app: Flask) -> None:
    """Configure console and rotating file logging for the application."""
    log_level_name = str(app.config.get("LOG_LEVEL", "INFO")).upper()
    log_level = getattr(logging, log_level_name, logging.INFO)

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    )

    root_logger = logging.getLogger()
    root_logger.setLevel(log_level)
    app.logger.handlers.clear()
    app.logger.propagate = True

    if not any(isinstance(h, logging.StreamHandler) for h in root_logger.handlers):
        stream_handler = logging.StreamHandler()
        stream_handler.setLevel(log_level)
        stream_handler.setFormatter(formatter)
        root_logger.addHandler(stream_handler)

    log_dir = Path(app.config["LOG_DIR"])
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "examcraft.log"

    if not any(
        isinstance(h, RotatingFileHandler)
        and Path(h.baseFilename).resolve() == log_file.resolve()
        for h in root_logger.handlers
    ):
        file_handler = RotatingFileHandler(
            log_file, maxBytes=1_048_576, backupCount=3, encoding="utf-8"
        )
        file_handler.setLevel(log_level)
        file_handler.setFormatter(formatter)
        root_logger.addHandler(file_handler)


def _register_error_handlers(app: Flask) -> None:
    """Return consistent JSON payloads for domain, HTTP, and unhandled exceptions."""

    @app.errorhandler(ApiError)
    def handle_api_error(error: ApiError) -> tuple[Response, int]:
        payload: dict[str, Any] = {
            "status": "error",
            "error": error.error,
            "message": error.message,
        }
        if error.details:
            payload["details"] = error.details
        return jsonify(payload), error.status_code

    @app.errorhandler(HTTPException)
    def handle_http_exception(error: HTTPException) -> tuple[Response, int]:
        return (
            jsonify(
                {
                    "status": "error",
                    "error": error.name,
                    "message": error.description,
                }
            ),
            error.code or 500,
        )

    @app.errorhandler(Exception)
    def handle_unexpected_exception(error: Exception) -> tuple[Response, int]:
        app.logger.exception("Unhandled server exception: %s", error)
        return (
            jsonify(
                {
                    "status": "error",
                    "error": "Internal Server Error",
                    "message": "An unexpected error occurred.",
                }
            ),
            500,
        )


def create_app(test_config: dict[str, Any] | None = None) -> Flask:
    """Create and configure the ExamCraft AI Flask application."""
    app = Flask(__name__)
    app.config.from_object(Config)

    if test_config:
        app.config.update(test_config)

    app.json.sort_keys = bool(app.config.get("JSON_SORT_KEYS", False))

    _configure_logging(app)

    allowed_origins = app.config.get("CORS_ALLOWED_ORIGINS", [])
    CORS(
        app,
        resources={r"/api/*": {"origins": allowed_origins}},
        expose_headers=["Content-Disposition"],
        supports_credentials=False,
    )

    init_database(app)
    register_blueprints(app)
    _register_error_handlers(app)

    app.logger.info(
        "%s backend initialized (env=%s, origins=%s)",
        app.config["PROJECT_NAME"],
        app.config["ENV"],
        allowed_origins,
    )

    is_reloader_parent = bool(app.debug) and os.environ.get("WERKZEUG_RUN_MAIN") != "true"
    if (
        not app.config.get("TESTING")
        and app.config.get("PREWARM_EMBEDDING_MODEL", True)
        and not is_reloader_parent
    ):
        prewarm_embedding_model_async(
            str(app.config["EMBEDDING_MODEL_NAME"]),
            str(app.config["EMBEDDING_DEVICE"]),
        )
    return app
