"""Phase 6.6 Paper Generation and LLM Provider Status REST API endpoints."""

from __future__ import annotations

from flask import Blueprint, current_app, jsonify, request
from flask.wrappers import Response

from app.database import get_db
from app.services.exceptions import NotFoundError, ValidationError
from app.services.llm_service import get_llm_provider_status
from app.services.paper_generation_api_service import generate_exam_paper_api
from app.services.token_budget_service import get_generation_usage, list_generation_usages

exams_bp = Blueprint("exams", __name__)


@exams_bp.get("/exams/provider-status")
def get_exam_provider_status() -> tuple[Response, int]:
    """Return safe, secret-free LLM provider readiness metadata."""
    info = get_llm_provider_status(current_app.config)
    return jsonify({"status": "success", "data": info}), 200


@exams_bp.post("/exams/generate")
def post_generate_exam() -> tuple[Response, int]:
    """Generate and validate a structured examination paper from a config or blueprint."""
    if not request.is_json:
        raise ValidationError("Request body must be a valid JSON object.")
    payload = request.get_json(silent=True)
    if payload is None:
        raise ValidationError("Request body must contain valid JSON.")

    response_body = generate_exam_paper_api(
        get_db(),
        payload,
        app_config=current_app.config,
    )
    return jsonify(response_body), 200


@exams_bp.get("/exams/usage-logs")
def get_exam_usage_logs() -> tuple[Response, int]:
    """Return recent examination generation token-usage summaries without prompt/document data."""
    raw_limit = request.args.get("limit", "25")
    try:
        limit = int(raw_limit)
    except ValueError as exc:
        raise ValidationError("limit query parameter must be an integer.") from exc
    items = list_generation_usages(get_db(), limit=limit)
    return jsonify({"status": "success", "data": items}), 200


@exams_bp.get("/exams/usage-logs/<generation_id>")
def get_exam_usage_log_detail(generation_id: str) -> tuple[Response, int]:
    """Return summary and individual API request token records for a generation_id."""
    detail = get_generation_usage(get_db(), generation_id)
    if detail is None:
        raise NotFoundError(f"Generation usage log '{generation_id}' was not found.")
    return jsonify({"status": "success", "data": detail}), 200
