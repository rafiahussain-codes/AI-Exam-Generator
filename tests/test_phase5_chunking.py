"""Phase 5.1 Text Chunking unit and API integration tests."""

from __future__ import annotations

import io
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

import pymupdf

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app
from app.services.chunking_service import (
    DEFAULT_CHUNK_OVERLAP,
    DEFAULT_CHUNK_SIZE,
    split_text_into_chunks,
)
from app.services.exceptions import ValidationError


class ChunkingUnitTestCase(unittest.TestCase):
    """Verify paragraph-aware splitting, overlap, Unicode/Urdu, and metadata preservation."""

    def test_empty_and_whitespace_text_produce_no_chunks(self) -> None:
        self.assertEqual(split_text_into_chunks(""), [])
        self.assertEqual(split_text_into_chunks("   \n\n\t  \r\n "), [])

    def test_short_text_produces_single_chunk_with_metadata(self) -> None:
        meta = {
            "document_id": 7,
            "class_id": 9,
            "subject_id": 1,
            "curriculum_id": 1,
            "document_type": "Syllabus",
            "document_role": "syllabus_source",
            "original_filename": "math9_syllabus.pdf",
            "extra_metadata": {"academic_year": "2026-2027"},
        }
        chunks = split_text_into_chunks(
            "Unit 1: Matrices and Determinants.",
            document_metadata=meta,
        )
        self.assertEqual(len(chunks), 1)
        chunk = chunks[0]
        self.assertEqual(chunk["chunk_index"], 0)
        self.assertEqual(chunk["chunk_text"], "Unit 1: Matrices and Determinants.")
        self.assertEqual(chunk["document_id"], 7)
        self.assertEqual(chunk["class_id"], 9)
        self.assertEqual(chunk["subject_id"], 1)
        self.assertEqual(chunk["curriculum_id"], 1)
        self.assertEqual(chunk["document_type"], "Syllabus")
        self.assertEqual(chunk["document_role"], "syllabus_source")
        self.assertEqual(chunk["original_filename"], "math9_syllabus.pdf")
        self.assertEqual(chunk["metadata"]["academic_year"], "2026-2027")
        self.assertEqual(chunk["metadata"]["chunk_size"], DEFAULT_CHUNK_SIZE)
        self.assertEqual(chunk["metadata"]["chunk_overlap"], DEFAULT_CHUNK_OVERLAP)

    def test_long_text_and_paragraph_boundaries_and_word_integrity(self) -> None:
        para_a = "First paragraph covers linear equations and matrix operations in detail. " * 4
        para_b = "Second paragraph explains determinants, adjoint matrices, and Cramers rule. " * 4
        para_c = "Third paragraph introduces logarithms and scientific notation rules. " * 4
        text = f"Unit 1: Matrices\n\n{para_a.strip()}\n\nUnit 2: Logarithms\n\n{para_b.strip()}\n\n{para_c.strip()}"

        chunks = split_text_into_chunks(text, chunk_size=350, chunk_overlap=60)
        self.assertGreater(len(chunks), 2)

        for idx, chunk in enumerate(chunks):
            self.assertEqual(chunk["chunk_index"], idx)
            self.assertTrue(chunk["chunk_text"].strip())
            self.assertLessEqual(chunk["char_count"], 350)
            # Heading should not be stranded as the lone last line of a chunk
            self.assertFalse(chunk["chunk_text"].endswith("Unit 2: Logarithms"))

        # Check overlap: end of chunk[0] shares at least one whole word with start of chunk[1]
        tail_words = chunks[0]["chunk_text"].split()[-4:]
        head_text = chunks[1]["chunk_text"]
        self.assertTrue(any(word in head_text for word in tail_words))

    def test_chunk_overlap_does_not_split_words_mid_word(self) -> None:
        sentence = "alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mike november."
        long_text = " ".join([sentence] * 8)
        chunks = split_text_into_chunks(long_text, chunk_size=220, chunk_overlap=45)
        self.assertGreater(len(chunks), 2)

        valid_words = set(sentence.replace(".", "").split())
        for chunk in chunks:
            tokens = [tok.strip(".") for tok in chunk["chunk_text"].split()]
            for tok in tokens:
                self.assertIn(tok, valid_words)

    def test_unicode_and_urdu_text_chunking(self) -> None:
        urdu_para_1 = "باب اول: قالب اور ان کا مقطع۔ اس باب میں طالب علم قالب کی اقسام اور جمع تفریق سیکھیں گے۔"
        urdu_para_2 = "باب دوم: حقیقی اور مختلط اعداد۔ ناطق اور غیر ناطق اعداد کی تعریف اور خصوصیات بیان کی گئی ہیں۔"
        urdu_para_3 = "مشق 1.1: درج ذیل قالب کا مرتبہ معلوم کریں اور مساوی قالب کی نشاندہی کریں۔"
        text = f"{urdu_para_1}\n\n{urdu_para_2}\n\n{urdu_para_3}"

        chunks = split_text_into_chunks(text, chunk_size=140, chunk_overlap=30)
        self.assertGreaterEqual(len(chunks), 2)
        combined = " ".join(c["chunk_text"] for c in chunks)
        self.assertIn("قالب", combined)
        self.assertIn("حقیقی", combined)
        self.assertIn("مشق", combined)

    def test_invalid_chunking_params_raise_validation_error(self) -> None:
        with self.assertRaises(ValidationError):
            split_text_into_chunks("hello", chunk_size=0, chunk_overlap=0)
        with self.assertRaises(ValidationError):
            split_text_into_chunks("hello", chunk_size=100, chunk_overlap=100)
        with self.assertRaises(ValidationError):
            split_text_into_chunks("hello", chunk_size=100, chunk_overlap=-5)


class Phase5ChunkingApiIntegrationTestCase(unittest.TestCase):
    """Verify automatic chunk persistence, document roles, API endpoints, and cleanup."""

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
                "CHUNK_SIZE": 200,
                "CHUNK_OVERLAP": 40,
            }
        )
        self.client = self.app.test_client()
        self.refs = self._get_refs()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _get_refs(self) -> dict[str, int]:
        classes = self.client.get("/api/classes").get_json()["data"]
        class_9 = next(c for c in classes if c["grade_level"] == 9)
        subjects = self.client.get(
            f"/api/classes/{class_9['id']}/subjects"
        ).get_json()["data"]
        math = next(s for s in subjects if s["code"] == "MATH")
        curricula = self.client.get("/api/curricula").get_json()["data"]
        pctb = next(c for c in curricula if c["short_code"] == "PCTB")
        return {
            "class_9_id": class_9["id"],
            "math_id": math["id"],
            "pctb_id": pctb["id"],
        }

    def _upload_txt(self, filename: str, content: str, doc_type: str):
        return self.client.post(
            "/api/documents",
            data={
                "class_id": str(self.refs["class_9_id"]),
                "subject_id": str(self.refs["math_id"]),
                "curriculum_id": str(self.refs["pctb_id"]),
                "document_type": doc_type,
                "academic_year": "2026-2027",
                "edition": "PCTB 2026",
                "file": (io.BytesIO(content.encode("utf-8")), filename),
            },
            content_type="multipart/form-data",
        )

    def test_upload_creates_chunks_and_preserves_distinct_roles(self) -> None:
        syllabus_text = ("Syllabus Unit 1: Matrices and Determinants. " * 6).strip()
        textbook_text = ("Textbook Chapter 1 explains row and column matrices with solved examples. " * 6).strip()
        notes_text = "Quick formula sheet for determinant calculation."

        syl_resp = self._upload_txt("math9_syllabus.txt", syllabus_text, "Syllabus")
        tb_resp = self._upload_txt("math9_textbook.txt", textbook_text, "Textbook")
        notes_resp = self._upload_txt("math9_notes.txt", notes_text, "Notes")

        self.assertEqual(syl_resp.status_code, 201)
        self.assertEqual(tb_resp.status_code, 201)
        self.assertEqual(notes_resp.status_code, 201)

        syl_id = syl_resp.get_json()["data"]["id"]
        tb_id = tb_resp.get_json()["data"]["id"]
        notes_id = notes_resp.get_json()["data"]["id"]

        syl_chunks = self.client.get(f"/api/documents/{syl_id}/chunks").get_json()["data"]
        tb_chunks = self.client.get(f"/api/documents/{tb_id}/chunks").get_json()["data"]
        notes_chunks = self.client.get(f"/api/documents/{notes_id}/chunks").get_json()["data"]

        self.assertGreaterEqual(len(syl_chunks), 2)
        self.assertTrue(all(c["document_role"] == "syllabus_source" for c in syl_chunks))
        self.assertTrue(all(c["document_type"] == "Syllabus" for c in syl_chunks))
        self.assertTrue(all(c["original_filename"] == "math9_syllabus.txt" for c in syl_chunks))

        self.assertGreaterEqual(len(tb_chunks), 2)
        self.assertTrue(all(c["document_role"] == "content_source" for c in tb_chunks))

        self.assertEqual(len(notes_chunks), 1)
        self.assertEqual(notes_chunks[0]["document_role"], "supplementary")

        # Re-chunk endpoint with custom parameters
        rechunk_resp = self.client.post(
            f"/api/documents/{tb_id}/chunk",
            json={"chunk_size": 120, "chunk_overlap": 20},
        )
        self.assertEqual(rechunk_resp.status_code, 200)
        rechunked = rechunk_resp.get_json()["data"]
        self.assertGreater(len(rechunked), len(tb_chunks))
        self.assertEqual(rechunked[0]["metadata"]["chunk_size"], 120)

        # Invalid rechunk params rejected
        bad_rechunk = self.client.post(
            f"/api/documents/{tb_id}/chunk",
            json={"chunk_size": 100, "chunk_overlap": 150},
        )
        self.assertEqual(bad_rechunk.status_code, 400)

        # Deleting document cascades and removes its chunks from SQLite
        del_resp = self.client.delete(f"/api/documents/{syl_id}")
        self.assertEqual(del_resp.status_code, 200)
        self.assertEqual(self.client.get(f"/api/documents/{syl_id}/chunks").status_code, 404)

        conn = sqlite3.connect(self.test_db_path)
        remaining = conn.execute(
            "SELECT COUNT(*) FROM document_chunks WHERE document_id = ?;", (syl_id,)
        ).fetchone()[0]
        conn.close()
        self.assertEqual(remaining, 0)

    def test_replacing_with_scanned_pdf_clears_stale_chunks(self) -> None:
        up_resp = self._upload_txt("initial.txt", "Valid textbook text " * 20, "Textbook")
        doc_id = up_resp.get_json()["data"]["id"]
        self.assertGreater(
            len(self.client.get(f"/api/documents/{doc_id}/chunks").get_json()["data"]), 0
        )

        # Replace with empty-text scanned PDF
        pdf = pymupdf.open()
        page = pdf.new_page()
        page.draw_rect(pymupdf.Rect(10, 10, 100, 100))
        scanned_bytes = pdf.tobytes()
        pdf.close()

        rep_resp = self.client.put(
            f"/api/documents/{doc_id}",
            data={"file": (io.BytesIO(scanned_bytes), "scanned.pdf")},
            content_type="multipart/form-data",
        )
        self.assertEqual(rep_resp.status_code, 200)
        self.assertEqual(rep_resp.get_json()["data"]["processing_status"], "Requires Attention")

        chunks_after = self.client.get(f"/api/documents/{doc_id}/chunks").get_json()["data"]
        self.assertEqual(chunks_after, [])

        # Explicit /chunk call on non-processed document returns 400
        chunk_err = self.client.post(f"/api/documents/{doc_id}/chunk", json={})
        self.assertEqual(chunk_err.status_code, 400)


if __name__ == "__main__":
    unittest.main()
