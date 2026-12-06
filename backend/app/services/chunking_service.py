"""Reusable paragraph-aware text chunking service for Phase 5 RAG preparation."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import uuid
from typing import Any

from app.services.exceptions import NotFoundError, ValidationError

logger = logging.getLogger(__name__)

DEFAULT_CHUNK_SIZE = 800
DEFAULT_CHUNK_OVERLAP = 120

_HEADING_PREFIX_RE = re.compile(
    r"^(?:#{1,6}\s+|(?:unit|chapter|section|topic|exercise|lesson|part)\s+\d+|\d+(?:\.\d+)*\s+)",
    re.IGNORECASE,
)
_CHAPTER_HEADING_RE = re.compile(
    r"^(?:#{1,6}\s*)?((?:unit|chapter|ch\.?)\s+(\d+[a-z]?))(?:\s*[:.\-\u2013\u2014]\s*(.+))?$",
    re.IGNORECASE,
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?۔؟])\s+")


def _strip_invisible_chars(text: str) -> str:
    return re.sub(r"[\u200b\u200c\u200d\ufeff]+", "", text or "")


def parse_chapter_heading(raw_line: str) -> dict[str, str] | None:
    """Parse a candidate Unit/Chapter heading line into normalized chapter metadata."""
    cleaned = _strip_invisible_chars(raw_line).strip()
    if not cleaned or len(cleaned) > 100 or "\n" in cleaned:
        return None
    if cleaned[-1] in {".", "!", "?", "۔", "؟", ",", ";"}:
        return None
    match = _CHAPTER_HEADING_RE.match(cleaned)
    if not match:
        return None
    prefix_raw = match.group(1).strip()
    chapter_number = match.group(2).strip()
    subtitle = (match.group(3) or "").strip()
    if not subtitle and len(cleaned.split()) > 6:
        return None
    canonical_kind = "Unit" if prefix_raw.lower().startswith("unit") else "Chapter"
    if subtitle:
        chapter_title = f"{canonical_kind} {chapter_number}: {subtitle}"
    else:
        chapter_title = f"{canonical_kind} {chapter_number}"
    normalized_label = re.sub(r"\s+", " ", chapter_title.lower()).strip()
    return {
        "chapter_number": chapter_number,
        "chapter_title": chapter_title,
        "normalized_label": normalized_label,
        "subtitle": subtitle,
    }


def _collect_non_toc_lines(text: str) -> list[tuple[str, bool]]:
    """Return (cleaned_line, is_toc_entry) pairs ignoring TOC page-number followers."""
    lines = [_strip_invisible_chars(line).strip() for line in _normalize_text(text).split("\n")]
    result: list[tuple[str, bool]] = []
    n = len(lines)
    for idx, line in enumerate(lines):
        parsed = parse_chapter_heading(line)
        is_toc = False
        if parsed is not None:
            # Look ahead to next non-empty line; if it's purely a page number, this heading is a TOC line
            j = idx + 1
            while j < n and not lines[j]:
                j += 1
            if j < n and re.fullmatch(r"\d{1,4}", lines[j]):
                is_toc = True
        result.append((line, is_toc))
    return result


def extract_document_chapters(raw_text: str) -> list[dict[str, Any]]:
    """Extract ordered, deduplicated chapter entries from document text."""
    normalized = _normalize_text(raw_text)
    if not normalized:
        return []

    by_num: dict[str, dict[str, Any]] = {}
    ordered_keys: list[str] = []

    for line, _is_toc in _collect_non_toc_lines(normalized):
        parsed = parse_chapter_heading(line)
        if parsed is None:
            continue
        key = parsed["chapter_number"].lower()
        existing = by_num.get(key)
        if existing is None:
            by_num[key] = {
                "chapter_number": parsed["chapter_number"],
                "chapter_title": parsed["chapter_title"],
                "normalized_label": parsed["normalized_label"],
                "sort_order": len(ordered_keys) + 1,
            }
            ordered_keys.append(key)
        elif parsed["subtitle"] and (
            ":" not in existing["chapter_title"]
            or len(parsed["chapter_title"]) > len(existing["chapter_title"])
        ):
            existing["chapter_title"] = parsed["chapter_title"]
            existing["normalized_label"] = parsed["normalized_label"]

    return [by_num[k] for k in ordered_keys]


def validate_chunking_params(
    chunk_size: Any = DEFAULT_CHUNK_SIZE,
    chunk_overlap: Any = DEFAULT_CHUNK_OVERLAP,
) -> tuple[int, int]:
    """Validate chunk_size and chunk_overlap bounds."""
    if isinstance(chunk_size, bool) or not isinstance(chunk_size, int):
        try:
            if isinstance(chunk_size, bool):
                raise ValueError
            chunk_size = int(chunk_size)
        except (TypeError, ValueError) as exc:
            raise ValidationError("chunk_size must be a positive integer.") from exc

    if isinstance(chunk_overlap, bool) or not isinstance(chunk_overlap, int):
        try:
            if isinstance(chunk_overlap, bool):
                raise ValueError
            chunk_overlap = int(chunk_overlap)
        except (TypeError, ValueError) as exc:
            raise ValidationError("chunk_overlap must be a non-negative integer.") from exc

    if chunk_size <= 0:
        raise ValidationError("chunk_size must be greater than 0.")
    if chunk_overlap < 0:
        raise ValidationError("chunk_overlap must be 0 or greater.")
    if chunk_overlap >= chunk_size:
        raise ValidationError("chunk_overlap must be smaller than chunk_size.")
    return chunk_size, chunk_overlap


def _normalize_text(raw_text: str) -> str:
    """Normalize line endings and strip outer whitespace."""
    if not raw_text:
        return ""
    return raw_text.replace("\r\n", "\n").replace("\r", "\n").strip()


def _is_heading(block: str) -> bool:
    """Detect whether a single-line block behaves like a section or chapter heading."""
    cleaned = block.strip()
    if not cleaned or "\n" in cleaned or len(cleaned) > 100:
        return False
    if cleaned[-1] in {".", "!", "?", "۔", "؟", ",", ";"}:
        return False
    if _HEADING_PREFIX_RE.match(cleaned):
        return True
    return len(cleaned.split()) <= 7


def _pack_segments(segments: list[str], chunk_size: int, separator: str) -> list[str]:
    """Greedily pack small segments into chunks up to chunk_size."""
    packed: list[str] = []
    current: list[str] = []
    current_len = 0

    for seg in segments:
        piece = seg.strip()
        if not piece:
            continue
        add_len = len(piece) if not current else len(separator) + len(piece)
        if current and current_len + add_len > chunk_size:
            packed.append(separator.join(current).strip())
            current = [piece]
            current_len = len(piece)
        else:
            current.append(piece)
            current_len += add_len

    if current:
        packed.append(separator.join(current).strip())
    return packed


def _split_by_words(text: str, chunk_size: int) -> list[str]:
    """Split a long sentence along whitespace without splitting words when possible."""
    words = text.split()
    if not words:
        return []

    pieces: list[str] = []
    current: list[str] = []
    current_len = 0

    for word in words:
        if len(word) > chunk_size:
            if current:
                pieces.append(" ".join(current))
                current = []
                current_len = 0
            for start in range(0, len(word), chunk_size):
                pieces.append(word[start : start + chunk_size])
            continue

        add_len = len(word) if not current else 1 + len(word)
        if current and current_len + add_len > chunk_size:
            pieces.append(" ".join(current))
            current = [word]
            current_len = len(word)
        else:
            current.append(word)
            current_len += add_len

    if current:
        pieces.append(" ".join(current))
    return pieces


def _split_oversized_unit(unit: str, chunk_size: int) -> list[str]:
    """Split a paragraph larger than chunk_size along lines, sentences, then words."""
    if len(unit) <= chunk_size:
        return [unit]

    lines = [line.strip() for line in unit.split("\n") if line.strip()]
    if len(lines) > 1:
        line_chunks: list[str] = []
        for line in lines:
            if len(line) <= chunk_size:
                line_chunks.append(line)
            else:
                line_chunks.extend(_split_oversized_unit(line, chunk_size))
        return _pack_segments(line_chunks, chunk_size, "\n")

    sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(unit) if s.strip()]
    if len(sentences) > 1:
        sent_parts: list[str] = []
        for sent in sentences:
            if len(sent) <= chunk_size:
                sent_parts.append(sent)
            else:
                sent_parts.extend(_split_by_words(sent, chunk_size))
        return _pack_segments(sent_parts, chunk_size, " ")

    return _split_by_words(unit, chunk_size)


def _extract_word_safe_overlap(text: str, overlap_chars: int) -> str:
    """Return a trailing overlap substring of up to overlap_chars without cutting a word."""
    if overlap_chars <= 0 or not text:
        return ""
    if len(text) <= overlap_chars:
        return text.strip()

    tail = text[-overlap_chars:]
    prev_char = text[-overlap_chars - 1]
    if not prev_char.isspace() and not tail[0].isspace():
        match = re.search(r"\s+", tail)
        if match is None:
            return ""
        tail = tail[match.end() :]
    return tail.strip()


def _split_blocks_at_chapter_headings(raw_blocks: list[str]) -> list[str]:
    """Split multi-line paragraph blocks whenever a non-TOC chapter heading starts mid-block."""
    out: list[str] = []
    for block in raw_blocks:
        lines = block.split("\n")
        if len(lines) <= 1:
            out.append(block)
            continue
        cur: list[str] = []
        for idx, line in enumerate(lines):
            parsed = parse_chapter_heading(line)
            next_line = lines[idx + 1].strip() if idx + 1 < len(lines) else ""
            is_body_heading = parsed is not None and not re.fullmatch(r"\d{1,4}", next_line)
            if is_body_heading and cur:
                out.append("\n".join(cur).strip())
                cur = [line]
            else:
                cur.append(line)
        if cur:
            joined = "\n".join(cur).strip()
            if joined:
                out.append(joined)
    return out


def _prepare_paragraph_units(text: str, chunk_size: int) -> list[tuple[str, bool]]:
    """Split text into paragraph blocks, keeping short headings attached to their body."""
    raw_blocks = _split_blocks_at_chapter_headings(
        [
            block.strip()
            for block in re.split(r"\n\s*\n+", text)
            if block.strip()
        ]
    )

    merged: list[tuple[str, bool]] = []
    idx = 0
    while idx < len(raw_blocks):
        block = raw_blocks[idx]
        if _is_heading(block) and idx + 1 < len(raw_blocks):
            combined = f"{block}\n\n{raw_blocks[idx + 1]}"
            if len(combined) <= chunk_size:
                merged.append((combined, False))
                idx += 2
                continue
            merged.append((block, True))
            idx += 1
            continue
        merged.append((block, _is_heading(block)))
        idx += 1

    atomic_units: list[tuple[str, bool]] = []
    for block, is_heading_flag in merged:
        if len(block) <= chunk_size:
            atomic_units.append((block, is_heading_flag))
        else:
            for sub in _split_oversized_unit(block, chunk_size):
                if sub.strip():
                    atomic_units.append((sub.strip(), False))
    return atomic_units


def _detect_chapter_spans(text: str) -> list[tuple[int, dict[str, str]]]:
    """Detect character start offsets of non-TOC chapter headings inside normalized text."""
    spans: list[tuple[int, dict[str, str]]] = []
    lines_with_flags = _collect_non_toc_lines(text)
    raw_lines = _normalize_text(text).split("\n")
    offset = 0
    for idx, raw_line in enumerate(raw_lines):
        cleaned, is_toc = lines_with_flags[idx] if idx < len(lines_with_flags) else (raw_line, False)
        if not is_toc:
            parsed = parse_chapter_heading(cleaned)
            if parsed is not None:
                spans.append((offset, parsed))
        offset += len(raw_line) + 1
    return spans


def split_text_into_chunks(
    text: str,
    *,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
    document_metadata: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Split extracted text into overlapping, paragraph-aware chunks with chapter metadata."""
    validated_size, validated_overlap = validate_chunking_params(
        chunk_size, chunk_overlap
    )
    normalized = _normalize_text(text)
    if not normalized:
        return []

    units = _prepare_paragraph_units(normalized, validated_size)
    if not units:
        return []

    raw_chunks: list[str] = []
    current_parts: list[str] = []
    current_len = 0
    has_fresh_unit = False
    current_chunk_chapter_num: str | None = None

    def flush_current() -> str:
        nonlocal current_parts, current_len, has_fresh_unit
        chunk_str = "\n\n".join(current_parts).strip()
        if chunk_str:
            raw_chunks.append(chunk_str)
        current_parts = []
        current_len = 0
        has_fresh_unit = False
        return chunk_str

    def _unit_chapter_num(unit_str: str) -> str | None:
        lines = [l.strip() for l in unit_str.split("\n") if l.strip()]
        if not lines:
            return None
        parsed = parse_chapter_heading(lines[0])
        if parsed is None:
            return None
        next_line = lines[1] if len(lines) > 1 else ""
        if re.fullmatch(r"\d{1,4}", next_line):
            return None
        return parsed["chapter_number"].lower()

    for idx, (unit_text, is_heading_flag) in enumerate(units):
        unit_chap_num = _unit_chapter_num(unit_text)
        if unit_chap_num is not None and has_fresh_unit and unit_chap_num != current_chunk_chapter_num:
            # Start a fresh chunk at chapter boundaries without carrying cross-chapter overlap
            flush_current()
        if unit_chap_num is not None:
            current_chunk_chapter_num = unit_chap_num

        # Avoid stranding a heading alone at the end of a chunk when body follows
        if (
            is_heading_flag
            and has_fresh_unit
            and idx + 1 < len(units)
        ):
            next_body = units[idx + 1][0]
            if current_len + 2 + len(unit_text) + 2 + len(next_body) > validated_size:
                flushed = flush_current()
                overlap = _extract_word_safe_overlap(flushed, validated_overlap)
                if overlap and len(overlap) + 2 + len(unit_text) <= validated_size:
                    current_parts = [overlap]
                    current_len = len(overlap)

        add_len = len(unit_text) if not current_parts else 2 + len(unit_text)
        if has_fresh_unit and current_len + add_len > validated_size:
            flushed = flush_current()
            overlap = _extract_word_safe_overlap(flushed, validated_overlap)
            if overlap and len(overlap) + 2 + len(unit_text) <= validated_size:
                current_parts = [overlap]
                current_len = len(overlap)
        elif not has_fresh_unit and current_parts and current_len + add_len > validated_size:
            # Overlap prefix cannot fit alongside this unit; drop overlap so unit fits cleanly
            current_parts = []
            current_len = 0

        current_parts.append(unit_text)
        current_len = sum(len(p) for p in current_parts) + 2 * (len(current_parts) - 1)
        has_fresh_unit = True

    if has_fresh_unit:
        flush_current()

    meta = dict(document_metadata or {})
    base_extra_meta = dict(meta.get("extra_metadata") or {})
    base_extra_meta.update(
        {
            "chunk_size": validated_size,
            "chunk_overlap": validated_overlap,
        }
    )

    # Track active non-TOC chapter heading sequentially across generated chunks
    chapter_spans = _detect_chapter_spans(normalized)
    extracted_chapters = extract_document_chapters(normalized)
    title_by_num = {c["chapter_number"].lower(): c["chapter_title"] for c in extracted_chapters}
    active_chapter: str | None = None
    active_chapter_num: str | None = None
    span_idx = 0
    cursor = 0

    results: list[dict[str, Any]] = []
    for chunk_text in raw_chunks:
        cleaned = _strip_invisible_chars(chunk_text).strip()
        if not cleaned:
            continue

        # Advance active chapter using non-TOC body headings inside this chunk
        chunk_lines = [l.strip() for l in cleaned.split("\n") if l.strip()]
        chunk_heading_matches: list[dict[str, str]] = []
        for l_idx, line in enumerate(chunk_lines):
            parsed = parse_chapter_heading(line)
            if parsed is not None:
                next_line = chunk_lines[l_idx + 1] if l_idx + 1 < len(chunk_lines) else ""
                if not re.fullmatch(r"\d{1,4}", next_line):
                    chunk_heading_matches.append(parsed)

        if chunk_heading_matches:
            chosen = chunk_heading_matches[-1]
            active_chapter_num = chosen["chapter_number"]
            active_chapter = title_by_num.get(active_chapter_num.lower(), chosen["chapter_title"])
        elif chapter_spans:
            pos = _strip_invisible_chars(normalized).find(cleaned[: min(60, len(cleaned))], cursor)
            if pos >= 0:
                cursor = pos
                while span_idx < len(chapter_spans) and chapter_spans[span_idx][0] <= pos:
                    chosen = chapter_spans[span_idx][1]
                    active_chapter_num = chosen["chapter_number"]
                    active_chapter = title_by_num.get(active_chapter_num.lower(), chosen["chapter_title"])
                    span_idx += 1

        chunk_meta = dict(base_extra_meta)
        if active_chapter:
            chunk_meta["chapter"] = active_chapter
        if active_chapter_num:
            chunk_meta["chapter_number"] = active_chapter_num

        results.append(
            {
                "chunk_index": len(results),
                "chunk_text": cleaned,
                "char_count": len(cleaned),
                "word_count": len(cleaned.split()),
                "document_id": meta.get("document_id"),
                "class_id": meta.get("class_id"),
                "subject_id": meta.get("subject_id"),
                "curriculum_id": meta.get("curriculum_id"),
                "document_type": meta.get("document_type"),
                "document_role": meta.get("document_role"),
                "original_filename": meta.get("original_filename"),
                "metadata": chunk_meta,
            }
        )
    return results


def _has_document_chapters_table(conn: sqlite3.Connection) -> bool:
    return bool(
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='document_chapters';"
        ).fetchone()
    )


def clear_document_chunks(conn: sqlite3.Connection, doc_id: int) -> None:
    """Remove all stored chunks and chapter entries for a document."""
    conn.execute("DELETE FROM document_chunks WHERE document_id = ?;", (doc_id,))
    if _has_document_chapters_table(conn):
        conn.execute("DELETE FROM document_chapters WHERE document_id = ?;", (doc_id,))


def sync_document_chapters(
    conn: sqlite3.Connection,
    doc_id: int,
    extracted_text: str | None = None,
) -> list[dict[str, Any]]:
    """Extract chapters from document text and persist them in document_chapters with chunk counts."""
    if not _has_document_chapters_table(conn):
        return []

    row = conn.execute(
        """
        SELECT
            d.id,
            d.class_id,
            d.subject_id,
            d.curriculum_id,
            COALESCE(dc.document_role, 'supplementary') AS document_role,
            COALESCE(dc.extracted_text, '') AS extracted_text
        FROM documents AS d
        LEFT JOIN document_contents AS dc ON dc.document_id = d.id
        WHERE d.id = ?;
        """,
        (doc_id,),
    ).fetchone()
    if row is None:
        return []

    text = extracted_text if extracted_text is not None else str(row["extracted_text"] or "")
    chapters = extract_document_chapters(text)

    # Count stored chunks mapped to each normalized chapter label or number
    chunk_rows = conn.execute(
        "SELECT metadata_json FROM document_chunks WHERE document_id = ?;",
        (doc_id,),
    ).fetchall()
    counts_by_num: dict[str, int] = {}
    counts_by_label: dict[str, int] = {}
    for ch in chunk_rows:
        try:
            meta = json.loads(ch["metadata_json"] or "{}")
        except (TypeError, json.JSONDecodeError):
            meta = {}
        if not isinstance(meta, dict):
            continue
        c_num = str(meta.get("chapter_number") or "").strip().lower()
        c_lbl = re.sub(r"\s+", " ", str(meta.get("chapter") or "").lower()).strip()
        if c_num:
            counts_by_num[c_num] = counts_by_num.get(c_num, 0) + 1
        if c_lbl:
            counts_by_label[c_lbl] = counts_by_label.get(c_lbl, 0) + 1

    conn.execute("DELETE FROM document_chapters WHERE document_id = ?;", (doc_id,))
    for item in chapters:
        num_key = str(item["chapter_number"]).lower()
        lbl_key = item["normalized_label"]
        cnt = counts_by_label.get(lbl_key) or counts_by_num.get(num_key, 0)
        conn.execute(
            """
            INSERT INTO document_chapters (
                document_id,
                class_id,
                subject_id,
                curriculum_id,
                chapter_number,
                chapter_title,
                normalized_label,
                document_role,
                sort_order,
                chunk_count
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                doc_id,
                int(row["class_id"]),
                int(row["subject_id"]),
                int(row["curriculum_id"]),
                item["chapter_number"],
                item["chapter_title"],
                item["normalized_label"],
                row["document_role"],
                int(item["sort_order"]),
                int(cnt),
            ),
        )
    return chapters


def list_document_chunks(
    conn: sqlite3.Connection, doc_id: int
) -> list[dict[str, Any]]:
    """Return ordered chunks and preserved metadata for an existing document."""
    doc_exists = conn.execute(
        "SELECT 1 FROM documents WHERE id = ?;", (doc_id,)
    ).fetchone()
    if doc_exists is None:
        raise NotFoundError(f"Document with id {doc_id} was not found.")

    rows = conn.execute(
        """
        SELECT
            id,
            chunk_uid,
            document_id,
            class_id,
            subject_id,
            curriculum_id,
            document_type,
            document_role,
            original_filename,
            chunk_index,
            chunk_text,
            char_count,
            word_count,
            metadata_json,
            created_at,
            updated_at
        FROM document_chunks
        WHERE document_id = ?
        ORDER BY chunk_index ASC;
        """,
        (doc_id,),
    ).fetchall()

    items: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        raw_meta = item.pop("metadata_json", "{}") or "{}"
        try:
            item["metadata"] = json.loads(raw_meta)
        except (TypeError, json.JSONDecodeError):
            item["metadata"] = {}
        items.append(item)
    return items


def chunk_and_store_document(
    conn: sqlite3.Connection,
    doc_id: int,
    *,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
) -> list[dict[str, Any]]:
    """Chunk a processed document's extracted text and persist chunks in SQLite."""
    validated_size, validated_overlap = validate_chunking_params(
        chunk_size, chunk_overlap
    )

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
            d.file_format,
            d.page_count,
            d.processing_status,
            COALESCE(dc.extracted_text, '') AS extracted_text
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
        raise NotFoundError(f"Document with id {doc_id} was not found.")

    if row["processing_status"] != "Processed" or not str(row["extracted_text"]).strip():
        raise ValidationError(
            "Only processed documents with non-empty extracted text can be chunked."
        )

    doc_metadata = {
        "document_id": int(row["id"]),
        "class_id": int(row["class_id"]),
        "subject_id": int(row["subject_id"]),
        "curriculum_id": int(row["curriculum_id"]),
        "document_type": row["document_type"],
        "document_role": row["document_role"],
        "original_filename": row["original_filename"],
        "extra_metadata": {
            "class_name": row["class_name"],
            "subject_name": row["subject_name"],
            "curriculum_code": row["curriculum_code"],
            "academic_year": row["academic_year"],
            "edition": row["edition"],
            "file_format": row["file_format"],
            "page_count": int(row["page_count"]),
        },
    }

    chunks = split_text_into_chunks(
        row["extracted_text"],
        chunk_size=validated_size,
        chunk_overlap=validated_overlap,
        document_metadata=doc_metadata,
    )

    clear_document_chunks(conn, doc_id)
    for chunk in chunks:
        chunk_uid = f"doc_{doc_id}_chunk_{chunk['chunk_index']}"
        conn.execute(
            """
            INSERT INTO document_chunks (
                chunk_uid,
                document_id,
                class_id,
                subject_id,
                curriculum_id,
                document_type,
                document_role,
                original_filename,
                chunk_index,
                chunk_text,
                char_count,
                word_count,
                metadata_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                chunk_uid,
                doc_id,
                chunk["class_id"],
                chunk["subject_id"],
                chunk["curriculum_id"],
                chunk["document_type"],
                chunk["document_role"],
                chunk["original_filename"],
                chunk["chunk_index"],
                chunk["chunk_text"],
                chunk["char_count"],
                chunk["word_count"],
                json.dumps(chunk["metadata"]),
            ),
        )

    sync_document_chapters(conn, doc_id, row["extracted_text"])
    conn.commit()
    logger.info(
        "Generated %s chunks for document id=%s (size=%s, overlap=%s)",
        len(chunks),
        doc_id,
        validated_size,
        validated_overlap,
    )
    return list_document_chunks(conn, doc_id)


def backfill_missing_chunks(
    conn: sqlite3.Connection,
    *,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
) -> int:
    """Generate chunks for already-Processed documents that lack persisted chunks."""
    rows = conn.execute(
        """
        SELECT d.id
        FROM documents AS d
        INNER JOIN document_contents AS dc ON dc.document_id = d.id
        WHERE d.processing_status = 'Processed'
          AND TRIM(COALESCE(dc.extracted_text, '')) != ''
          AND NOT EXISTS (
              SELECT 1 FROM document_chunks AS ch WHERE ch.document_id = d.id
          )
        ORDER BY d.id ASC;
        """
    ).fetchall()

    backfilled = 0
    for row in rows:
        doc_id = int(row["id"])
        chunk_and_store_document(
            conn,
            doc_id,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
        )
        backfilled += 1
    return backfilled


def backfill_missing_chapters(
    conn: sqlite3.Connection,
    *,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
) -> int:
    """Re-chunk or sync chapter metadata for Processed documents lacking document_chapters rows."""
    if not _has_document_chapters_table(conn):
        return 0
    rows = conn.execute(
        """
        SELECT d.id
        FROM documents AS d
        INNER JOIN document_contents AS dc ON dc.document_id = d.id
        WHERE d.processing_status = 'Processed'
          AND TRIM(COALESCE(dc.extracted_text, '')) != ''
          AND NOT EXISTS (
              SELECT 1 FROM document_chapters AS ch WHERE ch.document_id = d.id
          )
        ORDER BY d.id ASC;
        """
    ).fetchall()
    updated = 0
    for row in rows:
        doc_id = int(row["id"])
        # Re-chunk so existing chunks also acquire chapter/chapter_number metadata if absent
        existing_sample = conn.execute(
            "SELECT metadata_json FROM document_chunks WHERE document_id = ? LIMIT 1;",
            (doc_id,),
        ).fetchone()
        has_chapter_meta = False
        if existing_sample is not None:
            try:
                m = json.loads(existing_sample["metadata_json"] or "{}")
                has_chapter_meta = isinstance(m, dict) and ("chapter" in m or "chapter_number" in m)
            except (TypeError, json.JSONDecodeError):
                has_chapter_meta = False
        if not has_chapter_meta:
            chunk_and_store_document(
                conn,
                doc_id,
                chunk_size=chunk_size,
                chunk_overlap=chunk_overlap,
            )
        else:
            sync_document_chapters(conn, doc_id)
            conn.commit()
        updated += 1
    return updated
