"""Syllabus-aware multi-role retrieval orchestration reusing retrieval_service (Phase 6.3)."""

from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.services.class_service import class_subject_exists, record_exists
from app.services.embedding_service import (
    DEFAULT_EMBEDDING_BATCH_SIZE,
    DEFAULT_EMBEDDING_DEVICE,
    DEFAULT_EMBEDDING_MODEL,
    DEFAULT_EMBEDDING_NORMALIZE,
)
from app.services.exceptions import ValidationError
from app.services.prompt_templates import ReferenceContextChunk
from app.services.retrieval_service import (
    DEFAULT_TOP_K,
    MAX_TOP_K,
    search_documents,
)
from app.services.vector_store_service import (
    DEFAULT_COLLECTION_NAME,
    get_indexed_vector_counts_by_document,
    index_document_vectors,
)

logger = logging.getLogger(__name__)

_ROLE_PRIORITY: dict[str, int] = {
    "syllabus_source": 0,
    "content_source": 1,
    "supplementary": 2,
}

_UNIT_CHAPTER_RE = re.compile(r"\b(?:unit|chapter)\s+(\d+)\b", re.IGNORECASE)
_EXCLUSION_PATTERNS: tuple[str, ...] = (
    "excluded from smart syllabus",
    "excluded from the smart syllabus",
    "excluded from the 2027 smart syllabus",
    "excluded from syllabus",
    "not included in syllabus",
    "not included in the syllabus",
    "out of syllabus",
)


@dataclass(frozen=True)
class SyllabusRetrievalBundle:
    """Normalized syllabus-aware retrieval package handed off to Phase 6.2/6.4."""

    syllabus_status: str
    class_id: int
    subject_id: int
    curriculum_id: int
    syllabus_chunks: list[dict[str, Any]]
    textbook_chunks: list[dict[str, Any]]
    supplementary_chunks: list[dict[str, Any]]
    reference_context_items: list[ReferenceContextChunk]
    source_attribution: list[dict[str, Any]]
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    retrieval_stats: dict[str, Any] = field(default_factory=dict)
    generation_mode: str = "syllabus_and_textbook"
    is_officially_syllabus_compliant: bool = True
    resolved_chapters: list[str] = field(default_factory=list)


def _extract_retrieval_kwargs(app_config: Mapping[str, Any] | None) -> dict[str, Any]:
    cfg = app_config or {}
    return {
        "persist_directory": Path(cfg["VECTOR_STORE_DIR"]) if cfg.get("VECTOR_STORE_DIR") else None,
        "collection_name": str(cfg.get("CHROMA_COLLECTION_NAME") or DEFAULT_COLLECTION_NAME),
        "anonymized_telemetry": bool(cfg.get("CHROMA_ANONYMIZED_TELEMETRY", False)),
        "model_name": str(cfg.get("EMBEDDING_MODEL_NAME") or DEFAULT_EMBEDDING_MODEL),
        "device": str(cfg.get("EMBEDDING_DEVICE") or DEFAULT_EMBEDDING_DEVICE),
        "batch_size": int(cfg.get("EMBEDDING_BATCH_SIZE") or DEFAULT_EMBEDDING_BATCH_SIZE),
        "normalize_embeddings": bool(cfg.get("EMBEDDING_NORMALIZE", True)),
        "query_prefix": str(cfg.get("EMBEDDING_QUERY_PREFIX") or "") or None,
        "default_top_k": int(cfg.get("RETRIEVAL_DEFAULT_TOP_K") or DEFAULT_TOP_K),
        "max_top_k": int(cfg.get("RETRIEVAL_MAX_TOP_K") or MAX_TOP_K),
        "max_query_length": int(cfg.get("RETRIEVAL_MAX_QUERY_LENGTH") or 1000),
        "default_max_distance": cfg.get("RETRIEVAL_DEFAULT_MAX_DISTANCE"),
    }


def _build_scope_query(
    topics: list[str],
    chapter_filter: str | None,
    topic_filter: str | None,
    title: str,
    subject_name: str,
    *,
    role_hint: str,
) -> str:
    parts: list[str] = []
    if topics:
        parts.extend(topics[:6])
    if chapter_filter:
        parts.append(chapter_filter)
    if topic_filter:
        parts.append(topic_filter)
    if not parts:
        if title:
            parts.append(title)
        if subject_name:
            parts.append(subject_name)
    if role_hint == "syllabus":
        parts.append("syllabus examinable topics units chapters")
    elif role_hint == "textbook":
        parts.append("definitions explanations examples concepts")
    else:
        parts.append("notes examples revision")
    joined = " ".join(p.strip() for p in parts if p and p.strip())
    return joined[:900] or "curriculum topics"


def _extract_unit_numbers(text: str) -> set[str]:
    return {m.group(1) for m in _UNIT_CHAPTER_RE.finditer(text or "")}


def _hit_to_reference_chunk(hit: dict[str, Any]) -> ReferenceContextChunk:
    src = hit.get("source") or {}
    return ReferenceContextChunk(
        text=str(hit.get("content") or ""),
        document_role=str(src.get("document_role") or "supplementary"),
        document_type=str(src.get("document_type") or "Reference Material"),
        document_id=hit.get("document_id"),
        chunk_id=str(hit.get("chunk_id")) if hit.get("chunk_id") is not None else None,
        filename=src.get("filename"),
        chapter=src.get("chapter"),
        topic=src.get("topic"),
    )


def _hit_to_attribution(hit: dict[str, Any]) -> dict[str, Any]:
    src = hit.get("source") or {}
    return {
        "document_id": hit.get("document_id"),
        "chunk_id": hit.get("chunk_id"),
        "chunk_index": hit.get("chunk_index"),
        "document_role": src.get("document_role"),
        "document_type": src.get("document_type"),
        "filename": src.get("filename"),
        "class_id": src.get("class_id"),
        "class_name": src.get("class_name"),
        "subject_id": src.get("subject_id"),
        "subject_name": src.get("subject_name"),
        "curriculum_id": src.get("curriculum_id"),
        "curriculum_code": src.get("curriculum_code"),
        "chapter": src.get("chapter"),
        "topic": src.get("topic"),
        "cosine_distance": hit.get("cosine_distance"),
        "cosine_similarity": hit.get("cosine_similarity"),
    }


def _list_available_scope_docs(
    conn: sqlite3.Connection,
    class_id: int,
    subject_id: int,
    curriculum_id: int,
    *,
    active_only: bool = True,
) -> dict[str, list[dict[str, Any]]]:
    has_active_col = bool(
        conn.execute(
            "SELECT 1 FROM pragma_table_info('documents') WHERE name = 'is_active';"
        ).fetchone()
    )
    active_clause = "AND COALESCE(d.is_active, 1) = 1" if (active_only and has_active_col) else ""
    rows = conn.execute(
        f"""
        SELECT
            d.id,
            d.original_filename,
            d.document_type,
            COALESCE(dc.document_role, 'supplementary') AS document_role,
            d.processing_status,
            d.extracted_char_count,
            COALESCE(d.version_number, 1) AS version_number,
            (
                SELECT COUNT(*)
                FROM document_chunks AS dch
                WHERE dch.document_id = d.id
            ) AS chunk_count
        FROM documents AS d
        LEFT JOIN document_contents AS dc ON dc.document_id = d.id
        WHERE d.class_id = ? AND d.subject_id = ? AND d.curriculum_id = ? {active_clause}
        ORDER BY COALESCE(d.version_number, 1) DESC, d.id DESC;
        """,
        (class_id, subject_id, curriculum_id),
    ).fetchall()

    grouped: dict[str, list[dict[str, Any]]] = {
        "syllabus_source": [],
        "content_source": [],
        "supplementary": [],
    }
    seen_latest_keys: set[tuple[str, str]] = set()
    for r in rows:
        item = dict(r)
        role = item.get("document_role") or "supplementary"
        if role not in grouped:
            continue
        # Prefer latest version_number when multiple active documents share the same role & base name
        norm_name = re.sub(r"\s+", " ", str(item.get("original_filename") or "").strip().lower())
        version_key = (role, norm_name)
        if active_only and norm_name and version_key in seen_latest_keys:
            continue
        if norm_name:
            seen_latest_keys.add(version_key)
        grouped[role].append(item)
    return grouped


def _ensure_scope_vectors_indexed(
    conn: sqlite3.Connection,
    scope_docs: dict[str, list[dict[str, Any]]],
    *,
    ret_cfg: dict[str, Any],
    app_config: Mapping[str, Any] | None,
    collection_override: Any,
    model_instance: Any,
    model_loader: Any,
    warnings: list[str],
) -> None:
    """Auto-index active Processed documents in SQLite that lack ChromaDB vectors."""
    if collection_override is not None or not ret_cfg.get("persist_directory"):
        return

    processed_docs = [
        doc
        for docs in scope_docs.values()
        for doc in docs
        if doc.get("processing_status") == "Processed" and int(doc.get("chunk_count") or 0) > 0
    ]
    if not processed_docs:
        return

    doc_ids = [int(d["id"]) for d in processed_docs]
    existing_counts = get_indexed_vector_counts_by_document(
        ret_cfg["persist_directory"],
        ret_cfg["collection_name"],
        doc_ids,
        anonymized_telemetry=ret_cfg["anonymized_telemetry"],
    )

    cfg = app_config or {}
    passage_prefix = str(cfg.get("EMBEDDING_PASSAGE_PREFIX") or "") or None
    chunk_size = int(cfg.get("CHUNK_SIZE") or 800)
    chunk_overlap = int(cfg.get("CHUNK_OVERLAP") or 120)

    synced_names: list[str] = []
    for doc in processed_docs:
        did = int(doc["id"])
        if existing_counts.get(did, 0) > 0:
            continue
        index_document_vectors(
            conn,
            did,
            persist_directory=ret_cfg["persist_directory"],
            collection_name=ret_cfg["collection_name"],
            anonymized_telemetry=ret_cfg["anonymized_telemetry"],
            model_name=ret_cfg["model_name"],
            device=ret_cfg["device"],
            batch_size=ret_cfg["batch_size"],
            normalize_embeddings=ret_cfg["normalize_embeddings"],
            passage_prefix=passage_prefix,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            model_instance=model_instance,
            model_loader=model_loader,
        )
        synced_names.append(str(doc["original_filename"]))

    if synced_names:
        logger.info(
            "Auto-indexed %s processed document(s) pending in ChromaDB: %s",
            len(synced_names),
            ", ".join(synced_names),
        )
        warnings.append(
            f"Automatically indexed {len(synced_names)} previously uploaded document(s) into ChromaDB for retrieval."
        )


def _norm_chapter_label(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _extract_chapter_match_tokens(label: str) -> tuple[set[str], str]:
    nums = _extract_unit_numbers(label)
    if not nums:
        m = re.match(r"^\s*(?:ch\.?|unit|chapter)?\s*(\d+[a-z]?)\b", label or "", re.IGNORECASE)
        if m:
            nums.add(m.group(1).lower())
    return {n.lower() for n in nums}, _norm_chapter_label(label)


def _match_chapter_row(candidate: str, rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    cand_nums, cand_norm = _extract_chapter_match_tokens(candidate)
    for row in rows:
        r_num = str(row.get("chapter_number") or "").strip().lower()
        r_norm = str(row.get("normalized_label") or "").strip().lower()
        if cand_norm and cand_norm == r_norm:
            return row
        if cand_nums and r_num and r_num in cand_nums:
            return row
        if cand_norm and len(cand_norm) >= 4 and (cand_norm in r_norm or r_norm in cand_norm):
            return row
    return None


def pack_priority_context(
    chunks: Sequence[ReferenceContextChunk],
    *,
    max_context_chars: int,
    max_context_tokens: int | None = None,
    chars_per_token: float = 4.0,
    require_all_syllabus: bool = True,
) -> tuple[list[ReferenceContextChunk], dict[str, Any], list[str]]:
    """Prioritize syllabus_source -> content_source -> supplementary within char and token budgets."""
    if not isinstance(max_context_chars, int) or isinstance(max_context_chars, bool) or max_context_chars <= 0:
        raise ValidationError("max_context_chars must be a positive integer.")

    effective_max_chars = max_context_chars
    if max_context_tokens is not None:
        if isinstance(max_context_tokens, bool) or not isinstance(max_context_tokens, int) or max_context_tokens <= 0:
            raise ValidationError("max_context_tokens must be a positive integer.")
        ratio = float(chars_per_token) if chars_per_token and chars_per_token > 0 else 4.0
        token_char_cap = max(1, int(max_context_tokens * ratio))
        effective_max_chars = min(max_context_chars, token_char_cap)

    ordered = sorted(
        enumerate(chunks),
        key=lambda pair: (_ROLE_PRIORITY.get(pair[1].document_role, 9), pair[0]),
    )
    kept: list[ReferenceContextChunk] = []
    excluded: list[dict[str, Any]] = []
    warnings: list[str] = []
    used_chars = 0

    for _, chunk in ordered:
        chunk_len = len(chunk.text) + 120  # header/delimiter safety allowance per chunk
        is_syllabus = chunk.document_role == "syllabus_source"
        if used_chars + chunk_len <= effective_max_chars:
            kept.append(chunk)
            used_chars += chunk_len
        else:
            if is_syllabus and require_all_syllabus:
                ratio = float(chars_per_token) if chars_per_token and chars_per_token > 0 else 4.0
                req_tokens = int((used_chars + chunk_len + ratio - 1) // ratio)
                raise ValidationError(
                    "Authoritative syllabus context exceeds the available LLM context budget. "
                    "Reduce chapter selection size, raise LLM_CONTEXT_TOKEN_BUDGET / LLM_MAX_INPUT_CHARS, "
                    "or generate sections independently.",
                    details={
                        "chunk_id": chunk.chunk_id,
                        "required_chars": used_chars + chunk_len,
                        "required_tokens": req_tokens,
                        "max_context_chars": effective_max_chars,
                        "max_context_tokens": max_context_tokens,
                    },
                )
            excluded.append(
                {
                    "chunk_id": chunk.chunk_id,
                    "document_id": chunk.document_id,
                    "document_role": chunk.document_role,
                    "reason": "context_budget_exceeded",
                }
            )

    if excluded:
        warnings.append(
            f"Excluded {len(excluded)} lower-priority reference chunk(s) to preserve syllabus scope within the LLM context budget."
        )

    ratio = float(chars_per_token) if chars_per_token and chars_per_token > 0 else 4.0
    est_tokens_used = int((used_chars + ratio - 1) // ratio) if used_chars > 0 else 0
    return kept, {
        "provided_count": len(chunks),
        "kept_count": len(kept),
        "excluded_count": len(excluded),
        "excluded_chunks": excluded,
        "estimated_chars_used": used_chars,
        "estimated_tokens_used": est_tokens_used,
        "max_context_chars": effective_max_chars,
        "max_context_tokens": max_context_tokens,
    }, warnings


def _detect_and_filter_scope_conflicts(
    syllabus_hits: list[dict[str, Any]],
    candidate_hits: list[dict[str, Any]],
    *,
    role_label: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Flag exclusion notes or unambiguous numbered unit/chapter mismatches against syllabus."""
    if not syllabus_hits:
        return list(candidate_hits), []

    syllabus_units: set[str] = set()
    for sh in syllabus_hits:
        syllabus_units |= _extract_unit_numbers(str(sh.get("content") or ""))
        src = sh.get("source") or {}
        if src.get("chapter"):
            syllabus_units |= _extract_unit_numbers(str(src["chapter"]))

    kept: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []

    for hit in candidate_hits:
        text = str(hit.get("content") or "")
        low = text.lower()
        src = hit.get("source") or {}

        matched_exclusion = next((pat for pat in _EXCLUSION_PATTERNS if pat in low), None)
        if matched_exclusion:
            conflicts.append(
                {
                    "type": "exclusion_marker_detected",
                    "chunk_id": hit.get("chunk_id"),
                    "document_id": hit.get("document_id"),
                    "document_role": role_label,
                    "detail": f"Content contains exclusion phrase '{matched_exclusion}' and was excluded from verified content.",
                }
            )
            continue

        chunk_units = set()
        if src.get("chapter"):
            chunk_units |= _extract_unit_numbers(str(src["chapter"]))
        else:
            chunk_units |= _extract_unit_numbers(text[:160])

        if syllabus_units and chunk_units and not (chunk_units & syllabus_units):
            conflicts.append(
                {
                    "type": "out_of_syllabus_content_flagged",
                    "chunk_id": hit.get("chunk_id"),
                    "document_id": hit.get("document_id"),
                    "document_role": role_label,
                    "detail": (
                        f"Candidate references unit/chapter {sorted(chunk_units)} not found in "
                        f"retrieved syllabus units {sorted(syllabus_units)}; excluded conservatively."
                    ),
                }
            )
            continue

        kept.append(hit)

    return kept, conflicts


def retrieve_syllabus_aware_context(
    conn: sqlite3.Connection,
    config_input: Mapping[str, Any],
    *,
    app_config: Mapping[str, Any] | None = None,
    collection_override: Any = None,
    model_instance: Any = None,
    model_loader: Any = None,
) -> SyllabusRetrievalBundle:
    """Execute strict syllabus-first retrieval across syllabus, textbook, and supplementary roles."""
    if not isinstance(config_input, Mapping):
        raise ValidationError("Retrieval configuration input must be a mapping.")

    errors: dict[str, str] = {}
    for id_field in ("class_id", "subject_id", "curriculum_id"):
        val = config_input.get(id_field)
        if isinstance(val, bool) or not isinstance(val, int) or val <= 0:
            errors[id_field] = f"{id_field} must be a positive integer."

    if errors:
        raise ValidationError("Invalid scope identifiers for syllabus retrieval.", details=errors)

    class_id = int(config_input["class_id"])
    subject_id = int(config_input["subject_id"])
    curriculum_id = int(config_input["curriculum_id"])

    if not record_exists(conn, "classes", class_id):
        raise ValidationError("Selected class_id does not exist.", details={"class_id": "Not found."})
    if not record_exists(conn, "subjects", subject_id):
        raise ValidationError("Selected subject_id does not exist.", details={"subject_id": "Not found."})
    if not record_exists(conn, "curricula", curriculum_id):
        raise ValidationError("Selected curriculum_id does not exist.", details={"curriculum_id": "Not found."})
    if not class_subject_exists(conn, class_id, subject_id):
        raise ValidationError(
            "Selected subject is not configured for the selected class.",
            details={"subject_id": "Invalid class-subject mapping."},
        )

    allow_supplementary_only = bool(config_input.get("allow_supplementary_only", False))
    chapter_filter = (
        str(config_input["chapter"]).strip()
        if isinstance(config_input.get("chapter"), str) and config_input["chapter"].strip()
        else None
    )
    topic_filter = (
        str(config_input["topic"]).strip()
        if isinstance(config_input.get("topic"), str) and config_input["topic"].strip()
        else None
    )
    topics_raw = config_input.get("chapters_or_topics") or []
    topics = [str(t).strip() for t in topics_raw if str(t).strip()] if isinstance(topics_raw, list) else []

    selected_chapter_ids = config_input.get("selected_chapter_ids") or []
    title = str(config_input.get("examination_title") or config_input.get("title") or "").strip()
    subject_name = str(config_input.get("subject_name") or "").strip()

    ret_cfg = _extract_retrieval_kwargs(app_config)
    max_k = int(ret_cfg["max_top_k"])
    syllabus_top_k = min(int(config_input.get("syllabus_top_k") or 5), max_k)
    textbook_top_k = min(int(config_input.get("textbook_top_k") or 8), max_k)
    supplementary_top_k = min(int(config_input.get("supplementary_top_k") or 4), max_k)
    max_distance = config_input.get("max_distance", ret_cfg["default_max_distance"])

    warnings: list[str] = []
    conflicts: list[dict[str, Any]] = []

    scope_docs = _list_available_scope_docs(conn, class_id, subject_id, curriculum_id, active_only=True)
    _ensure_scope_vectors_indexed(
        conn,
        scope_docs,
        ret_cfg=ret_cfg,
        app_config=app_config,
        collection_override=collection_override,
        model_instance=model_instance,
        model_loader=model_loader,
        warnings=warnings,
    )

    has_doc_chapters = bool(
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='document_chapters';"
        ).fetchone()
    )
    scope_chapter_rows: list[dict[str, Any]] = []
    if has_doc_chapters:
        scope_chapter_rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT
                    dc_ch.id,
                    dc_ch.document_id,
                    dc_ch.chapter_number,
                    dc_ch.chapter_title,
                    dc_ch.normalized_label,
                    dc_ch.document_role,
                    dc_ch.chunk_count
                FROM document_chapters AS dc_ch
                INNER JOIN documents AS d ON d.id = dc_ch.document_id
                WHERE dc_ch.class_id = ?
                  AND dc_ch.subject_id = ?
                  AND dc_ch.curriculum_id = ?
                  AND d.processing_status = 'Processed'
                  AND COALESCE(d.is_active, 1) = 1
                ORDER BY dc_ch.sort_order ASC, dc_ch.id ASC;
                """,
                (class_id, subject_id, curriculum_id),
            ).fetchall()
        ]

    resolved_selected_chapters: list[str] = []
    if selected_chapter_ids:
        clean_ids = [int(cid) for cid in selected_chapter_ids if isinstance(cid, int) and not isinstance(cid, bool) and cid > 0]
        if has_doc_chapters and clean_ids:
            placeholders = ",".join("?" for _ in clean_ids)
            matched_rows = [
                dict(r)
                for r in conn.execute(
                    f"""
                    SELECT dc_ch.id, dc_ch.class_id, dc_ch.subject_id, dc_ch.curriculum_id,
                           dc_ch.chapter_number, dc_ch.chapter_title, dc_ch.normalized_label, dc_ch.document_role
                    FROM document_chapters AS dc_ch
                    WHERE dc_ch.id IN ({placeholders});
                    """,
                    tuple(clean_ids),
                ).fetchall()
            ]
            if matched_rows:
                wrong_scope = [
                    r for r in matched_rows
                    if int(r["class_id"]) != class_id or int(r["subject_id"]) != subject_id or int(r["curriculum_id"]) != curriculum_id
                ]
                if wrong_scope:
                    raise ValidationError(
                        "One or more selected chapter IDs do not belong to the selected Class, Subject, and Curriculum.",
                        details={"selected_chapter_ids": [r["id"] for r in wrong_scope]},
                    )
                for mr in matched_rows:
                    if mr["chapter_title"] not in resolved_selected_chapters:
                        resolved_selected_chapters.append(mr["chapter_title"])
            else:
                warnings.append(
                    "selected_chapter_ids did not match extracted document chapter records; numeric chapter IDs were not fabricated into chapter names."
                )
        else:
            warnings.append(
                "selected_chapter_ids cannot be resolved automatically because no matching document chapter records exist; "
                "numeric chapter IDs were not fabricated into chapter names."
            )

    explicit_chapter_filters: list[str] = []
    if chapter_filter:
        explicit_chapter_filters.append(chapter_filter)
    for t in topics:
        if _extract_chapter_match_tokens(t)[0] or _match_chapter_row(t, scope_chapter_rows) is not None:
            if t not in explicit_chapter_filters:
                explicit_chapter_filters.append(t)

    combined_chapter_requests = list(dict.fromkeys([*resolved_selected_chapters, *explicit_chapter_filters]))
    all_search_terms = list(dict.fromkeys([*topics, *resolved_selected_chapters]))

    # Verify requested chapters against active official syllabus chapters when syllabus chapters exist
    syllabus_chapter_rows = [r for r in scope_chapter_rows if r["document_role"] == "syllabus_source"]
    if combined_chapter_requests and syllabus_chapter_rows and not allow_supplementary_only:
        out_of_syllabus: list[str] = []
        for req_ch in combined_chapter_requests:
            if _match_chapter_row(req_ch, syllabus_chapter_rows) is None:
                out_of_syllabus.append(req_ch)
        if out_of_syllabus:
            raise ValidationError(
                f"Selected chapter(s) are not included in the active official syllabus: {', '.join(out_of_syllabus)}.",
                details={
                    "syllabus_status": "out_of_syllabus_chapter_blocked",
                    "invalid_chapters": out_of_syllabus,
                    "class_id": class_id,
                    "subject_id": subject_id,
                    "curriculum_id": curriculum_id,
                },
            )

    def _run_role_search(
        query: str,
        role: str,
        top_k: int,
        *,
        apply_chap: bool = True,
        target_chapters: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        active_role_docs = [
            int(d["id"])
            for d in scope_docs.get(role, [])
            if d.get("processing_status") == "Processed"
        ]
        all_role_docs_exist = bool(
            conn.execute(
                """
                SELECT 1
                FROM documents AS d
                LEFT JOIN document_contents AS dc ON dc.document_id = d.id
                WHERE d.class_id = ? AND d.subject_id = ? AND d.curriculum_id = ?
                  AND COALESCE(dc.document_role, 'supplementary') = ?
                LIMIT 1;
                """,
                (class_id, subject_id, curriculum_id, role),
            ).fetchone()
        )
        if collection_override is None and all_role_docs_exist and not active_role_docs:
            # Documents exist in SQLite for this role, but all are inactive/unprocessed -> never leak inactive docs
            return []

        payload: dict[str, Any] = {
            "query": query,
            "class_id": class_id,
            "subject_id": subject_id,
            "curriculum_id": curriculum_id,
            "document_role": role,
            "top_k": top_k,
        }
        if collection_override is None and active_role_docs:
            payload["document_ids"] = active_role_docs
        if max_distance is not None:
            payload["max_distance"] = max_distance
        if apply_chap and target_chapters:
            payload["chapters"] = target_chapters
        elif apply_chap and chapter_filter:
            payload["chapter"] = chapter_filter
        if apply_chap and topic_filter:
            payload["topic"] = topic_filter

        res = search_documents(
            conn,
            payload,
            persist_directory=ret_cfg["persist_directory"],
            collection_name=ret_cfg["collection_name"],
            anonymized_telemetry=ret_cfg["anonymized_telemetry"],
            model_name=ret_cfg["model_name"],
            device=ret_cfg["device"],
            batch_size=ret_cfg["batch_size"],
            normalize_embeddings=ret_cfg["normalize_embeddings"],
            query_prefix=ret_cfg["query_prefix"],
            default_top_k=ret_cfg["default_top_k"],
            max_top_k=ret_cfg["max_top_k"],
            max_query_length=ret_cfg["max_query_length"],
            default_max_distance=ret_cfg["default_max_distance"],
            collection_override=collection_override,
            model_instance=model_instance,
            model_loader=model_loader,
        )
        return list(res.get("results") or [])

    # Step 1: Retrieve official syllabus scope first (never broaden across class/subject/curriculum)
    syllabus_target_chapters: list[str] | None = None
    if combined_chapter_requests and syllabus_chapter_rows:
        matched_syl_titles = []
        for req_ch in combined_chapter_requests:
            m = _match_chapter_row(req_ch, syllabus_chapter_rows)
            if m and m["chapter_title"] not in matched_syl_titles:
                matched_syl_titles.append(m["chapter_title"])
        if matched_syl_titles:
            syllabus_target_chapters = matched_syl_titles

    syllabus_query = _build_scope_query(
        all_search_terms, chapter_filter, topic_filter, title, subject_name, role_hint="syllabus"
    )
    syllabus_hits = _run_role_search(
        syllabus_query,
        "syllabus_source",
        syllabus_top_k,
        target_chapters=syllabus_target_chapters,
    )
    if not syllabus_hits and syllabus_target_chapters is not None:
        # Syllabus chunks might be overview/TOC chunks without exact chapter tag
        syllabus_hits = _run_role_search(syllabus_query, "syllabus_source", syllabus_top_k, apply_chap=False)

    # Step 2: Enforce missing official syllabus policy (never bypass unless explicitly testing)
    if not syllabus_hits:
        if not allow_supplementary_only:
            raise ValidationError(
                "No official syllabus (document_role='syllabus_source') was found for the selected "
                "class, subject, and curriculum. Upload and index an official syllabus, or explicitly pass "
                "allow_supplementary_only=true for technical testing only.",
                details={
                    "syllabus_status": "missing_syllabus_blocked",
                    "class_id": class_id,
                    "subject_id": subject_id,
                    "curriculum_id": curriculum_id,
                },
            )
        syllabus_status = "missing_syllabus_supplementary_only"
        is_officially_compliant = False
        warnings.append(
            "UNVERIFIED SYLLABUS COMPLIANCE: No official syllabus (document_role='syllabus_source') "
            "is available; supplementary-only mode was explicitly enabled for technical testing only."
        )
    else:
        syllabus_status = "syllabus_verified"
        is_officially_compliant = True

    # Anchor textbook & supplementary query to syllabus findings when present + selected chapters/topics
    anchored_terms = list(all_search_terms)
    if syllabus_hits and not anchored_terms:
        # Derive conservative topic phrase from top syllabus snippet without expanding scope
        anchored_terms.append(str(syllabus_hits[0].get("content") or "")[:180])

    # Resolve exact chapter labels stored on active textbook chunks so selected chapters filter strictly
    textbook_chapter_rows = [r for r in scope_chapter_rows if r["document_role"] == "content_source"]
    textbook_target_chapters: list[str] | None = None
    if combined_chapter_requests:
        if textbook_chapter_rows:
            matched_tb_titles = []
            for req_ch in combined_chapter_requests:
                m = _match_chapter_row(req_ch, textbook_chapter_rows)
                if m and int(m.get("chunk_count") or 0) > 0 and m["chapter_title"] not in matched_tb_titles:
                    matched_tb_titles.append(m["chapter_title"])
            if matched_tb_titles:
                textbook_target_chapters = matched_tb_titles
        elif chapter_filter is None:
            # Pass combined chapter labels to filter ChromaDB metadata if populated externally (e.g. stub/direct tests)
            textbook_target_chapters = None

    content_query = _build_scope_query(
        anchored_terms, chapter_filter, topic_filter, title, subject_name, role_hint="textbook"
    )
    raw_textbook_hits = _run_role_search(
        content_query,
        "content_source",
        textbook_top_k,
        target_chapters=textbook_target_chapters,
    )
    if (
        not raw_textbook_hits
        and combined_chapter_requests
        and textbook_target_chapters is None
        and not textbook_chapter_rows
        and collection_override is None
    ):
        # Legacy textbook chunks might lack chapter tags; retrieve and let conflict filter enforce unit matching
        raw_textbook_hits = _run_role_search(content_query, "content_source", textbook_top_k, apply_chap=False)

    supp_query = _build_scope_query(
        anchored_terms, chapter_filter, topic_filter, title, subject_name, role_hint="supplementary"
    )
    raw_supplementary_hits = _run_role_search(supp_query, "supplementary", supplementary_top_k)

    # Determine Scenarios A / B / C cleanly
    has_active_textbook_doc = any(
        d.get("processing_status") == "Processed" for d in scope_docs.get("content_source", [])
    )
    if syllabus_hits and (raw_textbook_hits or has_active_textbook_doc):
        generation_mode = "syllabus_and_textbook"
    elif syllabus_hits:
        generation_mode = "syllabus_only"
    elif raw_textbook_hits or has_active_textbook_doc:
        generation_mode = "textbook_only_unverified"
    else:
        generation_mode = "supplementary_only_unverified"

    if syllabus_hits and not raw_textbook_hits:
        conflicts.append(
            {
                "type": "missing_textbook_content",
                "detail": "Official syllabus content was retrieved, but no matching textbook (content_source) chunks were found for this scope.",
            }
        )
        total_syl_chars = sum(len(str(h.get("content") or "")) for h in syllabus_hits)
        if generation_mode == "syllabus_only":
            if total_syl_chars < 500:
                warnings.append(
                    "Syllabus-only mode: Retrieved official syllabus content is brief; upload an official textbook in Document Library for richer chapter-level questions. AI will not invent textbook details."
                )
            else:
                warnings.append(
                    "Syllabus-only mode: No active textbook found for this scope; questions are generated strictly from official syllabus content."
                )
        else:
            warnings.append(
                "No official textbook (content_source) chunks matched the selected chapters or syllabus scope."
            )

    if generation_mode == "textbook_only_unverified":
        warnings.append(
            "Textbook-only testing mode: Questions are derived from textbook content without an official syllabus and are NOT officially syllabus-compliant."
        )

    # Step 3: Conflict & exclusion filtering against syllabus scope
    textbook_hits, tb_conflicts = _detect_and_filter_scope_conflicts(
        syllabus_hits, raw_textbook_hits, role_label="content_source"
    )
    supplementary_hits, supp_conflicts = _detect_and_filter_scope_conflicts(
        syllabus_hits, raw_supplementary_hits, role_label="supplementary"
    )
    conflicts.extend(tb_conflicts)
    conflicts.extend(supp_conflicts)

    if tb_conflicts or supp_conflicts:
        warnings.append(
            "One or more candidate textbook/supplementary chunks were excluded due to scope or exclusion markers. "
            "Heuristic conflict detection has limitations without structured chapter metadata."
        )

    # If user explicitly selected chapters, also enforce selected-chapter boundaries on textbook/supplementary hits
    if combined_chapter_requests:
        sel_nums = set()
        for rc in combined_chapter_requests:
            sel_nums |= _extract_chapter_match_tokens(rc)[0]
        if sel_nums:
            textbook_hits = [
                h for h in textbook_hits
                if not (_extract_chapter_match_tokens(str((h.get("source") or {}).get("chapter") or ""))[0] - sel_nums)
            ]

    # Step 4: Deduplicate across priority order (syllabus -> textbook -> supplementary) by ID and normalized content
    seen_chunk_ids: set[str] = set()
    seen_content_hashes: set[str] = set()
    ordered_hits: list[dict[str, Any]] = []
    duplicates_removed = 0
    content_duplicates_removed = 0
    missing_chapter_meta_count = 0

    for hit in [*syllabus_hits, *textbook_hits, *supplementary_hits]:
        cid = str(hit.get("chunk_id") or "")
        if cid and cid in seen_chunk_ids:
            duplicates_removed += 1
            continue
        norm_text = re.sub(r"\s+", " ", str(hit.get("content") or "")).strip().lower()
        content_hash = hashlib.sha256(norm_text.encode("utf-8")).hexdigest() if norm_text else ""
        if content_hash and content_hash in seen_content_hashes:
            duplicates_removed += 1
            content_duplicates_removed += 1
            continue
        if cid:
            seen_chunk_ids.add(cid)
        if content_hash:
            seen_content_hashes.add(content_hash)
        src = hit.get("source") or {}
        if not src.get("chapter") and not src.get("topic"):
            missing_chapter_meta_count += 1
        ordered_hits.append(hit)

    if not ordered_hits:
        warnings.append(
            "Empty retrieval result: no indexed chunks matched the selected class, subject, curriculum, and filters."
        )
    elif missing_chapter_meta_count > 0:
        warnings.append(
            f"{missing_chapter_meta_count} retrieved chunk(s) lack chapter/topic metadata tags; "
            "chapter/topic completeness cannot be verified solely from chunk metadata."
        )

    reference_items = [_hit_to_reference_chunk(h) for h in ordered_hits]
    attribution = [_hit_to_attribution(h) for h in ordered_hits]

    return SyllabusRetrievalBundle(
        syllabus_status=syllabus_status,
        class_id=class_id,
        subject_id=subject_id,
        curriculum_id=curriculum_id,
        syllabus_chunks=syllabus_hits,
        textbook_chunks=textbook_hits,
        supplementary_chunks=supplementary_hits,
        reference_context_items=reference_items,
        source_attribution=attribution,
        conflicts=conflicts,
        warnings=warnings,
        retrieval_stats={
            "available_documents_by_role": {k: len(v) for k, v in scope_docs.items()},
            "syllabus_hits": len(syllabus_hits),
            "textbook_hits": len(textbook_hits),
            "supplementary_hits": len(supplementary_hits),
            "duplicates_removed": duplicates_removed,
            "content_duplicates_removed": content_duplicates_removed,
            "total_kept_chunks": len(ordered_hits),
            "conflicts_detected": len(conflicts),
            "generation_mode": generation_mode,
            "is_officially_syllabus_compliant": is_officially_compliant,
            "resolved_chapters": combined_chapter_requests,
        },
        generation_mode=generation_mode,
        is_officially_syllabus_compliant=is_officially_compliant,
        resolved_chapters=combined_chapter_requests,
    )
