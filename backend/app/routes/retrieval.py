"""Semantic search and retrieval API endpoints for Phase 5.5."""

from __future__ import annotations

from pathlib import Path

from flask import Blueprint, current_app, jsonify, request
from flask.wrappers import Response

from app.database import get_db
from app.services.retrieval_service import get_retrieval_status, search_documents

retrieval_bp = Blueprint("retrieval", __name__)


def _retrieval_config() -> dict[str, object]:
    return {
        "persist_directory": Path(current_app.config["VECTOR_STORE_DIR"]),
        "collection_name": str(current_app.config["CHROMA_COLLECTION_NAME"]),
        "anonymized_telemetry": bool(
            current_app.config.get("CHROMA_ANONYMIZED_TELEMETRY", False)
        ),
        "model_name": str(current_app.config["EMBEDDING_MODEL_NAME"]),
        "device": str(current_app.config["EMBEDDING_DEVICE"]),
        "batch_size": int(current_app.config["EMBEDDING_BATCH_SIZE"]),
        "normalize_embeddings": bool(current_app.config["EMBEDDING_NORMALIZE"]),
        "query_prefix": (
            str(current_app.config.get("EMBEDDING_QUERY_PREFIX", "")) or None
        ),
        "default_top_k": int(current_app.config.get("RETRIEVAL_DEFAULT_TOP_K", 5)),
        "max_top_k": int(current_app.config.get("RETRIEVAL_MAX_TOP_K", 25)),
        "max_query_length": int(
            current_app.config.get("RETRIEVAL_MAX_QUERY_LENGTH", 1000)
        ),
        "default_max_distance": current_app.config.get(
            "RETRIEVAL_DEFAULT_MAX_DISTANCE"
        ),
    }


@retrieval_bp.get("/retrieval/status")
def retrieval_status() -> tuple[Response, int]:
    """Return ChromaDB collection readiness and retrieval configuration."""
    cfg = _retrieval_config()
    info = get_retrieval_status(
        persist_directory=cfg["persist_directory"],
        collection_name=str(cfg["collection_name"]),
        anonymized_telemetry=bool(cfg["anonymized_telemetry"]),
        default_top_k=int(cfg["default_top_k"]),
        max_top_k=int(cfg["max_top_k"]),
        default_max_distance=cfg["default_max_distance"],
        model_name=str(cfg["model_name"]),
    )
    return jsonify({"status": "success", "data": info}), 200


@retrieval_bp.post("/retrieval/search")
def retrieval_search() -> tuple[Response, int]:
    """Perform semantic search against indexed document chunks in ChromaDB."""
    payload = request.get_json(silent=False) if request.is_json else None
    cfg = _retrieval_config()
    result = search_documents(
        get_db(),
        payload,
        **cfg,
    )
    return (
        jsonify(
            {
                "status": "success",
                "success": True,
                **result,
            }
        ),
        200,
    )
