"""Configurable local embedding generation service for Phase 5.2."""

from __future__ import annotations

import logging
import math
import sqlite3
import threading
from typing import Any, Callable, Sequence

from app.services.chunking_service import (
    DEFAULT_CHUNK_OVERLAP,
    DEFAULT_CHUNK_SIZE,
    chunk_and_store_document,
    list_document_chunks,
)
from app.services.exceptions import ApiError, ValidationError

logger = logging.getLogger(__name__)

DEFAULT_EMBEDDING_MODEL = "intfloat/multilingual-e5-small"
DEFAULT_EMBEDDING_DEVICE = "cpu"
DEFAULT_EMBEDDING_BATCH_SIZE = 32
DEFAULT_EMBEDDING_NORMALIZE = True

_MODEL_CACHE: dict[tuple[str, str], Any] = {}
_MODEL_CACHE_LOCK = threading.Lock()


class EmbeddingError(ApiError):
    """Raised when loading the embedding model or encoding text fails."""

    status_code = 500
    error = "Embedding Error"


def resolve_device(device: str | None) -> str:
    """Resolve configured embedding device ('cpu', 'cuda', or 'auto')."""
    raw = (device or DEFAULT_EMBEDDING_DEVICE).strip().lower()
    if raw not in {"cpu", "cuda", "auto"}:
        raise ValidationError(
            "EMBEDDING_DEVICE must be one of: 'cpu', 'cuda', or 'auto'."
        )

    if raw == "cpu":
        return "cpu"

    try:
        import torch

        cuda_available = bool(torch.cuda.is_available())
    except Exception:
        cuda_available = False

    if raw == "auto":
        return "cuda" if cuda_available else "cpu"

    if not cuda_available:
        raise EmbeddingError(
            "CUDA device requested for embeddings, but no CUDA GPU is available."
        )
    return "cuda"


def _resolve_prefixes(
    model_name: str,
    passage_prefix: str | None = None,
    query_prefix: str | None = None,
) -> tuple[str, str]:
    """Return passage and query prefixes, applying E5 prefixes automatically when unset."""
    is_e5 = "e5" in model_name.lower()
    p_prefix = passage_prefix if passage_prefix else ("passage: " if is_e5 else "")
    q_prefix = query_prefix if query_prefix else ("query: " if is_e5 else "")
    return p_prefix, q_prefix


def _default_model_loader(model_name: str, device: str) -> Any:
    """Load a SentenceTransformer model, preferring the local cache to avoid slow hub checks."""
    from sentence_transformers import SentenceTransformer

    try:
        return SentenceTransformer(model_name, device=device, local_files_only=True)
    except Exception:
        return SentenceTransformer(model_name, device=device)


def get_embedding_model(
    model_name: str = DEFAULT_EMBEDDING_MODEL,
    device: str = DEFAULT_EMBEDDING_DEVICE,
    *,
    model_loader: Callable[[str, str], Any] | None = None,
) -> Any:
    """Load and cache the SentenceTransformer model instance efficiently."""
    cleaned_name = (model_name or "").strip()
    if not cleaned_name:
        raise ValidationError("Embedding model name must not be empty.")

    resolved_device = resolve_device(device)
    if model_loader is not None:
        try:
            return model_loader(cleaned_name, resolved_device)
        except EmbeddingError:
            raise
        except Exception as exc:
            logger.exception("Custom embedding model loader failed: %s", exc)
            raise EmbeddingError(
                f"Failed to load embedding model '{cleaned_name}'."
            ) from exc

    cache_key = (cleaned_name, resolved_device)
    with _MODEL_CACHE_LOCK:
        cached = _MODEL_CACHE.get(cache_key)
        if cached is not None:
            return cached

        logger.info(
            "Loading embedding model '%s' on device='%s'",
            cleaned_name,
            resolved_device,
        )
        try:
            model = _default_model_loader(cleaned_name, resolved_device)
        except Exception as exc:
            logger.exception(
                "Failed to load embedding model '%s' on '%s': %s",
                cleaned_name,
                resolved_device,
                exc,
            )
            raise EmbeddingError(
                f"Failed to load embedding model '{cleaned_name}': {exc}"
            ) from exc

        _MODEL_CACHE[cache_key] = model
        return model


def clear_model_cache() -> None:
    """Clear the cached embedding models (primarily for testing)."""
    with _MODEL_CACHE_LOCK:
        _MODEL_CACHE.clear()


def prewarm_embedding_model_async(
    model_name: str = DEFAULT_EMBEDDING_MODEL,
    device: str = DEFAULT_EMBEDDING_DEVICE,
) -> threading.Thread | None:
    """Warm up the configured embedding model in a background thread to avoid cold first-request timeouts."""
    cleaned_name = (model_name or "").strip()
    if not cleaned_name:
        return None

    def _runner() -> None:
        import time

        t0 = time.perf_counter()
        try:
            get_embedding_model(cleaned_name, device)
            logger.info(
                "Pre-warmed embedding model '%s' on device='%s' in %.2fs",
                cleaned_name,
                device,
                time.perf_counter() - t0,
            )
        except Exception as exc:
            logger.warning("Background embedding pre-warm failed (non-fatal): %s", exc)

    thread = threading.Thread(
        target=_runner,
        name="examcraft-emb-prewarm",
        daemon=True,
    )
    thread.start()
    return thread


def _validate_batch_size(batch_size: Any) -> int:
    """Validate embedding batch_size is a positive integer."""
    if isinstance(batch_size, bool):
        raise ValidationError("batch_size must be a positive integer.")
    try:
        parsed = int(batch_size)
    except (TypeError, ValueError) as exc:
        raise ValidationError("batch_size must be a positive integer.") from exc
    if parsed <= 0:
        raise ValidationError("batch_size must be greater than 0.")
    return parsed


def _to_validated_vector(raw_vector: Any) -> list[float]:
    """Convert numpy/tensor/sequence output to a validated finite float list."""
    if hasattr(raw_vector, "tolist"):
        raw_vector = raw_vector.tolist()
    vector = [float(val) for val in raw_vector]
    if not vector:
        raise EmbeddingError("Embedding model returned an empty vector.")
    if not all(math.isfinite(val) for val in vector):
        raise EmbeddingError("Embedding model returned non-finite numerical values.")
    return vector


def generate_embeddings(
    texts: Sequence[str],
    *,
    model_name: str = DEFAULT_EMBEDDING_MODEL,
    device: str = DEFAULT_EMBEDDING_DEVICE,
    batch_size: int = DEFAULT_EMBEDDING_BATCH_SIZE,
    normalize_embeddings: bool = DEFAULT_EMBEDDING_NORMALIZE,
    is_query: bool = False,
    passage_prefix: str | None = None,
    query_prefix: str | None = None,
    model_instance: Any = None,
    model_loader: Callable[[str, str], Any] | None = None,
) -> list[list[float]]:
    """Generate numerical embeddings for a batch of text strings."""
    if texts is None or isinstance(texts, (str, bytes)):
        raise ValidationError("texts must be a sequence of non-empty strings.")

    text_list = list(texts)
    if not text_list:
        return []

    validated_batch_size = _validate_batch_size(batch_size)
    p_prefix, q_prefix = _resolve_prefixes(model_name, passage_prefix, query_prefix)
    active_prefix = q_prefix if is_query else p_prefix

    prepared_texts: list[str] = []
    for idx, item in enumerate(text_list):
        if not isinstance(item, str) or not item.strip():
            raise ValidationError(
                f"Text item at index {idx} must be a non-empty string."
            )
        prepared_texts.append(f"{active_prefix}{item.strip()}")

    # Deduplicate identical strings within the same batch to avoid redundant encoding
    unique_texts: list[str] = []
    text_to_unique_idx: dict[str, int] = {}
    mapping: list[int] = []
    for prepared in prepared_texts:
        if prepared not in text_to_unique_idx:
            text_to_unique_idx[prepared] = len(unique_texts)
            unique_texts.append(prepared)
        mapping.append(text_to_unique_idx[prepared])

    model = (
        model_instance
        if model_instance is not None
        else get_embedding_model(
            model_name=model_name, device=device, model_loader=model_loader
        )
    )

    try:
        encoded = model.encode(
            unique_texts,
            batch_size=validated_batch_size,
            normalize_embeddings=normalize_embeddings,
            show_progress_bar=False,
        )
    except EmbeddingError:
        raise
    except Exception as exc:
        logger.exception("Embedding generation failed: %s", exc)
        raise EmbeddingError(f"Failed to generate text embeddings: {exc}") from exc

    unique_vectors = [_to_validated_vector(vec) for vec in encoded]
    if len(unique_vectors) != len(unique_texts):
        raise EmbeddingError(
            "Embedding count mismatch returned by the embedding model."
        )

    expected_dim = len(unique_vectors[0])
    for vec in unique_vectors:
        if len(vec) != expected_dim:
            raise EmbeddingError(
                "Inconsistent embedding dimensions returned within batch."
            )

    return [list(unique_vectors[u_idx]) for u_idx in mapping]


def generate_chunk_embeddings(
    chunks: Sequence[dict[str, Any]],
    *,
    model_name: str = DEFAULT_EMBEDDING_MODEL,
    device: str = DEFAULT_EMBEDDING_DEVICE,
    batch_size: int = DEFAULT_EMBEDDING_BATCH_SIZE,
    normalize_embeddings: bool = DEFAULT_EMBEDDING_NORMALIZE,
    passage_prefix: str | None = None,
    model_instance: Any = None,
    model_loader: Callable[[str, str], Any] | None = None,
) -> list[dict[str, Any]]:
    """Generate embeddings for Phase 5.1 text chunks while preserving metadata and roles."""
    if chunks is None:
        raise ValidationError("chunks must be a sequence of chunk dictionaries.")

    chunk_list = list(chunks)
    if not chunk_list:
        return []

    deduped_chunks: list[dict[str, Any]] = []
    seen_keys: set[Any] = set()
    texts: list[str] = []

    for idx, chunk in enumerate(chunk_list):
        if not isinstance(chunk, dict):
            raise ValidationError(f"Chunk at index {idx} must be a dictionary.")

        raw_text = chunk.get("chunk_text")
        if not isinstance(raw_text, str) or not raw_text.strip():
            raise ValidationError(
                f"Chunk at index {idx} has empty or invalid chunk_text."
            )

        dedup_key = chunk.get("chunk_uid")
        if dedup_key is None and chunk.get("document_id") is not None and chunk.get("chunk_index") is not None:
            dedup_key = (chunk.get("document_id"), chunk.get("chunk_index"))

        if dedup_key is not None:
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)

        deduped_chunks.append(chunk)
        texts.append(raw_text)

    vectors = generate_embeddings(
        texts,
        model_name=model_name,
        device=device,
        batch_size=batch_size,
        normalize_embeddings=normalize_embeddings,
        is_query=False,
        passage_prefix=passage_prefix,
        model_instance=model_instance,
        model_loader=model_loader,
    )

    results: list[dict[str, Any]] = []
    for chunk, vector in zip(deduped_chunks, vectors):
        metadata = dict(chunk.get("metadata") or {})
        results.append(
            {
                "chunk_uid": chunk.get("chunk_uid"),
                "chunk_index": chunk.get("chunk_index"),
                "document_id": chunk.get("document_id"),
                "class_id": chunk.get("class_id"),
                "subject_id": chunk.get("subject_id"),
                "curriculum_id": chunk.get("curriculum_id"),
                "document_type": chunk.get("document_type"),
                "document_role": chunk.get("document_role"),
                "original_filename": chunk.get("original_filename"),
                "chunk_text": chunk["chunk_text"],
                "embedding": vector,
                "embedding_dimension": len(vector),
                "model_name": model_name,
                "metadata": metadata,
            }
        )
    return results


def embed_document_chunks(
    conn: sqlite3.Connection,
    doc_id: int,
    *,
    model_name: str = DEFAULT_EMBEDDING_MODEL,
    device: str = DEFAULT_EMBEDDING_DEVICE,
    batch_size: int = DEFAULT_EMBEDDING_BATCH_SIZE,
    normalize_embeddings: bool = DEFAULT_EMBEDDING_NORMALIZE,
    passage_prefix: str | None = None,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
    model_instance: Any = None,
    model_loader: Callable[[str, str], Any] | None = None,
) -> dict[str, Any]:
    """Load persisted Phase 5.1 chunks for a document and generate batch embeddings."""
    chunks = list_document_chunks(conn, doc_id)
    if not chunks:
        doc_row = conn.execute(
            """
            SELECT d.processing_status, COALESCE(dc.extracted_text, '') AS extracted_text
            FROM documents AS d
            LEFT JOIN document_contents AS dc ON dc.document_id = d.id
            WHERE d.id = ?;
            """,
            (doc_id,),
        ).fetchone()
        if (
            doc_row is not None
            and doc_row["processing_status"] == "Processed"
            and str(doc_row["extracted_text"]).strip()
        ):
            chunks = chunk_and_store_document(
                conn,
                doc_id,
                chunk_size=chunk_size,
                chunk_overlap=chunk_overlap,
            )

    if not chunks:
        raise ValidationError(
            f"Document {doc_id} has no chunks available for embedding generation."
        )

    embedded_items = generate_chunk_embeddings(
        chunks,
        model_name=model_name,
        device=device,
        batch_size=batch_size,
        normalize_embeddings=normalize_embeddings,
        passage_prefix=passage_prefix,
        model_instance=model_instance,
        model_loader=model_loader,
    )

    dimension = embedded_items[0]["embedding_dimension"] if embedded_items else 0
    return {
        "document_id": doc_id,
        "document_role": embedded_items[0]["document_role"],
        "document_type": embedded_items[0]["document_type"],
        "model_name": model_name,
        "embedding_dimension": dimension,
        "count": len(embedded_items),
        "items": embedded_items,
    }
