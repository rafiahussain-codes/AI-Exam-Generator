"""Document text extraction service for PDF, DOCX, and TXT files."""

from __future__ import annotations

import logging
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pymupdf
from docx import Document as DocxDocument

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class ExtractionResult:
    """Normalized outcome of extracting readable text from a stored document."""

    status: str  # 'Processed' | 'Requires Attention' | 'Failed'
    text: str = ""
    page_count: int = 0
    error_message: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


def _normalize_extracted_text(raw_text: str) -> str:
    """Normalize line endings and collapse excessive blank lines cleanly."""
    normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in normalized.split("\n")]
    return "\n".join(lines).strip()


def _extract_pdf(file_path: Path) -> ExtractionResult:
    """Extract text page-by-page from a PDF using PyMuPDF."""
    try:
        with pymupdf.open(str(file_path)) as doc:
            if doc.is_encrypted and not doc.authenticate(""):
                return ExtractionResult(
                    status="Failed",
                    error_message="PDF file is password-protected and cannot be extracted.",
                )

            total_pages = len(doc)
            if total_pages == 0:
                return ExtractionResult(
                    status="Failed",
                    error_message="PDF file contains zero pages.",
                )

            page_texts: list[str] = []
            pages_with_text = 0
            for page in doc:
                text = (page.get_text("text") or "").strip()
                if text:
                    pages_with_text += 1
                    page_texts.append(text)

            combined = _normalize_extracted_text("\n\n".join(page_texts))
            if not combined:
                return ExtractionResult(
                    status="Requires Attention",
                    text="",
                    page_count=total_pages,
                    error_message=(
                        "No extractable text found in PDF. It may be a scanned or "
                        "image-based PDF (OCR is not enabled in Phase 4)."
                    ),
                    metadata={
                        "extractor": "PyMuPDF",
                        "pages_with_text": 0,
                        "likely_scanned": True,
                    },
                )

            return ExtractionResult(
                status="Processed",
                text=combined,
                page_count=total_pages,
                metadata={
                    "extractor": "PyMuPDF",
                    "pages_with_text": pages_with_text,
                    "likely_scanned": False,
                },
            )
    except Exception as exc:
        logger.warning("PDF extraction failed for %s: %s", file_path.name, exc)
        return ExtractionResult(
            status="Failed",
            error_message="Unable to read PDF file. The file may be corrupted or invalid.",
        )


def _extract_docx(file_path: Path) -> ExtractionResult:
    """Extract paragraph and table text from a DOCX file using python-docx."""
    try:
        with file_path.open("rb") as fh:
            doc = DocxDocument(fh)

        blocks: list[str] = []
        paragraph_count = 0
        for para in doc.paragraphs:
            cleaned = para.text.strip()
            if cleaned:
                paragraph_count += 1
                blocks.append(cleaned)

        table_count = len(doc.tables)
        for table in doc.tables:
            for row in table.rows:
                cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
                if cells:
                    blocks.append(" | ".join(cells))

        combined = _normalize_extracted_text("\n".join(blocks))
        if not combined:
            return ExtractionResult(
                status="Requires Attention",
                text="",
                page_count=0,
                error_message="DOCX file contains no readable paragraph or table text.",
                metadata={
                    "extractor": "python-docx",
                    "paragraph_count": 0,
                    "table_count": table_count,
                },
            )

        return ExtractionResult(
            status="Processed",
            text=combined,
            page_count=1,
            metadata={
                "extractor": "python-docx",
                "paragraph_count": paragraph_count,
                "table_count": table_count,
            },
        )
    except (zipfile.BadZipFile, Exception) as exc:
        logger.warning("DOCX extraction failed for %s: %s", file_path.name, exc)
        return ExtractionResult(
            status="Failed",
            error_message="Unable to read DOCX file. The file may be corrupted or invalid.",
        )


def _extract_txt(file_path: Path) -> ExtractionResult:
    """Extract plain text from a TXT file safely across common encodings."""
    try:
        raw_bytes = file_path.read_bytes()
    except OSError as exc:
        logger.warning("TXT read failed for %s: %s", file_path.name, exc)
        return ExtractionResult(
            status="Failed",
            error_message="Unable to read stored text file.",
        )

    if b"\x00" in raw_bytes:
        return ExtractionResult(
            status="Failed",
            error_message="Text file appears to contain binary data and cannot be processed.",
        )

    decoded: str | None = None
    used_encoding = "utf-8"
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            decoded = raw_bytes.decode(encoding)
            used_encoding = encoding
            break
        except UnicodeDecodeError:
            continue

    if decoded is None:
        return ExtractionResult(
            status="Failed",
            error_message="Unable to decode text file with supported character encodings.",
        )

    combined = _normalize_extracted_text(decoded)
    if not combined:
        return ExtractionResult(
            status="Requires Attention",
            text="",
            page_count=0,
            error_message="Text file contains no readable text content.",
            metadata={"extractor": "text", "encoding": used_encoding, "line_count": 0},
        )

    line_count = len(combined.splitlines())
    return ExtractionResult(
        status="Processed",
        text=combined,
        page_count=1,
        metadata={
            "extractor": "text",
            "encoding": used_encoding,
            "line_count": line_count,
        },
    )


def extract_text_from_file(file_path: Path, file_format: str) -> ExtractionResult:
    """Dispatch extraction by validated file format."""
    if not file_path.is_file():
        return ExtractionResult(
            status="Failed",
            error_message="Stored original document file could not be found.",
        )

    fmt = file_format.lower().strip()
    if fmt == "pdf":
        return _extract_pdf(file_path)
    if fmt == "docx":
        return _extract_docx(file_path)
    if fmt == "txt":
        return _extract_txt(file_path)

    return ExtractionResult(
        status="Failed",
        error_message=f"Unsupported file format '{file_format}'.",
    )
