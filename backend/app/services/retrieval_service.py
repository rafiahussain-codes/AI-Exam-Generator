"""Semantic search and metadata-filtered retrieval service for Phase 5.5."""

from __future__ import annotations

import logging
import math
import sqlite3
from pathlib import Path
from typing import Any

from app.services.class_service import record_exists
from app.services.document_service import DOCUMENT_ROLE_MAP, DOCUMENT_TYPES
from app.services.embedding_service import (
    DEFAULT_EMBEDDING_BATCH_SIZE,
    DEFAULT_EMBEDDING_DEVICE,
    DEFAULT_EMBEDDING_MODEL,
    DEFAULT_EMBEDDING_NORMALIZE,
    generate_embeddings,
)
from app.services.exceptions import ValidationError
from app.services.vector_store_service import (
    DEFAULT_COLLECTION_NAME,
    VectorStoreError,
    get_chroma_client,
    get_or_create_collection,
)

logger = logging.getLogger(__name__)

DEFAULT_TOP_K = 5
MAX_TOP_K = 25
MAX_QUERY_LENGTH = 1000
ALLOWED_DOCUMENT_ROLES: tuple[str, ...] = tuple(dict.fromkeys(DOCUMENT_ROLE_MAP.values()))


def cosine_distance_to_similarity(distance: float) -> float:
    """Convert ChromaDB cosine distance (1 - cos_sim) into cosine similarity."""
    return round(1.0 - float(distance), 4)


def _parse_optional_positive_int(
    value: Any,
    field: str,
    errors: dict[str, str],
) -> int | None:
    """Parse an optional positive integer filter parameter."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        errors[field] = f"{field} must be a positive integer."
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        errors[field] = f"{field} must be a positive integer."
        return None
    if isinstance(value, float) and not value.is_integer():
        errors[field] = f"{field} must be a whole integer."
        return None
    if parsed <= 0:
        errors[field] = f"{field} must be greater than 0."
        return None
    return parsed


def validate_search_request(
    conn: sqlite3.Connection | None,
    payload: Any,
    *,
    default_top_k: int = DEFAULT_TOP_K,
    max_top_k: int = MAX_TOP_K,
    max_query_length: int = MAX_QUERY_LENGTH,
    default_max_distance: float | None = None,
) -> dict[str, Any]:
    """Validate incoming semantic search query, top_k, threshold, and metadata filters."""
    if not isinstance(payload, dict):
        raise ValidationError("Request body must be a JSON object.")

    errors: dict[str, str] = {}

    raw_query = payload.get("query")
    if not isinstance(raw_query, str) or not raw_query.strip():
        errors["query"] = "query is required and must be a non-empty string."
        query = ""
    else:
        query = raw_query.strip()
        if len(query) > max_query_length:
            errors["query"] = (
                f"query must be at most {max_query_length} characters."
            )

    raw_top_k = payload.get("top_k", default_top_k)
    if raw_top_k is None or raw_top_k == "":
        top_k = default_top_k
    elif isinstance(raw_top_k, bool):
        errors["top_k"] = f"top_k must be an integer between 1 and {max_top_k}."
        top_k = default_top_k
    else:
        try:
            top_k = int(raw_top_k)
            if isinstance(raw_top_k, float) and not raw_top_k.is_integer():
                raise ValueError
            if top_k < 1 or top_k > max_top_k:
                errors["top_k"] = (
                    f"top_k must be between 1 and {max_top_k}."
                )
        except (TypeError, ValueError):
            errors["top_k"] = f"top_k must be an integer between 1 and {max_top_k}."
            top_k = default_top_k

    has_max_dist = "max_distance" in payload
    raw_max_dist = payload.get("max_distance")
    max_distance: float | None = None if has_max_dist else default_max_distance
    if raw_max_dist is not None and raw_max_dist != "":
        if isinstance(raw_max_dist, bool):
            errors["max_distance"] = "max_distance must be a number between 0.0 and 2.0."
        else:
            try:
                parsed_dist = float(raw_max_dist)
                if not math.isfinite(parsed_dist) or parsed_dist < 0.0 or parsed_dist > 2.0:
                    errors["max_distance"] = (
                        "max_distance must be between 0.0 and 2.0."
                    )
                else:
                    max_distance = parsed_dist
            except (TypeError, ValueError):
                errors["max_distance"] = (
                    "max_distance must be a number between 0.0 and 2.0."
                )
    elif (
        not has_max_dist
        and max_distance is not None
        and (
            not isinstance(max_distance, (int, float))
            or isinstance(max_distance, bool)
            or not math.isfinite(float(max_distance))
            or float(max_distance) < 0.0
            or float(max_distance) > 2.0
        )
    ):
        errors["max_distance"] = "Configured default_max_distance must be between 0.0 and 2.0."

    filters: dict[str, Any] = {}
    class_id = _parse_optional_positive_int(payload.get("class_id"), "class_id", errors)
    subject_id = _parse_optional_positive_int(payload.get("subject_id"), "subject_id", errors)
    curriculum_id = _parse_optional_positive_int(
        payload.get("curriculum_id"), "curriculum_id", errors
    )
    document_id = _parse_optional_positive_int(
        payload.get("document_id"), "document_id", errors
    )

    if conn is not None:
        if class_id is not None and not record_exists(conn, "classes", class_id):
            errors["class_id"] = "Selected class_id does not exist."
        if subject_id is not None and not record_exists(conn, "subjects", subject_id):
            errors["subject_id"] = "Selected subject_id does not exist."
        if curriculum_id is not None and not record_exists(conn, "curricula", curriculum_id):
            errors["curriculum_id"] = "Selected curriculum_id does not exist."

    if class_id is not None:
        filters["class_id"] = class_id
    if subject_id is not None:
        filters["subject_id"] = subject_id
    if curriculum_id is not None:
        filters["curriculum_id"] = curriculum_id
    if document_id is not None:
        filters["document_id"] = document_id

    raw_doc_type = payload.get("document_type")
    if raw_doc_type is not None and str(raw_doc_type).strip() != "":
        doc_type = str(raw_doc_type).strip()
        if doc_type not in DOCUMENT_TYPES:
            errors["document_type"] = (
                f"document_type must be one of: {', '.join(DOCUMENT_TYPES)}."
            )
        else:
            filters["document_type"] = doc_type

    raw_role = payload.get("document_role")
    if raw_role is not None and str(raw_role).strip() != "":
        doc_role = str(raw_role).strip()
        if doc_role not in ALLOWED_DOCUMENT_ROLES:
            errors["document_role"] = (
                f"document_role must be one of: {', '.join(ALLOWED_DOCUMENT_ROLES)}."
            )
        else:
            filters["document_role"] = doc_role

    raw_doc_ids = payload.get("document_ids")
    if raw_doc_ids is not None:
        if not isinstance(raw_doc_ids, list):
            errors["document_ids"] = "document_ids must be a list of positive integers."
        else:
            parsed_doc_ids: list[int] = []
            for d_idx, raw_did in enumerate(raw_doc_ids):
                parsed_did = _parse_optional_positive_int(
                    raw_did, f"document_ids[{d_idx}]", errors
                )
                if parsed_did is not None:
                    parsed_doc_ids.append(parsed_did)
            if parsed_doc_ids:
                filters["document_ids"] = list(dict.fromkeys(parsed_doc_ids))

    raw_chapters = payload.get("chapters")
    if raw_chapters is not None:
        if not isinstance(raw_chapters, list):
            errors["chapters"] = "chapters must be a list of strings."
        else:
            cleaned_chaps: list[str] = []
            for item in raw_chapters[:50]:
                c = str(item).strip()
                if c:
                    if len(c) > 200:
                        errors["chapters"] = "Each chapter filter must be at most 200 characters."
                        break
                    cleaned_chaps.append(c)
            if cleaned_chaps and "chapters" not in errors:
                filters["chapters"] = list(dict.fromkeys(cleaned_chaps))

    for opt_text_field in ("chapter", "topic"):
        raw_val = payload.get(opt_text_field)
        if raw_val is not None and str(raw_val).strip() != "":
            cleaned = str(raw_val).strip()
            if len(cleaned) > 200:
                errors[opt_text_field] = (
                    f"{opt_text_field} must be at most 200 characters."
                )
            else:
                filters[opt_text_field] = cleaned

    if errors:
        raise ValidationError(
            "Invalid semantic search request.",
            details=errors,
        )

    return {
        "query": query,
        "top_k": top_k,
        "max_distance": max_distance,
        "filters": filters,
    }


def build_chroma_where_filter(filters: dict[str, Any]) -> dict[str, Any] | None:
    """Build a ChromaDB `where` clause supporting single, multi-field, and $in filters."""
    if not filters:
        return None
    clauses: list[dict[str, Any]] = []
    for key, value in filters.items():
        if key == "chapters" and isinstance(value, list):
            if len(value) == 1:
                clauses.append({"chapter": value[0]})
            elif len(value) > 1:
                clauses.append({"chapter": {"$in": value}})
        elif key == "document_ids" and isinstance(value, list):
            if len(value) == 1:
                clauses.append({"document_id": value[0]})
            elif len(value) > 1:
                clauses.append({"document_id": {"$in": value}})
        else:
            clauses.append({key: value})
    if not clauses:
        return None
    if len(clauses) == 1:
        return clauses[0]
    return {"$and": clauses}


def _format_search_result(
    chunk_id: str,
    document_text: str,
    metadata: dict[str, Any],
    distance: float,
) -> dict[str, Any]:
    """Normalize a ChromaDB hit into a consistent source-attributed retrieval result."""
    dist_rounded = round(float(distance), 4)
    similarity = cosine_distance_to_similarity(float(distance))

    return {
        "chunk_id": metadata.get("chunk_uid") or chunk_id,
        "document_id": metadata.get("document_id"),
        "chunk_index": metadata.get("chunk_index"),
        "content": document_text,
        "cosine_distance": dist_rounded,
        "cosine_similarity": similarity,
        "source": {
            "filename": metadata.get("original_filename"),
            "class_id": metadata.get("class_id"),
            "class_name": metadata.get("class_name"),
            "subject_id": metadata.get("subject_id"),
            "subject_name": metadata.get("subject_name"),
            "curriculum_id": metadata.get("curriculum_id"),
            "curriculum_code": metadata.get("curriculum_code"),
            "document_type": metadata.get("document_type"),
            "document_role": metadata.get("document_role"),
            "academic_year": metadata.get("academic_year"),
            "edition": metadata.get("edition"),
            "chapter": metadata.get("chapter"),
            "topic": metadata.get("topic"),
        },
    }


def get_retrieval_status(
    *,
    persist_directory: str | Path,
    collection_name: str = DEFAULT_COLLECTION_NAME,
    anonymized_telemetry: bool = False,
    default_top_k: int = DEFAULT_TOP_K,
    max_top_k: int = MAX_TOP_K,
    default_max_distance: float | None = None,
    model_name: str = DEFAULT_EMBEDDING_MODEL,
) -> dict[str, Any]:
    """Return vector collection readiness metadata for retrieval without raw vectors."""
    client = get_chroma_client(
        persist_directory, anonymized_telemetry=anonymized_telemetry
    )
    collection = get_or_create_collection(client, collection_name)
    total_vectors = int(collection.count())

    roles_present: list[str] = []
    if total_vectors > 0:
        sample = collection.get(include=["metadatas"])
        roles_present = sorted(
            {
                str(meta.get("document_role"))
                for meta in (sample.get("metadatas") or [])
                if isinstance(meta, dict) and meta.get("document_role")
            }
        )

    return {
        "collection_name": collection_name,
        "total_vectors": total_vectors,
        "distance_metric": "cosine",
        "similarity_formula": "1 - cosine_distance",
        "embedding_model": model_name,
        "default_top_k": default_top_k,
        "max_top_k": max_top_k,
        "default_max_distance": default_max_distance,
        "available_roles": roles_present,
        "supported_roles": list(ALLOWED_DOCUMENT_ROLES),
    }


def search_documents(
    conn: sqlite3.Connection | None,
    payload: Any,
    *,
    persist_directory: str | Path | None = None,
    collection_name: str = DEFAULT_COLLECTION_NAME,
    anonymized_telemetry: bool = False,
    model_name: str = DEFAULT_EMBEDDING_MODEL,
    device: str = DEFAULT_EMBEDDING_DEVICE,
    batch_size: int = DEFAULT_EMBEDDING_BATCH_SIZE,
    normalize_embeddings: bool = DEFAULT_EMBEDDING_NORMALIZE,
    query_prefix: str | None = None,
    default_top_k: int = DEFAULT_TOP_K,
    max_top_k: int = MAX_TOP_K,
    max_query_length: int = MAX_QUERY_LENGTH,
    default_max_distance: float | None = None,
    collection_override: Any = None,
    model_instance: Any = None,
    model_loader: Any = None,
) -> dict[str, Any]:
    """Execute semantic search against existing ChromaDB vectors with metadata filtering."""
    validated = validate_search_request(
        conn,
        payload,
        default_top_k=default_top_k,
        max_top_k=max_top_k,
        max_query_length=max_query_length,
        default_max_distance=default_max_distance,
    )
    query: str = validated["query"]
    top_k: int = validated["top_k"]
    max_distance: float | None = validated["max_distance"]
    filters: dict[str, Any] = validated["filters"]
    where_filter = build_chroma_where_filter(filters)

    if collection_override is not None:
        collection = collection_override
    else:
        if not persist_directory:
            raise VectorStoreError("Vector store directory is not configured.")
        client = get_chroma_client(
            persist_directory, anonymized_telemetry=anonymized_telemetry
        )
        collection = get_or_create_collection(client, collection_name)

    def _empty_response() -> dict[str, Any]:
        return {
            "query": query,
            "filters_applied": filters,
            "top_k": top_k,
            "max_distance": max_distance,
            "distance_metric": "cosine",
            "similarity_formula": "1 - cosine_distance",
            "results_count": 0,
            "results": [],
        }

    total_count = int(collection.count())
    if total_count == 0:
        return _empty_response()

    if where_filter is not None:
        try:
            matching = collection.get(where=where_filter, include=[])
        except Exception as exc:
            logger.exception("ChromaDB filter check failed: %s", exc)
            raise VectorStoreError(
                "Failed to evaluate metadata filters in vector store."
            ) from exc
        matched_count = len(matching.get("ids") or [])
        if matched_count == 0:
            return _empty_response()
        effective_top_k = min(top_k, matched_count)
    else:
        effective_top_k = min(top_k, total_count)

    query_vector = generate_embeddings(
        [query],
        model_name=model_name,
        device=device,
        batch_size=batch_size,
        normalize_embeddings=normalize_embeddings,
        is_query=True,
        query_prefix=query_prefix,
        model_instance=model_instance,
        model_loader=model_loader,
    )[0]

    try:
        raw_results = collection.query(
            query_embeddings=[query_vector],
            n_results=effective_top_k,
            where=where_filter,
            include=["documents", "metadatas", "distances"],
        )
    except Exception as exc:
        logger.exception("ChromaDB semantic search failed: %s", exc)
        raise VectorStoreError(
            "Semantic search query failed against vector store."
        ) from exc

    ids_batch = (raw_results.get("ids") or [[]])[0]
    docs_batch = (raw_results.get("documents") or [[]])[0]
    metas_batch = (raw_results.get("metadatas") or [[]])[0]
    dists_batch = (raw_results.get("distances") or [[]])[0]

    formatted: list[dict[str, Any]] = []
    for idx, chunk_id in enumerate(ids_batch):
        distance = float(dists_batch[idx]) if idx < len(dists_batch) else 1.0
        if max_distance is not None and distance > max_distance:
            continue
        doc_text = docs_batch[idx] if idx < len(docs_batch) else ""
        meta = metas_batch[idx] if idx < len(metas_batch) and isinstance(metas_batch[idx], dict) else {}
        formatted.append(_format_search_result(chunk_id, doc_text, meta, distance))

    formatted.sort(key=lambda item: item["cosine_distance"])

    return {
        "query": query,
        "filters_applied": filters,
        "top_k": top_k,
        "max_distance": max_distance,
        "distance_metric": "cosine",
        "similarity_formula": "1 - cosine_distance",
        "results_count": len(formatted),
        "results": formatted,
    }
