"""Phase 4 Document Management API, storage, and text extraction tests."""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from pathlib import Path

import pymupdf
from docx import Document as DocxDocument

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app


def _build_pdf_bytes(text: str | None) -> bytes:
    """Generate an in-memory PDF with optional text using PyMuPDF."""
    doc = pymupdf.open()
    page = doc.new_page()
    if text:
        page.insert_text((72, 72), text)
    else:
        # Draw a rectangle so the PDF is valid but has no extractable text
        page.draw_rect(pymupdf.Rect(50, 50, 150, 150))
    data = doc.tobytes()
    doc.close()
    return data


def _build_docx_bytes(paragraphs: list[str], table_rows: list[list[str]] | None = None) -> bytes:
    """Generate an in-memory DOCX document using python-docx."""
    doc = DocxDocument()
    for para in paragraphs:
        doc.add_paragraph(para)
    if table_rows:
        table = doc.add_table(rows=len(table_rows), cols=len(table_rows[0]))
        for r_idx, row in enumerate(table_rows):
            for c_idx, val in enumerate(row):
                table.cell(r_idx, c_idx).text = val
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


class Phase4DocumentsTestCase(unittest.TestCase):
    """Verify document upload, storage, extraction, filtering, replace, reprocess, and delete."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_root = Path(self.temp_dir.name)
        self.test_db_path = self.temp_root / "database" / "test_examcraft.db"
        self.test_storage_dir = self.temp_root / "storage"
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": self.test_db_path,
                "STORAGE_DIR": self.test_storage_dir,
                "MAX_UPLOAD_SIZE_MB": 5,
                "MAX_CONTENT_LENGTH": 5 * 1024 * 1024,
            }
        )
        self.client = self.app.test_client()
        self.refs = self._get_reference_ids()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _get_reference_ids(self) -> dict[str, int]:
        classes = self.client.get("/api/classes").get_json()["data"]
        class_9 = next(c for c in classes if c["grade_level"] == 9)
        class_1 = next(c for c in classes if c["grade_level"] == 1)

        subjects_9 = self.client.get(
            f"/api/classes/{class_9['id']}/subjects"
        ).get_json()["data"]
        math = next(s for s in subjects_9 if s["code"] == "MATH")

        curricula = self.client.get("/api/curricula").get_json()["data"]
        pctb = next(c for c in curricula if c["short_code"] == "PCTB")

        return {
            "class_9_id": class_9["id"],
            "class_1_id": class_1["id"],
            "math_id": math["id"],
            "pctb_id": pctb["id"],
        }

    def _upload(
        self,
        *,
        filename: str,
        content: bytes,
        document_type: str = "Syllabus",
        class_id: int | None = None,
        subject_id: int | None = None,
        curriculum_id: int | None = None,
        academic_year: str = "2026-2027",
        edition: str = "PCTB Revised",
    ):
        data = {
            "class_id": str(class_id if class_id is not None else self.refs["class_9_id"]),
            "subject_id": str(subject_id if subject_id is not None else self.refs["math_id"]),
            "curriculum_id": str(curriculum_id if curriculum_id is not None else self.refs["pctb_id"]),
            "document_type": document_type,
            "academic_year": academic_year,
            "edition": edition,
            "file": (io.BytesIO(content), filename),
        }
        return self.client.post(
            "/api/documents", data=data, content_type="multipart/form-data"
        )

    def test_valid_pdf_docx_txt_upload_and_extraction_and_roles(self) -> None:
        # 1. Syllabus PDF upload
        pdf_bytes = _build_pdf_bytes("Unit 1: Matrices and Determinants\nUnit 2: Real Numbers")
        pdf_resp = self._upload(
            filename="class9_math_syllabus.pdf",
            content=pdf_bytes,
            document_type="Syllabus",
        )
        self.assertEqual(pdf_resp.status_code, 201)
        pdf_doc = pdf_resp.get_json()["data"]
        self.assertEqual(pdf_doc["processing_status"], "Processed")
        self.assertEqual(pdf_doc["document_role"], "syllabus_source")
        self.assertEqual(pdf_doc["page_count"], 1)
        self.assertIn("Matrices and Determinants", pdf_doc["extracted_text"])
        self.assertNotIn("stored_filename", pdf_doc)

        # 2. Textbook DOCX upload
        docx_bytes = _build_docx_bytes(
            ["Chapter 1: Matrices and Determinants"],
            [["Topic", "Marks Weightage"], ["1.1 Introduction", "6"]],
        )
        docx_resp = self._upload(
            filename="class9_math_textbook.docx",
            content=docx_bytes,
            document_type="Textbook",
        )
        self.assertEqual(docx_resp.status_code, 201)
        docx_doc = docx_resp.get_json()["data"]
        self.assertEqual(docx_doc["processing_status"], "Processed")
        self.assertEqual(docx_doc["document_role"], "content_source")
        self.assertIn("1.1 Introduction | 6", docx_doc["extracted_text"])

        # 3. Notes TXT upload with path traversal filename attempt
        txt_resp = self._upload(
            filename="../../unsafe_notes.txt",
            content="Quadratic equations summary notes.".encode("utf-8"),
            document_type="Notes",
        )
        self.assertEqual(txt_resp.status_code, 201)
        txt_doc = txt_resp.get_json()["data"]
        self.assertEqual(txt_doc["original_filename"], "unsafe_notes.txt")
        self.assertEqual(txt_doc["processing_status"], "Processed")
        self.assertEqual(txt_doc["document_role"], "supplementary")

        # Dashboard count reflects 3 uploaded documents
        stats = self.client.get("/api/dashboard/stats").get_json()["data"]
        self.assertEqual(stats["uploaded_documents"], 3)

        # Storage files exist on disk without binary in SQLite
        originals = list((self.test_storage_dir / "documents" / "originals").iterdir())
        extracted = list((self.test_storage_dir / "documents" / "extracted").iterdir())
        self.assertEqual(len(originals), 3)
        self.assertEqual(len(extracted), 3)

    def test_scanned_pdf_and_corrupted_file_status_handling(self) -> None:
        scanned_pdf = _build_pdf_bytes(None)
        scanned_resp = self._upload(
            filename="scanned_math.pdf",
            content=scanned_pdf,
            document_type="Textbook",
        )
        self.assertEqual(scanned_resp.status_code, 201)
        scanned_doc = scanned_resp.get_json()["data"]
        self.assertEqual(scanned_doc["processing_status"], "Requires Attention")
        self.assertIn("OCR is not enabled", scanned_doc["error_message"])

        corrupted_resp = self._upload(
            filename="broken.pdf",
            content=b"not-a-valid-pdf-header",
            document_type="Notes",
        )
        self.assertEqual(corrupted_resp.status_code, 201)
        corrupted_doc = corrupted_resp.get_json()["data"]
        self.assertEqual(corrupted_doc["processing_status"], "Failed")
        self.assertIn("corrupted or invalid", corrupted_doc["error_message"].lower())

    def test_invalid_file_and_metadata_validation_rejections(self) -> None:
        # Unsupported extension
        bad_ext = self._upload(
            filename="malware.exe",
            content=b"MZ12345",
            document_type="Notes",
        )
        self.assertEqual(bad_ext.status_code, 400)
        self.assertIn("file", bad_ext.get_json()["details"])

        # Empty 0-byte file
        empty_file = self._upload(
            filename="empty.txt",
            content=b"",
            document_type="Notes",
        )
        self.assertEqual(empty_file.status_code, 400)
        self.assertIn("file", empty_file.get_json()["details"])

        # Unmapped class-subject (Class 1 + Mathematics)
        unmapped = self._upload(
            filename="notes.txt",
            content=b"Sample content",
            class_id=self.refs["class_1_id"],
            document_type="Notes",
        )
        self.assertEqual(unmapped.status_code, 400)
        self.assertIn("subject_id", unmapped.get_json()["details"])

        # Missing document_type
        missing_type = self._upload(
            filename="notes.txt",
            content=b"Sample content",
            document_type="",
        )
        self.assertEqual(missing_type.status_code, 400)
        self.assertIn("document_type", missing_type.get_json()["details"])

    def test_list_filter_detail_replace_reprocess_and_delete(self) -> None:
        # Create an unrelated file in storage root to ensure deletion never touches it
        unrelated_file = self.test_storage_dir / "keep_me.txt"
        unrelated_file.parent.mkdir(parents=True, exist_ok=True)
        unrelated_file.write_text("unrelated", encoding="utf-8")

        up_resp = self._upload(
            filename="algebra_notes.txt",
            content=b"Initial algebra content",
            document_type="Notes",
            edition="First Edition",
        )
        self.assertEqual(up_resp.status_code, 201)
        doc_id = up_resp.get_json()["data"]["id"]

        # List & filter
        filtered = self.client.get(
            "/api/documents?search=algebra&document_type=Notes&processing_status=Processed"
        )
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual(len(filtered.get_json()["data"]), 1)

        no_match = self.client.get("/api/documents?document_type=Syllabus")
        self.assertEqual(no_match.status_code, 200)
        self.assertEqual(no_match.get_json()["data"], [])

        # Detail
        detail_resp = self.client.get(f"/api/documents/{doc_id}")
        self.assertEqual(detail_resp.status_code, 200)
        self.assertEqual(detail_resp.get_json()["data"]["extracted_text"], "Initial algebra content")

        # Reprocess
        reprocess_resp = self.client.post(f"/api/documents/{doc_id}/reprocess")
        self.assertEqual(reprocess_resp.status_code, 200)
        self.assertEqual(reprocess_resp.get_json()["data"]["processing_status"], "Processed")

        # Replace with a PDF
        replacement_pdf = _build_pdf_bytes("Updated Geometry Chapter 1")
        replace_resp = self.client.put(
            f"/api/documents/{doc_id}",
            data={
                "document_type": "Textbook",
                "edition": "Second Edition",
                "file": (io.BytesIO(replacement_pdf), "updated_geometry.pdf"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(replace_resp.status_code, 200)
        replaced = replace_resp.get_json()["data"]
        self.assertEqual(replaced["original_filename"], "updated_geometry.pdf")
        self.assertEqual(replaced["document_type"], "Textbook")
        self.assertEqual(replaced["document_role"], "content_source")
        self.assertIn("Updated Geometry Chapter 1", replaced["extracted_text"])

        # Only 1 original & 1 extracted file should remain after replacement
        originals = list((self.test_storage_dir / "documents" / "originals").iterdir())
        extracted = list((self.test_storage_dir / "documents" / "extracted").iterdir())
        self.assertEqual(len(originals), 1)
        self.assertEqual(len(extracted), 1)

        # Delete
        del_resp = self.client.delete(f"/api/documents/{doc_id}")
        self.assertEqual(del_resp.status_code, 200)
        self.assertEqual(self.client.get(f"/api/documents/{doc_id}").status_code, 404)

        originals_after = list((self.test_storage_dir / "documents" / "originals").iterdir())
        extracted_after = list((self.test_storage_dir / "documents" / "extracted").iterdir())
        self.assertEqual(originals_after, [])
        self.assertEqual(extracted_after, [])
        self.assertTrue(unrelated_file.exists())


if __name__ == "__main__":
    unittest.main()
