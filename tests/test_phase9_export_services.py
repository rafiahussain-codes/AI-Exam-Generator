"""Phase 9 Stage 2 TDD unit & integration tests for DOCX, PDF, and Paper Export services."""

from __future__ import annotations

import copy
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import docx
import pymupdf

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app
from app.database import db_session
from app.services.exceptions import ApiError, NotFoundError, ValidationError
from app.services.paper_history_service import (
    create_generated_paper_record,
    create_paper_revision,
    get_paper,
    list_paper_revisions,
)
from app.services.paper_validation_service import acknowledge_paper_warnings, validate_paper_revision
from tests.test_phase8_4_question_editor import _sample_editor_paper_and_key


def _make_dense_student_paper_and_key(question_count: int = 24) -> tuple[dict, list[dict]]:
    paper, _ = _sample_editor_paper_and_key()
    paper["examination_title"] = "Class 9 Science Comprehensive Mid-Term"
    paper["general_instructions"] = "Attempt all questions carefully. Write neat and complete steps."
    paper["sections"] = [
        {
            "section_id": "SEC-A",
            "section_title": "Section A — Short Questions",
            "instructions": "Attempt all short questions.",
            "question_type": "short",
            "section_marks": question_count * 2,
        }
    ]
    questions = []
    ak = []
    for idx in range(1, question_count + 1):
        qid = f"Q{idx}"
        questions.append(
            {
                "question_id": qid,
                "question_number": idx,
                "section_id": "SEC-A",
                "question_type": "short",
                "question_text": (
                    f"Explain scientific principle #{idx} in cellular metabolism, energy transfer, "
                    f"and enzyme catalysis with one real biological example and balanced equation."
                ),
                "marks": 2,
                "difficulty_level": "Medium",
                "subquestions": [
                    {"label": "(a)", "question_text": f"Define term {idx}a.", "marks": 1},
                    {"label": "(b)", "question_text": f"Give example {idx}b.", "marks": 1},
                ],
                "source_document_id": 1,
                "source_chunk_id": f"c_{idx}",
                "source_reference": f"Chapter {idx}",
                "chapter": "Cell Biology",
                "topic": f"Topic {idx}",
            }
        )
        ak.append(
            {
                "question_id": qid,
                "question_number": idx,
                "section_id": "SEC-A",
                "question_type": "short",
                "marks": 2,
                "correct_answer": f"SECRET_AK_MARKER_{idx}_ANSWER",
                "subquestion_answers": [
                    {"label": "(a)", "marks": 1, "correct_answer": f"SUB_AK_{idx}_A"},
                    {"label": "(b)", "marks": 1, "correct_answer": f"SUB_AK_{idx}_B"},
                ],
            }
        )
    paper["total_marks"] = question_count * 2
    paper["questions"] = questions
    return paper, ak


def _extract_docx_all_text(docx_path: Path) -> str:
    doc = docx.Document(str(docx_path))
    parts: list[str] = []
    for p in doc.paragraphs:
        if p.text:
            parts.append(p.text)
    for t in doc.tables:
        for row in t.rows:
            for cell in row.cells:
                if cell.text:
                    parts.append(cell.text)
    for sec in doc.sections:
        for p in sec.header.paragraphs:
            if p.text:
                parts.append(p.text)
        for p in sec.footer.paragraphs:
            if p.text:
                parts.append(p.text)
    return "\n".join(parts)


class Phase9Stage2DocxExportUnitTestCase(unittest.TestCase):
    """Unit tests for python-docx editable A4 Word export service."""

    def test_docx_student_and_answer_key_isolation_a4_and_urdu_rtl(self) -> None:
        from app.services.docx_export_service import (
            render_answer_key_docx,
            render_student_paper_docx,
        )
        from app.services.template_schema import build_default_template_config

        paper, ak = _sample_editor_paper_and_key()
        paper["general_instructions"] = "تمام سوالات لازمی ہیں۔ Use blue or black ink."
        paper["questions"][2]["question_text"] = "اردو عبارت اور English grammar کے بنیادی اصول واضح کریں۔"
        paper["questions"][2]["subquestions"] = [
            {"label": "(a)", "question_text": "پہلا حصہ واضح کریں۔", "marks": 2},
            {"label": "(b)", "question_text": "Define clause.", "marks": 2},
        ]
        for entry in ak:
            entry["correct_answer"] = f"SECRET_AK_DOCX_999 :: {entry['correct_answer']}"

        tpl_cfg = build_default_template_config()
        branding = {"school_name": "ALAMS SCHOOLING PAKISTAN", "address": "Lahore", "contact_information": "042-111"}
        subject_cfg = {"code": "URD", "name": "Urdu", "text_direction": "rtl"}

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            stu_path = Path(tmp) / "student.docx"
            ak_path = Path(tmp) / "answer_key.docx"

            stu_meta = render_student_paper_docx(
                student_paper=paper,
                output_path=stu_path,
                template_config=tpl_cfg,
                branding=branding,
                subject_config=subject_cfg,
                paper_meta={"class_name": "Class 9", "subject_name": "Urdu", "academic_session": "2026-2027", "total_marks": 10, "time_allowed": 45},
                target_a4_pages=2,
            )
            ak_meta = render_answer_key_docx(
                answer_key=ak,
                output_path=ak_path,
                template_config=tpl_cfg,
                branding=branding,
                subject_config=subject_cfg,
                paper_meta={"title": paper["examination_title"], "class_name": "Class 9", "subject_name": "Urdu", "academic_session": "2026-2027", "total_marks": 10},
            )

            self.assertTrue(stu_path.is_file())
            self.assertTrue(ak_path.is_file())
            # Honest DOCX page-count verification: python-docx alone cannot verify actual rendered pages
            self.assertFalse(stu_meta["page_count_verified"])
            self.assertIsNone(stu_meta["actual_page_count"])
            self.assertEqual(stu_meta["page_size"], "A4")
            self.assertEqual(ak_meta["page_size"], "A4")

            # Verify A4 page dimensions in mm (~210 x 297 mm)
            stu_doc = docx.Document(str(stu_path))
            self.assertAlmostEqual(stu_doc.sections[0].page_width.mm, 210.0, delta=1.0)
            self.assertAlmostEqual(stu_doc.sections[0].page_height.mm, 297.0, delta=1.0)

            # Verify RTL bidi XML exists on Urdu paragraphs without corrupting English text
            xml_str = stu_doc.element.xml
            self.assertIn("w:bidi", xml_str)

            stu_text = _extract_docx_all_text(stu_path)
            self.assertIn("ALAMS SCHOOLING PAKISTAN", stu_text)
            self.assertIn("اردو عبارت", stu_text)
            self.assertIn("English grammar", stu_text)
            self.assertIn("(a)", stu_text)
            self.assertIn("(b)", stu_text)
            self.assertNotIn("SECRET_AK_DOCX_999", stu_text)

            ak_text = _extract_docx_all_text(ak_path)
            self.assertIn("ALAMS SCHOOLING PAKISTAN", ak_text)
            self.assertIn("SECRET_AK_DOCX_999", ak_text)


class Phase9Stage2PdfExportUnitTestCase(unittest.TestCase):
    """Unit tests for Edge-rendered A4 PDF export verified with PyMuPDF."""

    def test_pdf_a4_dimensions_urdu_rtl_isolation_and_overflow_warning(self) -> None:
        from app.services.pdf_export_service import (
            find_pdf_browser_executable,
            render_answer_key_pdf,
            render_student_paper_pdf,
        )
        from app.services.template_schema import build_default_template_config

        if not find_pdf_browser_executable():
            self.skipTest("Microsoft Edge / Chrome not installed for headless PDF rendering.")

        tpl_cfg = build_default_template_config()
        branding = {"school_name": "ALAMS SCHOOLING PAKISTAN", "address": "Lahore", "contact_information": "042-111"}

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            # 1) Dense 24-question paper targeting 1 A4 page -> must trigger overflow warning without dropping questions
            dense_paper, dense_ak = _make_dense_student_paper_and_key(24)
            dense_pdf = Path(tmp) / "dense_1page.pdf"
            dense_meta = render_student_paper_pdf(
                student_paper=dense_paper,
                output_path=dense_pdf,
                template_config=tpl_cfg,
                branding=branding,
                subject_config={"code": "SCI", "name": "Science", "text_direction": "ltr"},
                paper_meta={"class_name": "Class 9", "subject_name": "Science", "academic_session": "2026-2027", "total_marks": 48, "time_allowed": 90},
                target_a4_pages=1,
            )
            self.assertTrue(dense_meta["page_count_verified"])
            self.assertGreater(dense_meta["actual_page_count"], 1)
            self.assertIn(
                "Your paper requires more pages than the selected page count.",
                dense_meta["pagination_warning"],
            )
            self.assertGreaterEqual(dense_meta["applied_font_pt"], 9.5)

            with pymupdf.open(str(dense_pdf)) as doc:
                self.assertEqual(doc.page_count, dense_meta["actual_page_count"])
                # A4 in points ~ 595 x 842
                self.assertAlmostEqual(doc[0].rect.width, 595.0, delta=4.0)
                self.assertAlmostEqual(doc[0].rect.height, 842.0, delta=4.0)
                all_txt = "\n".join(page.get_text() for page in doc)
                # Every question Q1..Q24 preserved, zero answer-key leakage
                self.assertIn("principle #1 ", all_txt)
                self.assertIn("principle #24 ", all_txt)
                self.assertNotIn("SECRET_AK_MARKER_", all_txt)

            # 2) Separate Answer Key PDF paginates independently & contains answers
            ak_pdf = Path(tmp) / "dense_ak.pdf"
            ak_meta = render_answer_key_pdf(
                answer_key=dense_ak,
                output_path=ak_pdf,
                template_config=tpl_cfg,
                branding=branding,
                subject_config={"code": "SCI", "name": "Science", "text_direction": "ltr"},
                paper_meta={"title": dense_paper["examination_title"], "class_name": "Class 9", "subject_name": "Science", "academic_session": "2026-2027", "total_marks": 48},
            )
            self.assertTrue(ak_meta["page_count_verified"])
            self.assertGreaterEqual(ak_meta["actual_page_count"], 1)
            with pymupdf.open(str(ak_pdf)) as ak_doc:
                ak_txt = "\n".join(page.get_text() for page in ak_doc)
                self.assertIn("SECRET_AK_MARKER_1_ANSWER", ak_txt)
                self.assertIn("SECRET_AK_MARKER_24_ANSWER", ak_txt)

            # 3) Urdu RTL mixed-language PDF under Automatic Pagination
            urdu_paper, _ = _sample_editor_paper_and_key()
            urdu_paper["general_instructions"] = "تمام سوالات لازمی ہیں۔"
            urdu_paper["questions"][2]["question_text"] = "اردو عبارت اور English grammar کے بنیادی اصول واضح کریں۔"
            urdu_pdf = Path(tmp) / "urdu_auto.pdf"
            urdu_meta = render_student_paper_pdf(
                student_paper=urdu_paper,
                output_path=urdu_pdf,
                template_config=tpl_cfg,
                branding=branding,
                subject_config={"code": "URD", "name": "Urdu", "text_direction": "rtl"},
                paper_meta={"class_name": "Class 9", "subject_name": "Urdu", "academic_session": "2026-2027", "total_marks": 10, "time_allowed": 45},
                target_a4_pages=None,
            )
            self.assertEqual(urdu_meta["pagination_warning"], "")
            self.assertEqual(urdu_meta["actual_page_count"], 1)
            with pymupdf.open(str(urdu_pdf)) as udoc:
                utxt = udoc[0].get_text()
                self.assertIn("English grammar", utxt)
                self.assertIn("اردو عبارت", utxt)


class Phase9Stage2PaperExportOrchestrationTestCase(unittest.TestCase):
    """Integration tests for paper_export_service: readiness, exact revision, storage safety, and DB persistence."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(self.temp_dir.name)
        self.db_path = base / "database" / "test_p9_s2.db"
        self.storage_dir = base / "storage"
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": self.db_path,
                "STORAGE_DIR": self.storage_dir,
                "VECTOR_STORE_DIR": base / "vector_store",
                "CHROMA_ANONYMIZED_TELEMETRY": False,
                "AUTO_INDEX_ON_UPLOAD": False,
            }
        )
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _seed_paper_two_revisions(self) -> int:
        subs = self.client.get("/api/subjects").get_json()["data"]
        sci = next(s for s in subs if s["code"] == "SCI")
        classes = self.client.get("/api/classes").get_json()["data"]
        c9 = next(c for c in classes if c["grade_level"] == 9)
        paper, ak = _sample_editor_paper_and_key()
        # Clear Q4 source provenance so Rev 1 has a warning until acknowledged
        paper["subject_name"] = sci["name"]
        paper["examination_title"] = "Rev 1 Science Title"
        with db_session(self.db_path) as conn:
            created = create_generated_paper_record(
                conn,
                title=paper["examination_title"],
                total_marks=paper["total_marks"],
                time_allowed=paper["time_allowed_minutes"],
                student_paper=paper,
                answer_key=ak,
                class_id=c9["id"],
                subject_id=sci["id"],
            )
            pid = int(created["id"])
            validate_paper_revision(conn, pid, revision_number=1, include_ai_review=False)
            # Create Rev 2 with updated title and make Rev 2 ready; leave Rev 1 unacknowledged
            p2 = copy.deepcopy(paper)
            p2["examination_title"] = "Rev 2 Ready Science Title"
            create_paper_revision(
                conn,
                pid,
                {"paper": p2, "answer_key": ak, "change_source": "manual_edit", "title": "Rev 2 Ready Science Title"},
            )
            rep2 = validate_paper_revision(conn, pid, revision_number=2, include_ai_review=False)
            warn_ids = [i["issue_id"] for i in rep2["issues"] if i["severity"] == "warning"]
            acknowledge_paper_warnings(conn, pid, warn_ids, revision_number=2)
            return pid

    def test_readiness_blocking_exact_revision_and_safe_exports_persistence(self) -> None:
        from app.services.paper_export_service import (
            export_paper_document,
            get_export_download_file,
            list_paper_exports,
        )

        pid = self._seed_paper_two_revisions()
        with db_session(self.db_path) as conn:
            # 1) Rev 1 has unacknowledged warnings -> blocked even though Rev 2 is export-ready!
            with self.assertRaises(ApiError) as blocked_ctx:
                export_paper_document(
                    conn,
                    pid,
                    revision_number=1,
                    export_format="docx",
                    document_type="student_paper",
                    storage_dir=self.storage_dir,
                )
            self.assertEqual(blocked_ctx.exception.status_code, 422)

            # 2) Acknowledge Rev 1 warning -> export Rev 1 must export Rev 1's title, NOT Rev 2!
            rep1 = validate_paper_revision(conn, pid, revision_number=1, include_ai_review=False)
            w1 = [i["issue_id"] for i in rep1["issues"] if i["severity"] == "warning"]
            acknowledge_paper_warnings(conn, pid, w1, revision_number=1)

            exp_rev1 = export_paper_document(
                conn,
                pid,
                revision_number=1,
                export_format="docx",
                document_type="student_paper",
                storage_dir=self.storage_dir,
            )
            self.assertEqual(exp_rev1["revision_number"], 1)
            self.assertNotIn("storage", str(exp_rev1))  # No internal filesystem path exposed
            dl_path1, _, _ = get_export_download_file(conn, pid, exp_rev1["export_uid"], self.storage_dir)
            rev1_txt = _extract_docx_all_text(dl_path1)
            self.assertIn("Rev 1 Science Title", rev1_txt)
            self.assertNotIn("Rev 2 Ready Science Title", rev1_txt)

            # 3) Export Rev 2 Answer Key as DOCX & Rev 2 Student Paper as PDF
            exp_rev2_ak = export_paper_document(
                conn,
                pid,
                revision_number=2,
                export_format="docx",
                document_type="answer_key",
                storage_dir=self.storage_dir,
            )
            self.assertEqual(exp_rev2_ak["document_type"], "answer_key")

            exp_rev2_pdf = export_paper_document(
                conn,
                pid,
                revision_number=2,
                export_format="pdf",
                document_type="student_paper",
                storage_dir=self.storage_dir,
            )
            self.assertTrue(exp_rev2_pdf["page_count_verified"])
            self.assertEqual(exp_rev2_pdf["actual_page_count"], 1)

            exports_list = list_paper_exports(conn, pid)
            self.assertEqual(len(exports_list), 3)
            self.assertEqual(len(list_paper_revisions(conn, pid)), 2)

            # 4) Blocking validation error (marks mismatch) blocks export cleanly
            bad_p = copy.deepcopy(get_paper(conn, pid)["paper"])
            bad_p["total_marks"] = 999
            create_paper_revision(
                conn,
                pid,
                {"paper": bad_p, "change_source": "manual_edit", "total_marks": 999},
            )
            with self.assertRaises(ApiError) as err_ctx:
                export_paper_document(
                    conn,
                    pid,
                    revision_number=3,
                    export_format="pdf",
                    document_type="student_paper",
                    storage_dir=self.storage_dir,
                )
            self.assertEqual(err_ctx.exception.status_code, 422)
            self.assertIn("blocking validation error", err_ctx.exception.message.lower())

            # 4) Invalid format / document_type / missing revision / path traversal fail cleanly
            with self.assertRaises(ValidationError):
                export_paper_document(conn, pid, revision_number=2, export_format="txt", document_type="student_paper", storage_dir=self.storage_dir)
            with self.assertRaises(ValidationError):
                export_paper_document(conn, pid, revision_number=2, export_format="docx", document_type="both", storage_dir=self.storage_dir)
            with self.assertRaises(NotFoundError):
                export_paper_document(conn, pid, revision_number=99, export_format="docx", document_type="student_paper", storage_dir=self.storage_dir)
            with self.assertRaises(NotFoundError):
                get_export_download_file(conn, pid, "../etc/passwd", self.storage_dir)
