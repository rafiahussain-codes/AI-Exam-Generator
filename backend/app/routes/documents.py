"""Document Library upload, CRUD, and text processing API endpoints."""

from __future__ import annotations

from pathlib import Path

from flask import Blueprint, current_app, jsonify, request
from flask.wrappers import Response

from app.database import get_db
from app.services.chunking_service import (
    chunk_and_store_document,
    list_document_chunks,
)
from app.services.embedding_service import embed_document_chunks
from app.services.vector_store_service import (
    get_document_indexing_status,
    index_document_vectors,
)
from app.services.document_service import (
    delete_document,
    get_document_detail,
    get_document_metadata_options,
    get_scope_readiness_summary,
    list_documents,
    list_scope_chapters,
    process_document,
    replace_document,
    update_document_metadata,
    upload_document,
)
from app.services.exceptions import ValidationError

documents_bp = Blueprint("documents", __name__)


def _storage_dir() -> Path:
    return Path(current_app.config["STORAGE_DIR"])


def _max_upload_bytes() -> int:
    return int(current_app.config["MAX_CONTENT_LENGTH"])


def _chunk_settings() -> tuple[int, int]:
    return (
        int(current_app.config["CHUNK_SIZE"]),
        int(current_app.config["CHUNK_OVERLAP"]),
    )


def _embedding_settings() -> dict[str, object]:
    return {
        "model_name": str(current_app.config["EMBEDDING_MODEL_NAME"]),
        "device": str(current_app.config["EMBEDDING_DEVICE"]),
        "batch_size": int(current_app.config["EMBEDDING_BATCH_SIZE"]),
        "normalize_embeddings": bool(current_app.config["EMBEDDING_NORMALIZE"]),
        "passage_prefix": (
            str(current_app.config.get("EMBEDDING_PASSAGE_PREFIX", "")) or None
        ),
    }


def _vector_settings() -> tuple[Path, str, bool]:
    return (
        Path(current_app.config["VECTOR_STORE_DIR"]),
        str(current_app.config["CHROMA_COLLECTION_NAME"]),
        bool(current_app.config.get("CHROMA_ANONYMIZED_TELEMETRY", False)),
    )


def _should_auto_index() -> bool:
    raw = (
        request.form.get("auto_index")
        or request.args.get("auto_index")
        or ""
    ).strip().lower()
    if raw in {"1", "true", "yes"}:
        return True
    if raw in {"0", "false", "no"}:
        return False
    return not bool(current_app.config.get("TESTING"))


def _parse_optional_query_int(value: str | None, field: str) -> int | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        parsed = int(str(value).strip())
    except ValueError as exc:
        raise ValidationError(f"{field} must be a positive integer.") from exc
    if parsed <= 0:
        raise ValidationError(f"{field} must be a positive integer.")
    return parsed


@documents_bp.get("/documents/meta")
def get_documents_meta() -> tuple[Response, int]:
    """Return supported document types, formats, statuses, and size limits."""
    options = get_document_metadata_options(
        int(current_app.config["MAX_UPLOAD_SIZE_MB"])
    )
    return jsonify({"status": "success", "data": options}), 200


@documents_bp.get("/documents/chapters")
def get_documents_chapters() -> tuple[Response, int]:
    """List deduplicated chapters identified across processed active documents."""
    class_id = _parse_optional_query_int(request.args.get("class_id"), "class_id")
    subject_id = _parse_optional_query_int(request.args.get("subject_id"), "subject_id")
    curriculum_id = _parse_optional_query_int(request.args.get("curriculum_id"), "curriculum_id")
    include_inactive = (request.args.get("include_inactive") or "").strip().lower() in {"1", "true", "yes"}
    chapters = list_scope_chapters(
        get_db(),
        class_id=class_id,
        subject_id=subject_id,
        curriculum_id=curriculum_id,
        include_inactive=include_inactive,
    )
    return jsonify({"status": "success", "data": chapters, "count": len(chapters)}), 200


@documents_bp.get("/documents/scope-summary")
def get_documents_scope_summary() -> tuple[Response, int]:
    """Return active reusable document readiness, scenario, indexing status, and chapters for a scope."""
    class_id = _parse_optional_query_int(request.args.get("class_id"), "class_id")
    subject_id = _parse_optional_query_int(request.args.get("subject_id"), "subject_id")
    curriculum_id = _parse_optional_query_int(request.args.get("curriculum_id"), "curriculum_id")
    if class_id is None or subject_id is None or curriculum_id is None:
        raise ValidationError(
            "class_id, subject_id, and curriculum_id query parameters are required.",
            details={"scope": "Provide positive integer class_id, subject_id, and curriculum_id."},
        )
    vector_dir, collection_name, telemetry = _vector_settings()
    summary = get_scope_readiness_summary(
        get_db(),
        class_id=class_id,
        subject_id=subject_id,
        curriculum_id=curriculum_id,
        vector_store_dir=vector_dir,
        collection_name=collection_name,
        anonymized_telemetry=telemetry,
    )
    return jsonify({"status": "success", "data": summary}), 200


@documents_bp.get("/documents")
def get_documents() -> tuple[Response, int]:
    """List uploaded documents with optional search and attribute filters."""
    vector_dir, collection_name, telemetry = _vector_settings()
    filters = {
        "search": request.args.get("search"),
        "class_id": request.args.get("class_id"),
        "subject_id": request.args.get("subject_id"),
        "curriculum_id": request.args.get("curriculum_id"),
        "document_type": request.args.get("document_type"),
        "processing_status": request.args.get("processing_status"),
        "is_active": request.args.get("is_active"),
    }
    items = list_documents(
        get_db(),
        filters,
        vector_store_dir=vector_dir,
        collection_name=collection_name,
        anonymized_telemetry=telemetry,
    )
    return jsonify({"status": "success", "data": items}), 200


@documents_bp.post("/documents")
def post_document() -> tuple[Response, int]:
    """Upload a document file, store metadata, extract readable text, and auto-index when enabled."""
    chunk_size, chunk_overlap = _chunk_settings()
    vector_dir, collection_name, telemetry = _vector_settings()
    created = upload_document(
        get_db(),
        request.form.to_dict(),
        request.files.get("file"),
        storage_dir=_storage_dir(),
        max_upload_bytes=_max_upload_bytes(),
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        vector_store_dir=vector_dir,
        collection_name=collection_name,
        anonymized_telemetry=telemetry,
        embedding_settings=_embedding_settings(),
        auto_index=_should_auto_index(),
    )
    return (
        jsonify(
            {
                "status": "success",
                "message": f"Document uploaded with status '{created['processing_status']}'.",
                "data": created,
            }
        ),
        201,
    )


@documents_bp.get("/documents/<int:doc_id>")
def get_document(doc_id: int) -> tuple[Response, int]:
    """Retrieve a single document's metadata and extracted text."""
    vector_dir, collection_name, telemetry = _vector_settings()
    item = get_document_detail(
        get_db(),
        doc_id,
        vector_store_dir=vector_dir,
        collection_name=collection_name,
        anonymized_telemetry=telemetry,
    )
    return jsonify({"status": "success", "data": item}), 200


@documents_bp.put("/documents/<int:doc_id>")
def put_document(doc_id: int) -> tuple[Response, int]:
    """Replace an existing document's file and re-run text extraction."""
    chunk_size, chunk_overlap = _chunk_settings()
    vector_dir, collection_name, telemetry = _vector_settings()
    updated = replace_document(
        get_db(),
        doc_id,
        request.form.to_dict(),
        request.files.get("file"),
        storage_dir=_storage_dir(),
        max_upload_bytes=_max_upload_bytes(),
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        vector_store_dir=vector_dir,
        collection_name=collection_name,
        anonymized_telemetry=telemetry,
        embedding_settings=_embedding_settings(),
    )
    return (
        jsonify(
            {
                "status": "success",
                "message": f"Document replaced with status '{updated['processing_status']}'.",
                "data": updated,
            }
        ),
        200,
    )


@documents_bp.patch("/documents/<int:doc_id>")
def patch_document_metadata(doc_id: int) -> tuple[Response, int]:
    """Update document metadata and synchronize vector roles without file replacement."""
    vector_dir, collection_name, telemetry = _vector_settings()
    if request.is_json:
        payload = request.get_json(silent=True)
    else:
        payload = request.form.to_dict()
    updated = update_document_metadata(
        get_db(),
        doc_id,
        payload if isinstance(payload, dict) else {},
        vector_store_dir=vector_dir,
        collection_name=collection_name,
        anonymized_telemetry=telemetry,
    )
    return (
        jsonify(
            {
                "status": "success",
                "message": "Document metadata updated successfully.",
                "data": updated,
            }
        ),
        200,
    )


@documents_bp.delete("/documents/<int:doc_id>")
def remove_document(doc_id: int) -> tuple[Response, int]:
    """Delete a document record and its managed storage files."""
    vector_dir, collection_name, telemetry = _vector_settings()
    deleted = delete_document(
        get_db(),
        doc_id,
        _storage_dir(),
        vector_store_dir=vector_dir,
        collection_name=collection_name,
        anonymized_telemetry=telemetry,
    )
    return (
        jsonify(
            {
                "status": "success",
                "message": "Document deleted successfully.",
                "data": deleted,
            }
        ),
        200,
    )


@documents_bp.post("/documents/<int:doc_id>/process")
def post_process_document(doc_id: int) -> tuple[Response, int]:
    """Run text extraction and chunking for an existing stored document."""
    chunk_size, chunk_overlap = _chunk_settings()
    vector_dir, collection_name, telemetry = _vector_settings()
    processed = process_document(
        get_db(),
        doc_id,
        _storage_dir(),
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        vector_store_dir=vector_dir,
        collection_name=collection_name,
        anonymized_telemetry=telemetry,
        embedding_settings=_embedding_settings(),
        auto_index=_should_auto_index(),
    )
    return (
        jsonify(
            {
                "status": "success",
                "message": f"Document processed with status '{processed['processing_status']}'.",
                "data": processed,
            }
        ),
        200,
    )


@documents_bp.post("/documents/<int:doc_id>/reprocess")
def post_reprocess_document(doc_id: int) -> tuple[Response, int]:
    """Re-run text extraction and chunking for an existing stored document."""
    chunk_size, chunk_overlap = _chunk_settings()
    vector_dir, collection_name, telemetry = _vector_settings()
    processed = process_document(
        get_db(),
        doc_id,
        _storage_dir(),
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        vector_store_dir=vector_dir,
        collection_name=collection_name,
        anonymized_telemetry=telemetry,
        embedding_settings=_embedding_settings(),
        auto_index=_should_auto_index(),
    )
    return (
        jsonify(
            {
                "status": "success",
                "message": f"Document reprocessed with status '{processed['processing_status']}'.",
                "data": processed,
            }
        ),
        200,
    )


@documents_bp.get("/documents/<int:doc_id>/chunks")
def get_document_chunks(doc_id: int) -> tuple[Response, int]:
    """Return stored text chunks and metadata for a document."""
    chunks = list_document_chunks(get_db(), doc_id)
    return (
        jsonify(
            {
                "status": "success",
                "data": chunks,
                "count": len(chunks),
            }
        ),
        200,
    )


@documents_bp.post("/documents/<int:doc_id>/chunk")
def post_chunk_document(doc_id: int) -> tuple[Response, int]:
    """Generate or regenerate text chunks for a processed document."""
    default_size, default_overlap = _chunk_settings()
    body = request.get_json(silent=True) if request.is_json else {}
    body = body if isinstance(body, dict) else {}

    chunk_size = body.get("chunk_size", default_size)
    chunk_overlap = body.get("chunk_overlap", default_overlap)

    chunks = chunk_and_store_document(
        get_db(),
        doc_id,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
    )
    return (
        jsonify(
            {
                "status": "success",
                "message": f"Generated {len(chunks)} chunks for document {doc_id}.",
                "data": chunks,
                "count": len(chunks),
            }
        ),
        200,
    )


@documents_bp.post("/documents/<int:doc_id>/embeddings")
def post_document_embeddings(doc_id: int) -> tuple[Response, int]:
    """Generate numerical embeddings for a document's Phase 5.1 text chunks."""
    body = request.get_json(silent=True) if request.is_json else {}
    body = body if isinstance(body, dict) else {}
    include_vectors = bool(body.get("include_vectors", True))
    chunk_size, chunk_overlap = _chunk_settings()

    result = embed_document_chunks(
        get_db(),
        doc_id,
        model_name=str(current_app.config["EMBEDDING_MODEL_NAME"]),
        device=str(current_app.config["EMBEDDING_DEVICE"]),
        batch_size=int(current_app.config["EMBEDDING_BATCH_SIZE"]),
        normalize_embeddings=bool(current_app.config["EMBEDDING_NORMALIZE"]),
        passage_prefix=str(current_app.config.get("EMBEDDING_PASSAGE_PREFIX", "")) or None,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
    )

    if not include_vectors:
        for item in result["items"]:
            item.pop("embedding", None)

    return (
        jsonify(
            {
                "status": "success",
                "message": (
                    f"Generated {result['count']} embeddings "
                    f"(dim={result['embedding_dimension']}) for document {doc_id}."
                ),
                "data": result,
            }
        ),
        200,
    )


@documents_bp.get("/documents/<int:doc_id>/index")
def get_document_index_status(doc_id: int) -> tuple[Response, int]:
    """Return ChromaDB indexing status and vector count for a document."""
    vector_dir, collection_name, telemetry = _vector_settings()
    status_info = get_document_indexing_status(
        get_db(),
        doc_id,
        persist_directory=vector_dir,
        collection_name=collection_name,
        anonymized_telemetry=telemetry,
    )
    return jsonify({"status": "success", "data": status_info}), 200


@documents_bp.post("/documents/<int:doc_id>/index")
def post_document_index(doc_id: int) -> tuple[Response, int]:
    """Generate embeddings and persist document chunks + metadata in ChromaDB."""
    chunk_size, chunk_overlap = _chunk_settings()
    vector_dir, collection_name, telemetry = _vector_settings()
    emb_cfg = _embedding_settings()

    result = index_document_vectors(
        get_db(),
        doc_id,
        persist_directory=vector_dir,
        collection_name=collection_name,
        anonymized_telemetry=telemetry,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        **emb_cfg,
    )
    return (
        jsonify(
            {
                "status": "success",
                "message": (
                    f"Indexed {result['vectors_stored']} vectors for document {doc_id} "
                    f"into '{result['collection_name']}'."
                ),
                "data": result,
            }
        ),
        200,
    )
