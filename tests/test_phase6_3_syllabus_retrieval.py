"""Phase 6.3 TDD unit and integration tests for syllabus-aware retrieval."""

from __future__ import annotations

import io
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app
from app.services.embedding_service import clear_model_cache
from app.services.exam_generation_service import (
    ExamGenerationResult,
    generate_exam_with_syllabus_retrieval,
)
from app.services.exceptions import ValidationError
from app.services.llm_service import BaseLLMProvider, LLMGenerationRequest, LLMGenerationResponse, register_llm_provider
from app.services.prompt_templates import ReferenceContextChunk
from app.services.syllabus_retrieval_service import (
    SyllabusRetrievalBundle,
    pack_priority_context,
    retrieve_syllabus_aware_context,
)
from app.services.vector_store_service import clear_client_cache, get_chroma_client, get_or_create_collection
from tests.test_phase5_embeddings import _FakeSentenceTransformer


class _DeterministicAxisEncoder(_FakeSentenceTransformer):
    """Stub encoder mapping distinct topic keywords to distinct orthogonal directions for ChromaDB ranking."""

    def encode(self, sentences, *, batch_size=32, normalize_embeddings=True, show_progress_bar=False):
        vecs = []
        for s in sentences:
            low = str(s).lower()
            v = [0.0] * self.dimension
            if "rational" in low or "real number" in low or "unit 1" in low:
                v[0] = 1.0
            elif "logarithm" in low or "unit 2" in low:
                v[1] = 1.0
            elif "complex" in low or "unit 10" in low or "excluded" in low:
                v[2] = 1.0
            elif "digestive" in low or "english" in low or "grammar" in low:
                v[3] = 1.0
            else:
                v[4] = 1.0
            vecs.append(v)
        return vecs


class SyllabusRetrievalUnitTestCase(unittest.TestCase):
    """Unit tests for source hierarchy, budget prioritization, deduplication, and conflict heuristics."""

    def test_priority_context_budget_preserves_syllabus_before_textbook_and_drops_supplementary_first(self) -> None:
        chunks = [
            ReferenceContextChunk(
                text="Syllabus Scope: Unit 1 Real Numbers only.",
                document_role="syllabus_source",
                document_type="Syllabus",
                document_id=10,
                chunk_id="doc_10_chunk_0",
                filename="math9_syllabus.txt",
            ),
            ReferenceContextChunk(
                text="Textbook Content: Rational numbers definition and properties. " + ("detail " * 20),
                document_role="content_source",
                document_type="Textbook",
                document_id=11,
                chunk_id="doc_11_chunk_0",
                filename="math9_textbook.txt",
            ),
            ReferenceContextChunk(
                text="Supplementary Notes: Extra worked examples. " + ("extra " * 80),
                document_role="supplementary",
                document_type="Notes",
                document_id=12,
                chunk_id="doc_12_chunk_0",
                filename="math9_notes.txt",
            ),
        ]

        kept, stats, warnings = pack_priority_context(
            chunks,
            max_context_chars=550,
            require_all_syllabus=True,
        )
        kept_ids = [c.chunk_id for c in kept]
        self.assertIn("doc_10_chunk_0", kept_ids)
        self.assertIn("doc_11_chunk_0", kept_ids)
        self.assertNotIn("doc_12_chunk_0", kept_ids)
        self.assertEqual(stats["excluded_count"], 1)
        self.assertEqual(stats["excluded_chunks"][0]["chunk_id"], "doc_12_chunk_0")
        self.assertTrue(any("truncated" in w.lower() or "excluded" in w.lower() for w in warnings))

    def test_syllabus_exceeding_budget_raises_validation_error_instead_of_silent_truncation(self) -> None:
        huge_syllabus = ReferenceContextChunk(
            text="Official Syllabus Content: " + ("Unit topic " * 100),
            document_role="syllabus_source",
            document_type="Syllabus",
            document_id=10,
            chunk_id="doc_10_chunk_0",
            filename="math9_syllabus.txt",
        )
        with self.assertRaises(ValidationError) as ctx:
            pack_priority_context(
                [huge_syllabus],
                max_context_chars=150,
                require_all_syllabus=True,
            )
        self.assertIn("syllabus", ctx.exception.message.lower())

    def test_deduplication_and_invalid_class_subject_or_retrieval_errors(self) -> None:
        from app.services.vector_store_service import VectorStoreError

        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": Path(temp_dir.name) / "db.sqlite",
                "STORAGE_DIR": Path(temp_dir.name) / "storage",
                "VECTOR_STORE_DIR": Path(temp_dir.name) / "vs",
            }
        )
        with app.app_context():
            from app.database import get_db

            conn = get_db()
            # Unmapped Class 1 -> Math (subject_id=1) raises ValidationError
            with self.assertRaises(ValidationError):
                retrieve_syllabus_aware_context(
                    conn,
                    {"class_id": 1, "subject_id": 1, "curriculum_id": 1},
                    app_config=app.config,
                )

            # Duplicate chunk across roles is deduplicated keeping higher-authority role
            dup_hit = {
                "chunk_id": "shared_chunk_1",
                "document_id": 5,
                "chunk_index": 0,
                "content": "Unit 1 rational numbers.",
                "cosine_distance": 0.1,
                "cosine_similarity": 0.9,
                "source": {
                    "filename": "syl.txt",
                    "class_id": 9,
                    "class_name": "Class 9",
                    "subject_id": 1,
                    "subject_name": "Mathematics",
                    "curriculum_id": 1,
                    "curriculum_code": "PCTB",
                    "document_type": "Syllabus",
                    "document_role": "syllabus_source",
                    "chapter": "Unit 1",
                    "topic": "Real Numbers",
                },
            }
            with patch(
                "app.services.syllabus_retrieval_service.search_documents",
                side_effect=[
                    {"results": [dup_hit]},
                    {"results": [dup_hit]},
                    {"results": []},
                ],
            ):
                bundle = retrieve_syllabus_aware_context(
                    conn,
                    {"class_id": 9, "subject_id": 1, "curriculum_id": 1},
                    app_config=app.config,
                )
            self.assertEqual(bundle.retrieval_stats["duplicates_removed"], 1)
            self.assertEqual(len(bundle.reference_context_items), 1)

            # VectorStoreError from search_documents propagates cleanly
            with patch(
                "app.services.syllabus_retrieval_service.search_documents",
                side_effect=VectorStoreError("vector store read error"),
            ):
                with self.assertRaises(VectorStoreError):
                    retrieve_syllabus_aware_context(
                        conn,
                        {"class_id": 9, "subject_id": 1, "curriculum_id": 1},
                        app_config=app.config,
                    )


class SyllabusRetrievalIntegrationTestCase(unittest.TestCase):
    """Integration tests with temporary SQLite, isolated ChromaDB, stub embeddings, and mocked LLM."""

    def setUp(self) -> None:
        clear_model_cache()
        clear_client_cache()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.db_path = self.root / "database" / "test_examcraft.db"
        self.storage_dir = self.root / "storage"
        self.vector_dir = self.root / "vector_store"

        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": self.db_path,
                "STORAGE_DIR": self.storage_dir,
                "VECTOR_STORE_DIR": self.vector_dir,
                "CHROMA_COLLECTION_NAME": "test_p63_chunks",
                "CHUNK_SIZE": 400,
                "CHUNK_OVERLAP": 30,
                "RETRIEVAL_DEFAULT_MAX_DISTANCE": None,
                "LLM_PROVIDER": "mock_p63",
                "LLM_API_KEY": "AIzaMockP63Secret999",
                "LLM_MODEL": "mock-gemini",
                "LLM_MAX_INPUT_CHARS": 16000,
            }
        )
        self.client = self.app.test_client()
        self.refs = self._seed_corpus()

    def tearDown(self) -> None:
        clear_model_cache()
        clear_client_cache()
        self.temp_dir.cleanup()

    def _seed_corpus(self) -> dict[str, int]:
        classes = self.client.get("/api/classes").get_json()["data"]
        class_9 = next(c for c in classes if c["grade_level"] == 9)
        class_8 = next(c for c in classes if c["grade_level"] == 8)
        class_7 = next(c for c in classes if c["grade_level"] == 7)
        pctb_id = self.client.get("/api/curricula").get_json()["data"][0]["id"]

        conn = sqlite3.connect(self.db_path)
        math_id = conn.execute("SELECT id FROM subjects WHERE code = 'MATH';").fetchone()[0]
        eng_id = conn.execute("SELECT id FROM subjects WHERE code = 'ENG';").fetchone()[0]
        conn.execute(
            "INSERT OR IGNORE INTO curricula (name, short_code, description) VALUES (?, ?, ?);",
            ("Federal Board (FBISE)", "FBISE", "Federal curriculum"),
        )
        fbise_id = conn.execute("SELECT id FROM curricula WHERE short_code = 'FBISE';").fetchone()[0]
        for cid, sid in [(class_9["id"], eng_id), (class_8["id"], math_id), (class_7["id"], math_id)]:
            conn.execute(
                "INSERT OR IGNORE INTO class_subjects (class_id, subject_id) VALUES (?, ?);",
                (cid, sid),
            )
        conn.commit()
        conn.close()

        def upload_index(cls_id: int, subj_id: int, cur_id: int, filename: str, text: str, doc_type: str) -> int:
            resp = self.client.post(
                "/api/documents",
                data={
                    "class_id": str(cls_id),
                    "subject_id": str(subj_id),
                    "curriculum_id": str(cur_id),
                    "document_type": doc_type,
                    "file": (io.BytesIO(text.encode("utf-8")), filename),
                },
                content_type="multipart/form-data",
            )
            self.assertEqual(resp.status_code, 201)
            doc_id = resp.get_json()["data"]["id"]
            with patch(
                "app.services.embedding_service._default_model_loader",
                return_value=_DeterministicAxisEncoder(dimension=384),
            ):
                idx = self.client.post(f"/api/documents/{doc_id}/index", json={})
                self.assertEqual(idx.status_code, 200)
            return doc_id

        # Class 9 Math PCTB: Official Syllabus (Unit 1 & Unit 2 only)
        syl_9 = upload_index(
            class_9["id"],
            math_id,
            pctb_id,
            "math9_pctb_syllabus.txt",
            "Official Syllabus Unit 1: Rational numbers and real numbers. Unit 2: Logarithms.",
            "Syllabus",
        )
        # Class 9 Math PCTB: Official Textbook (Unit 1 valid + Unit 10 out-of-syllabus conflict)
        tb_9_valid = upload_index(
            class_9["id"],
            math_id,
            pctb_id,
            "math9_pctb_textbook_u1.txt",
            "Unit 1 Textbook: A rational number is written as p/q where q is not zero.",
            "Textbook",
        )
        tb_9_oos = upload_index(
            class_9["id"],
            math_id,
            pctb_id,
            "math9_pctb_textbook_u10.txt",
            "Unit 10 Textbook: Complex numbers and imaginary units (excluded from smart syllabus).",
            "Textbook",
        )
        # Class 9 Math PCTB: Supplementary Notes
        notes_9 = upload_index(
            class_9["id"],
            math_id,
            pctb_id,
            "math9_notes.txt",
            "Supplementary Notes: Quick revision example of rational numbers like 2/3.",
            "Notes",
        )
        # Other class (Class 8 Math), other subject (Class 9 English), other curriculum (Class 9 Math FBISE)
        tb_8_math = upload_index(
            class_8["id"],
            math_id,
            pctb_id,
            "math8_textbook.txt",
            "Class 8 Math: Rational powers in grade 8.",
            "Textbook",
        )
        eng_9 = upload_index(
            class_9["id"],
            eng_id,
            pctb_id,
            "english9_notes.txt",
            "Class 9 English grammar and rational arguments in essays.",
            "Notes",
        )
        fbise_9 = upload_index(
            class_9["id"],
            math_id,
            fbise_id,
            "math9_fbise_syllabus.txt",
            "FBISE Syllabus Unit 1: Real numbers.",
            "Syllabus",
        )

        # Populate chapter metadata on Class 9 Math PCTB docs so chapter filter tests are authentic
        chroma_client = get_chroma_client(self.vector_dir)
        col = get_or_create_collection(chroma_client, "test_p63_chunks")
        for doc_id, chap, topic in [
            (syl_9, "Unit 1", "Real Numbers"),
            (tb_9_valid, "Unit 1", "Real Numbers"),
            (tb_9_oos, "Unit 10", "Complex Numbers"),
        ]:
            rec = col.get(where={"document_id": doc_id}, include=["metadatas", "documents", "embeddings"])
            updated = []
            for m in rec["metadatas"]:
                nm = dict(m)
                nm["chapter"] = chap
                nm["topic"] = topic
                updated.append(nm)
            col.upsert(ids=rec["ids"], embeddings=rec["embeddings"], documents=rec["documents"], metadatas=updated)

        return {
            "class_9_id": class_9["id"],
            "class_8_id": class_8["id"],
            "class_7_id": class_7["id"],
            "math_id": math_id,
            "eng_id": eng_id,
            "pctb_id": pctb_id,
            "fbise_id": fbise_id,
            "syl_9": syl_9,
            "tb_9_valid": tb_9_valid,
            "tb_9_oos": tb_9_oos,
            "notes_9": notes_9,
            "tb_8_math": tb_8_math,
            "eng_9": eng_9,
            "fbise_9": fbise_9,
        }

    def _cfg_dict(self, **overrides) -> dict:
        base = {
            "class_id": self.refs["class_9_id"],
            "class_name": "Class 9",
            "subject_id": self.refs["math_id"],
            "subject_name": "Mathematics",
            "curriculum_id": self.refs["pctb_id"],
            "curriculum": "Punjab Curriculum and Textbook Board (PCTB)",
            "examination_pattern": "School Examination",
            "examination_title": "Class 9 Mathematics Term Test",
            "total_marks": 50,
            "duration_minutes": 90,
            "difficulty_level": "Mixed",
            "mcq_count": 5,
            "short_question_count": 5,
            "long_question_count": 2,
            "chapters_or_topics": ["Rational numbers"],
        }
        base.update(overrides)
        return base

    def test_syllabus_first_retrieval_hierarchy_and_strict_scope_isolation(self) -> None:
        with self.app.app_context(), patch(
            "app.services.embedding_service._default_model_loader",
            return_value=_DeterministicAxisEncoder(dimension=384),
        ):
            from app.database import get_db

            bundle = retrieve_syllabus_aware_context(
                get_db(),
                self._cfg_dict(chapter="Unit 1"),
                app_config=self.app.config,
            )

        self.assertIsInstance(bundle, SyllabusRetrievalBundle)
        self.assertEqual(bundle.syllabus_status, "syllabus_verified")
        # Role priority order: syllabus_source -> content_source -> supplementary
        roles = [c.document_role for c in bundle.reference_context_items]
        self.assertIn("syllabus_source", roles)
        self.assertIn("content_source", roles)
        self.assertEqual(roles[0], "syllabus_source")

        doc_ids = {item["document_id"] for item in bundle.source_attribution}
        self.assertIn(self.refs["syl_9"], doc_ids)
        self.assertIn(self.refs["tb_9_valid"], doc_ids)
        # Must isolate strictly away from Class 8, English, FBISE, and Unit 10 out-of-syllabus doc
        for forbidden in (self.refs["tb_8_math"], self.refs["eng_9"], self.refs["fbise_9"], self.refs["tb_9_oos"]):
            self.assertNotIn(forbidden, doc_ids)

        # Attribution preserves exact fields without fabrication
        for src in bundle.source_attribution:
            for key in ("document_id", "chunk_id", "document_role", "document_type", "filename", "class_id", "subject_id", "curriculum_id", "cosine_distance", "cosine_similarity"):
                self.assertIn(key, src)

    def test_missing_syllabus_blocks_normal_mode_and_allows_explicit_supplementary_fallback(self) -> None:
        # Class 7 Math has NO syllabus and NO textbook; upload only supplementary Notes for Class 7 Math
        resp = self.client.post(
            "/api/documents",
            data={
                "class_id": str(self.refs["class_7_id"]),
                "subject_id": str(self.refs["math_id"]),
                "curriculum_id": str(self.refs["pctb_id"]),
                "document_type": "Notes",
                "file": (io.BytesIO(b"Class 7 Notes: Rational number revision."), "math7_notes.txt"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(resp.status_code, 201)
        doc7 = resp.get_json()["data"]["id"]
        with patch(
            "app.services.embedding_service._default_model_loader",
            return_value=_DeterministicAxisEncoder(dimension=384),
        ):
            self.assertEqual(self.client.post(f"/api/documents/{doc7}/index", json={}).status_code, 200)

        with self.app.app_context(), patch(
            "app.services.embedding_service._default_model_loader",
            return_value=_DeterministicAxisEncoder(dimension=384),
        ):
            from app.database import get_db

            # Blocked without explicit allow_supplementary_only=True
            with self.assertRaises(ValidationError) as ctx:
                retrieve_syllabus_aware_context(
                    get_db(),
                    self._cfg_dict(class_id=self.refs["class_7_id"], class_name="Class 7", allow_supplementary_only=False),
                    app_config=self.app.config,
                )
            self.assertIn("syllabus", ctx.exception.message.lower())

            # Allowed with explicit allow_supplementary_only=True, but marked unverified
            fallback = retrieve_syllabus_aware_context(
                get_db(),
                self._cfg_dict(class_id=self.refs["class_7_id"], class_name="Class 7", allow_supplementary_only=True),
                app_config=self.app.config,
            )
            self.assertEqual(fallback.syllabus_status, "missing_syllabus_supplementary_only")
            self.assertTrue(any("unverified" in w.lower() for w in fallback.warnings))
            self.assertTrue(all(item.document_role == "supplementary" for item in fallback.reference_context_items))

    def test_conflict_detection_missing_textbook_missing_chapter_metadata_and_empty_results(self) -> None:
        with self.app.app_context(), patch(
            "app.services.embedding_service._default_model_loader",
            return_value=_DeterministicAxisEncoder(dimension=384),
        ):
            from app.database import get_db

            # 1. Conflict / out-of-syllabus detection when searching across all units (no chapter lock) for Unit 10 / Complex numbers
            conflict_bundle = retrieve_syllabus_aware_context(
                get_db(),
                self._cfg_dict(chapters_or_topics=["Complex numbers"]),
                app_config=self.app.config,
            )
            conflict_types = {c["type"] for c in conflict_bundle.conflicts}
            self.assertTrue(
                "out_of_syllabus_content_flagged" in conflict_types
                or "exclusion_marker_detected" in conflict_types
            )
            # Flagged out-of-syllabus textbook chunk should be excluded when syllabus explicitly covers Unit 1/2 only
            kept_doc_ids = {c.document_id for c in conflict_bundle.reference_context_items}
            self.assertNotIn(self.refs["tb_9_oos"], kept_doc_ids)

            # 2. FBISE has syllabus only -> missing textbook flagged cleanly
            missing_tb = retrieve_syllabus_aware_context(
                get_db(),
                self._cfg_dict(
                    curriculum_id=self.refs["fbise_id"],
                    curriculum="Federal Board (FBISE)",
                    chapters_or_topics=["Real numbers"],
                ),
                app_config=self.app.config,
            )
            self.assertIn("missing_textbook_content", {c["type"] for c in missing_tb.conflicts})

            # 3. Missing chapter metadata warning when selected_chapter_ids supplied (no chapters table in DB) + notes doc lacking chapter tag
            unmapped_ch = retrieve_syllabus_aware_context(
                get_db(),
                self._cfg_dict(selected_chapter_ids=[1, 2]),
                app_config=self.app.config,
            )
            self.assertTrue(any("chapter" in w.lower() for w in unmapped_ch.warnings))

            # 4. Completely empty retrieval (Class 1 Math has 0 documents) with allow_supplementary_only=True
            conn = get_db()
            c1 = next(c for c in self.client.get("/api/classes").get_json()["data"] if c["grade_level"] == 1)
            conn.execute(
                "INSERT OR IGNORE INTO class_subjects (class_id, subject_id) VALUES (?, ?);",
                (c1["id"], self.refs["math_id"]),
            )
            conn.commit()
            empty_bundle = retrieve_syllabus_aware_context(
                conn,
                self._cfg_dict(class_id=c1["id"], class_name="Class 1", allow_supplementary_only=True),
                app_config=self.app.config,
            )
            self.assertEqual(empty_bundle.reference_context_items, [])
            self.assertTrue(any("no reference" in w.lower() or "empty" in w.lower() for w in empty_bundle.warnings))

    def test_integration_with_phase6_2_exam_generation_preserves_attribution_and_deduplicates(self) -> None:
        class _MockP63Provider(BaseLLMProvider):
            provider_name = "mock_p63"

            def generate(self, req: LLMGenerationRequest) -> LLMGenerationResponse:
                # Assert retrieved syllabus & textbook chunk IDs reached the prompt
                assert "math9_pctb_syllabus.txt" in req.prompt
                assert "math9_pctb_textbook_u1.txt" in req.prompt
                payload = {
                    "examination_title": "Class 9 Mathematics Term Test",
                    "class_name": "Class 9",
                    "subject_name": "Mathematics",
                    "curriculum": "PCTB",
                    "examination_pattern": "School Examination",
                    "duration_minutes": 90,
                    "total_marks": 50,
                    "sections": [],
                    "questions": [
                        {
                            "question_number": 1,
                            "question_type": "mcq",
                            "question_text": "Define rational numbers.",
                            "marks": 1,
                            "source_document_id": 1,
                            "source_chunk_id": "doc_1_chunk_0",
                        }
                    ],
                    "warnings": [],
                }
                return LLMGenerationResponse(
                    text=json.dumps(payload),
                    parsed_json=payload,
                    provider=self.provider_name,
                    model=self.model,
                    attempts=1,
                )

        register_llm_provider("mock_p63", _MockP63Provider)

        with self.app.app_context(), patch(
            "app.services.embedding_service._default_model_loader",
            return_value=_DeterministicAxisEncoder(dimension=384),
        ):
            from app.database import get_db

            result = generate_exam_with_syllabus_retrieval(
                get_db(),
                self._cfg_dict(chapter="Unit 1"),
                app_config=self.app.config,
            )

        self.assertIsInstance(result, ExamGenerationResult)
        self.assertEqual(result.syllabus_status, "syllabus_verified")
        self.assertGreaterEqual(len(result.source_attribution), 2)
        chunk_ids = [s["chunk_id"] for s in result.source_attribution]
        self.assertEqual(len(chunk_ids), len(set(chunk_ids)))  # Deduplicated


if __name__ == "__main__":
    unittest.main()
