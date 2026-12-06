"""Persistent ChromaDB vector storage service for Phase 5.3."""

from __future__ import annotations

import gc
import logging
import math
import sqlite3
import threading
from pathlib import Path
from typing import Any, Sequence

from app.services.chunking_service import (
    DEFAULT_CHUNK_OVERLAP,
    DEFAULT_CHUNK_SIZE,
)
from app.services.embedding_service import (
    DEFAULT_EMBEDDING_BATCH_SIZE,
    DEFAULT_EMBEDDING_DEVICE,
    DEFAULT_EMBEDDING_MODEL,
    DEFAULT_EMBEDDING_NORMALIZE,
    embed_document_chunks,
)
from app.services.exceptions import ApiError, NotFoundError, ValidationError

logger = logging.getLogger(__name__)

DEFAULT_COLLECTION_NAME = "examcraft_document_chunks"

_CLIENT_CACHE: dict[Path, Any] = {}
_CLIENT_CACHE_LOCK = threading.Lock()


class VectorStoreError(ApiError):
    """Raised when ChromaDB initialization or vector storage operations fail."""

    status_code = 500
    error = "Vector Store Error"


def get_chroma_client(
    persist_directory: str | Path,
    *,
    anonymized_telemetry: bool = False,
) -> Any:
    """Return a cached PersistentClient for the target vector_store directory."""
    resolved_dir = Path(persist_directory).resolve()

    with _CLIENT_CACHE_LOCK:
        cached = _CLIENT_CACHE.get(resolved_dir)
        if cached is not None:
            return cached

        try:
            resolved_dir.mkdir(parents=True, exist_ok=True)
            import chromadb
            from chromadb.config import Settings

            settings = Settings(anonymized_telemetry=anonymized_telemetry)
            client = chromadb.PersistentClient(
                path=str(resolved_dir),
                settings=settings,
            )
        except Exception as exc:
            logger.exception("Failed to initialize ChromaDB client at %s: %s", resolved_dir, exc)
            raise VectorStoreError(
                f"Failed to initialize ChromaDB persistent storage: {exc}"
            ) from exc

        _CLIENT_CACHE[resolved_dir] = client
        return client


def clear_client_cache() -> None:
    """Close and clear cached ChromaDB clients cleanly (safe for reopen & Windows teardown)."""
    with _CLIENT_CACHE_LOCK:
        for client in _CLIENT_CACHE.values():
            if hasattr(client, "close"):
                try:
                    client.close()
                except Exception:
                    pass
            else:
                system = getattr(client, "_system", None)
                if system is not None and hasattr(system, "stop"):
                    try:
                        system.stop()
                    except Exception:
                        pass
        _CLIENT_CACHE.clear()
    try:
        from chromadb.api.shared_system_client import SharedSystemClient

        SharedSystemClient.clear_system_cache()
    except Exception:
        pass
    gc.collect()


def get_or_create_collection(
    client: Any,
    collection_name: str = DEFAULT_COLLECTION_NAME,
) -> Any:
    """Get or create the dedicated ChromaDB collection using cosine space."""
    cleaned = (collection_name or "").strip()
    if not cleaned:
        raise ValidationError("ChromaDB collection name must not be empty.")
    try:
        return client.get_or_create_collection(
            name=cleaned,
            metadata={"hnsw:space": "cosine"},
        )
    except Exception as exc:
        logger.exception("Failed to open ChromaDB collection '%s': %s", cleaned, exc)
        raise VectorStoreError(
            f"Failed to access ChromaDB collection '{cleaned}': {exc}"
        ) from exc


def _build_chroma_metadata(record: dict[str, Any]) -> dict[str, str | int | float | bool]:
    """Build scalar-only ChromaDB metadata from real chunk/document fields."""
    meta: dict[str, str | int | float | bool] = {}

    for key in (
        "chunk_uid",
        "document_type",
        "document_role",
        "original_filename",
    ):
        val = record.get(key)
        if isinstance(val, str) and val.strip():
            meta[key] = val.strip()

    for int_key in ("document_id", "class_id", "subject_id", "curriculum_id", "chunk_index"):
        val = record.get(int_key)
        if val is not None and not isinstance(val, bool):
            meta[int_key] = int(val)

    extra = record.get("metadata") or {}
    if isinstance(extra, dict):
        for str_key in (
            "class_name",
            "subject_name",
            "curriculum_code",
            "academic_year",
            "edition",
            "file_format",
            "chapter",
            "chapter_number",
            "topic",
        ):
            val = extra.get(str_key)
            if isinstance(val, str) and val.strip():
                meta[str_key] = val.strip()

        page_count = extra.get("page_count")
        if page_count is not None and not isinstance(page_count, bool):
            meta["page_count"] = int(page_count)

    return meta


def _validate_vector(raw_vector: Any, idx: int) -> list[float]:
    """Validate an embedding vector contains finite floats and is non-empty."""
    if raw_vector is None:
        raise ValidationError(f"Record at index {idx} is missing an embedding vector.")
    if hasattr(raw_vector, "tolist"):
        raw_vector = raw_vector.tolist()
    if not isinstance(raw_vector, (list, tuple)) or not raw_vector:
        raise ValidationError(f"Record at index {idx} has an empty or invalid embedding.")
    try:
        vector = [float(v) for v in raw_vector]
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"Record at index {idx} contains non-numeric embedding values.") from exc
    if not all(math.isfinite(v) for v in vector):
        raise ValidationError(f"Record at index {idx} contains non-finite embedding values.")
    return vector


def _get_collection_dimension(collection: Any) -> int | None:
    """Return the embedding dimension of existing records in collection, or None if empty."""
    if collection.count() == 0:
        return None
    sample = collection.get(limit=1, include=["embeddings"])
    embeddings = sample.get("embeddings")
    if embeddings is None or len(embeddings) == 0:
        return None
    return len(embeddings[0])


def upsert_chunk_vectors(
    collection: Any,
    embedded_chunks: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    """Validate and upsert chunk embeddings + metadata into ChromaDB without duplicates."""
    if embedded_chunks is None:
        raise ValidationError("embedded_chunks must be a sequence of records.")

    records = list(embedded_chunks)
    if not records:
        return {"stored_count": 0, "ids": []}

    # Deduplicate by chunk_uid within the same batch (keep last occurrence)
    deduped_by_id: dict[str, dict[str, Any]] = {}
    ordered_ids: list[str] = []

    for idx, rec in enumerate(records):
        if not isinstance(rec, dict):
            raise ValidationError(f"Record at index {idx} must be a dictionary.")

        chunk_uid = str(rec.get("chunk_uid") or "").strip()
        if not chunk_uid:
            doc_id = rec.get("document_id")
            chunk_idx = rec.get("chunk_index")
            if doc_id is not None and chunk_idx is not None:
                chunk_uid = f"doc_{doc_id}_chunk_{chunk_idx}"
            else:
                raise ValidationError(f"Record at index {idx} is missing chunk_uid.")

        text = rec.get("chunk_text")
        if not isinstance(text, str) or not text.strip():
            raise ValidationError(f"Record '{chunk_uid}' has empty chunk_text.")

        vector = _validate_vector(rec.get("embedding"), idx)
        normalized_rec = dict(rec)
        normalized_rec["chunk_uid"] = chunk_uid
        normalized_rec["chunk_text"] = text
        normalized_rec["embedding"] = vector

        if chunk_uid not in deduped_by_id:
            ordered_ids.append(chunk_uid)
        deduped_by_id[chunk_uid] = normalized_rec

    batch_records = [deduped_by_id[cid] for cid in ordered_ids]
    expected_dim = len(batch_records[0]["embedding"])
    for rec in batch_records:
        if len(rec["embedding"]) != expected_dim:
            raise ValidationError(
                "All embeddings in a batch must share the same vector dimension."
            )

    existing_dim = _get_collection_dimension(collection)
    if existing_dim is not None and existing_dim != expected_dim:
        raise ValidationError(
            f"Embedding dimension mismatch: collection expects {existing_dim}, got {expected_dim}."
        )

    ids = [rec["chunk_uid"] for rec in batch_records]
    embeddings = [rec["embedding"] for rec in batch_records]
    documents = [rec["chunk_text"] for rec in batch_records]
    metadatas = [_build_chroma_metadata(rec) for rec in batch_records]

    try:
        collection.upsert(
            ids=ids,
            embeddings=embeddings,
            documents=documents,
            metadatas=metadatas,
        )
    except Exception as exc:
        logger.exception("ChromaDB upsert failed: %s", exc)
        raise VectorStoreError(f"Failed to upsert vectors into ChromaDB: {exc}") from exc

    return {"stored_count": len(ids), "ids": ids}


def get_document_vectors(
    collection: Any,
    doc_id: int,
    *,
    include_embeddings: bool = False,
) -> dict[str, Any]:
    """Retrieve stored ChromaDB records for a specific document ID."""
    includes = ["documents", "metadatas"]
    if include_embeddings:
        includes.append("embeddings")

    res = collection.get(where={"document_id": int(doc_id)}, include=includes)
    ids = res.get("ids") or []
    docs = res.get("documents") or []
    metas = res.get("metadatas") or []
    embs = res.get("embeddings") if include_embeddings else None

    items: list[dict[str, Any]] = []
    for idx, cid in enumerate(ids):
        item: dict[str, Any] = {
            "chunk_uid": cid,
            "chunk_text": docs[idx] if idx < len(docs) else "",
            "metadata": metas[idx] if idx < len(metas) else {},
        }
        if include_embeddings and embs is not None and idx < len(embs):
            vec = embs[idx]
            item["embedding"] = vec.tolist() if hasattr(vec, "tolist") else list(vec)
        items.append(item)

    items.sort(key=lambda x: int(x["metadata"].get("chunk_index", 0)))
    return {"document_id": int(doc_id), "count": len(items), "items": items}


def delete_document_vectors(collection: Any, doc_id: int) -> int:
    """Delete all vectors belonging to doc_id from the ChromaDB collection."""
    existing = collection.get(where={"document_id": int(doc_id)}, include=[])
    ids = existing.get("ids") or []
    if not ids:
        return 0
    try:
        collection.delete(ids=ids)
    except Exception as exc:
        logger.exception("Failed deleting vectors for document id=%s: %s", doc_id, exc)
        raise VectorStoreError(
            f"Failed to delete vectors for document {doc_id}: {exc}"
        ) from exc
    return len(ids)


def has_document_vectors(
    persist_directory: str | Path,
    collection_name: str,
    doc_id: int,
    *,
    anonymized_telemetry: bool = False,
) -> bool:
    """Check whether doc_id currently has any vectors indexed in ChromaDB."""
    resolved_dir = Path(persist_directory)
    if not resolved_dir.exists():
        return False
    client = get_chroma_client(
        resolved_dir, anonymized_telemetry=anonymized_telemetry
    )
    collection = get_or_create_collection(client, collection_name)
    existing = collection.get(where={"document_id": int(doc_id)}, include=[])
    return len(existing.get("ids") or []) > 0


def get_indexed_vector_counts_by_document(
    persist_directory: str | Path | None,
    collection_name: str,
    doc_ids: Sequence[int] | None = None,
    *,
    anonymized_telemetry: bool = False,
) -> dict[int, int]:
    """Return {document_id: vector_count} for documents currently stored in ChromaDB."""
    if not persist_directory:
        return {}
    resolved_dir = Path(persist_directory)
    if not resolved_dir.exists():
        return {}
    client = get_chroma_client(
        resolved_dir, anonymized_telemetry=anonymized_telemetry
    )
    collection = get_or_create_collection(
        client, collection_name or DEFAULT_COLLECTION_NAME
    )
    if collection.count() == 0:
        return {}

    where_clause: dict[str, Any] | None = None
    if doc_ids is not None:
        id_list = [int(d) for d in doc_ids]
        if not id_list:
            return {}
        where_clause = (
            {"document_id": id_list[0]}
            if len(id_list) == 1
            else {"document_id": {"$in": id_list}}
        )

    existing = collection.get(where=where_clause, include=["metadatas"])
    counts: dict[int, int] = {}
    for meta in existing.get("metadatas") or []:
        if not isinstance(meta, dict):
            continue
        did = meta.get("document_id")
        if did is not None and not isinstance(did, bool):
            key = int(did)
            counts[key] = counts.get(key, 0) + 1
    return counts


def remove_document_vectors_if_present(
    persist_directory: str | Path | None,
    collection_name: str | None,
    doc_id: int,
    *,
    anonymized_telemetry: bool = False,
) -> int:
    """Safely remove stored vectors for doc_id when vector store is configured."""
    if not persist_directory:
        return 0
    resolved_dir = Path(persist_directory)
    if not resolved_dir.exists():
        return 0
    client = get_chroma_client(
        resolved_dir, anonymized_telemetry=anonymized_telemetry
    )
    collection = get_or_create_collection(
        client, collection_name or DEFAULT_COLLECTION_NAME
    )
    return delete_document_vectors(collection, doc_id)


def sync_document_vector_metadata(
    conn: sqlite3.Connection,
    doc_id: int,
    *,
    persist_directory: str | Path | None,
    collection_name: str = DEFAULT_COLLECTION_NAME,
    anonymized_telemetry: bool = False,
) -> int:
    """Update ChromaDB vector metadata in-place when document type/scope changes without re-embedding."""
    if not persist_directory:
        return 0
    resolved_dir = Path(persist_directory)
    if not resolved_dir.exists():
        return 0

    row = conn.execute(
        """
        SELECT
            d.id,
            d.original_filename,
            d.class_id,
            c.name AS class_name,
            d.subject_id,
            s.name AS subject_name,
            d.curriculum_id,
            cur.short_code AS curriculum_code,
            d.document_type,
            COALESCE(dc.document_role, 'supplementary') AS document_role,
            d.academic_year,
            d.edition,
            COALESCE(d.is_active, 1) AS is_active
        FROM documents AS d
        INNER JOIN classes AS c ON c.id = d.class_id
        INNER JOIN subjects AS s ON s.id = d.subject_id
        INNER JOIN curricula AS cur ON cur.id = d.curriculum_id
        LEFT JOIN document_contents AS dc ON dc.document_id = d.id
        WHERE d.id = ?;
        """,
        (doc_id,),
    ).fetchone()
    if row is None:
        return 0

    client = get_chroma_client(
        resolved_dir, anonymized_telemetry=anonymized_telemetry
    )
    collection = get_or_create_collection(client, collection_name or DEFAULT_COLLECTION_NAME)
    existing = collection.get(where={"document_id": int(doc_id)}, include=["metadatas"])
    ids = existing.get("ids") or []
    old_metas = existing.get("metadatas") or []
    if not ids:
        return 0

    updated_metas: list[dict[str, Any]] = []
    for idx in range(len(ids)):
        prev = dict(old_metas[idx]) if idx < len(old_metas) and isinstance(old_metas[idx], dict) else {}
        prev.update(
            {
                "document_id": int(row["id"]),
                "original_filename": row["original_filename"],
                "class_id": int(row["class_id"]),
                "class_name": row["class_name"],
                "subject_id": int(row["subject_id"]),
                "subject_name": row["subject_name"],
                "curriculum_id": int(row["curriculum_id"]),
                "curriculum_code": row["curriculum_code"],
                "document_type": row["document_type"],
                "document_role": row["document_role"],
                "academic_year": row["academic_year"] or "",
                "edition": row["edition"] or "",
                "is_active": int(row["is_active"]),
            }
        )
        updated_metas.append(prev)

    collection.update(ids=ids, metadatas=updated_metas)
    logger.info(
        "Synchronized %s vector metadata entries for document id=%s (type=%s, role=%s)",
        len(ids),
        doc_id,
        row["document_type"],
        row["document_role"],
    )
    return len(ids)


def get_document_indexing_status(
    conn: sqlite3.Connection,
    doc_id: int,
    *,
    persist_directory: str | Path,
    collection_name: str = DEFAULT_COLLECTION_NAME,
    anonymized_telemetry: bool = False,
) -> dict[str, Any]:
    """Return vector indexing status and counts for a document without raw vectors."""
    row = conn.execute(
        "SELECT id, original_filename, processing_status FROM documents WHERE id = ?;",
        (doc_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"Document with id {doc_id} was not found.")

    client = get_chroma_client(
        persist_directory, anonymized_telemetry=anonymized_telemetry
    )
    collection = get_or_create_collection(client, collection_name)
    stored = get_document_vectors(collection, doc_id, include_embeddings=False)
    roles = sorted(
        {
            str(item["metadata"].get("document_role"))
            for item in stored["items"]
            if item["metadata"].get("document_role")
        }
    )
    return {
        "document_id": int(row["id"]),
        "original_filename": row["original_filename"],
        "processing_status": row["processing_status"],
        "collection_name": collection_name,
        "vectors_count": stored["count"],
        "document_roles": roles,
        "indexing_status": "Indexed" if stored["count"] > 0 else "Not Indexed",
    }


def index_document_vectors(
    conn: sqlite3.Connection,
    doc_id: int,
    *,
    persist_directory: str | Path,
    collection_name: str = DEFAULT_COLLECTION_NAME,
    anonymized_telemetry: bool = False,
    model_name: str = DEFAULT_EMBEDDING_MODEL,
    device: str = DEFAULT_EMBEDDING_DEVICE,
    batch_size: int = DEFAULT_EMBEDDING_BATCH_SIZE,
    normalize_embeddings: bool = DEFAULT_EMBEDDING_NORMALIZE,
    passage_prefix: str | None = None,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
    model_instance: Any = None,
    model_loader: Any = None,
) -> dict[str, Any]:
    """Generate embeddings for a document's chunks and persist them into ChromaDB."""
    doc_meta_row = conn.execute(
        "SELECT original_filename FROM documents WHERE id = ?;",
        (doc_id,),
    ).fetchone()
    if doc_meta_row is None:
        raise NotFoundError(f"Document with id {doc_id} was not found.")

    embedded_result = embed_document_chunks(
        conn,
        doc_id,
        model_name=model_name,
        device=device,
        batch_size=batch_size,
        normalize_embeddings=normalize_embeddings,
        passage_prefix=passage_prefix,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        model_instance=model_instance,
        model_loader=model_loader,
    )

    items = embedded_result["items"]
    client = get_chroma_client(
        persist_directory, anonymized_telemetry=anonymized_telemetry
    )
    collection = get_or_create_collection(client, collection_name)

    existing = collection.get(where={"document_id": int(doc_id)}, include=[])
    existing_ids = set(existing.get("ids") or [])

    upsert_res = upsert_chunk_vectors(collection, items)
    new_ids = set(upsert_res["ids"])
    stale_ids = sorted(existing_ids - new_ids)
    if stale_ids:
        collection.delete(ids=stale_ids)

    logger.info(
        "Indexed document id=%s into collection='%s' (vectors_stored=%s, stale_removed=%s)",
        doc_id,
        collection_name,
        upsert_res["stored_count"],
        len(stale_ids),
    )

    return {
        "document_id": int(doc_id),
        "original_filename": doc_meta_row["original_filename"],
        "document_type": embedded_result["document_type"],
        "document_role": embedded_result["document_role"],
        "collection_name": collection_name,
        "model_name": embedded_result["model_name"],
        "embedding_dimension": embedded_result["embedding_dimension"],
        "chunks_processed": embedded_result["count"],
        "vectors_stored": upsert_res["stored_count"],
        "stale_vectors_removed": len(stale_ids),
        "indexing_status": "Indexed",
    }
