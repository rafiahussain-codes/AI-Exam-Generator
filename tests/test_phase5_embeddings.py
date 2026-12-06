"""Phase 5.2 Embedding Generation unit and API integration tests."""

from __future__ import annotations

import io
import math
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
from app.services.embedding_service import (
    EmbeddingError,
    clear_model_cache,
    embed_document_chunks,
    generate_chunk_embeddings,
    generate_embeddings,
    get_embedding_model,
)
from app.services.exceptions import ValidationError


class _FakeSentenceTransformer:
    """Lightweight deterministic 384-d encoder stub for fast, offline unit tests."""

    def __init__(self, dimension: int = 384) -> None:
        self.dimension = dimension
        self.calls: list[dict] = []

    def encode(
        self,
        sentences,
        *,
        batch_size: int = 32,
        normalize_embeddings: bool = True,
        show_progress_bar: bool = False,
    ):
        self.calls.append(
            {
                "sentences": list(sentences),
                "batch_size": batch_size,
                "normalize_embeddings": normalize_embeddings,
            }
        )
        vectors = []
        for idx, text in enumerate(sentences):
            seed = float((sum(ord(ch) for ch in text) % 97) + idx + 1)
            vec = [seed / (i + 1.0) for i in range(self.dimension)]
            if normalize_embeddings:
                norm = math.sqrt(sum(v * v for v in vec))
                vec = [v / norm for v in vec]
            vectors.append(vec)
        return vectors


class EmbeddingServiceUnitTestCase(unittest.TestCase):
    """Verify embedding generation, caching, batching, Urdu/English support, and errors."""

    def setUp(self) -> None:
        clear_model_cache()

    def tearDown(self) -> None:
        clear_model_cache()

    def test_single_chunk_embedding_and_metadata_preservation(self) -> None:
        fake_model = _FakeSentenceTransformer(dimension=384)
        chunk = {
            "chunk_uid": "doc_1_c0_abcd1234",
            "chunk_index": 0,
            "document_id": 1,
            "class_id": 9,
            "subject_id": 1,
            "curriculum_id": 1,
            "document_type": "Syllabus",
            "document_role": "syllabus_source",
            "original_filename": "math9_syllabus.pdf",
            "chunk_text": "Unit 1: Matrices and Determinants",
            "metadata": {"academic_year": "2026-2027"},
        }

        results = generate_chunk_embeddings(
            [chunk],
            model_name="intfloat/multilingual-e5-small",
            model_instance=fake_model,
        )

        self.assertEqual(len(results), 1)
        item = results[0]
        self.assertEqual(item["chunk_uid"], "doc_1_c0_abcd1234")
        self.assertEqual(item["document_id"], 1)
        self.assertEqual(item["document_role"], "syllabus_source")
        self.assertEqual(item["embedding_dimension"], 384)
        self.assertEqual(len(item["embedding"]), 384)
        self.assertTrue(all(math.isfinite(v) for v in item["embedding"]))
        self.assertEqual(item["metadata"]["academic_year"], "2026-2027")
        # E5 passage prefix applied automatically
        self.assertEqual(
            fake_model.calls[0]["sentences"],
            ["passage: Unit 1: Matrices and Determinants"],
        )

    def test_batch_generation_deduplicates_duplicate_chunks_and_texts(self) -> None:
        fake_model = _FakeSentenceTransformer(dimension=384)
        chunks = [
            {
                "chunk_uid": "uid-1",
                "chunk_index": 0,
                "document_id": 2,
                "document_role": "content_source",
                "chunk_text": "Chapter 1: Row and column matrices.",
            },
            {
                "chunk_uid": "uid-1",  # duplicate chunk_uid in same batch should be skipped
                "chunk_index": 0,
                "document_id": 2,
                "document_role": "content_source",
                "chunk_text": "Chapter 1: Row and column matrices.",
            },
            {
                "chunk_uid": "uid-2",
                "chunk_index": 1,
                "document_id": 2,
                "document_role": "content_source",
                "chunk_text": "Chapter 2: Real and complex numbers.",
            },
        ]

        results = generate_chunk_embeddings(
            chunks, batch_size=2, model_instance=fake_model
        )
        self.assertEqual(len(results), 2)
        self.assertEqual([r["chunk_uid"] for r in results], ["uid-1", "uid-2"])
        self.assertEqual(fake_model.calls[0]["batch_size"], 2)
        self.assertEqual(len(fake_model.calls[0]["sentences"]), 2)

    def test_empty_and_invalid_inputs_handled_safely(self) -> None:
        fake_model = _FakeSentenceTransformer()
        self.assertEqual(generate_embeddings([], model_instance=fake_model), [])
        self.assertEqual(generate_chunk_embeddings([], model_instance=fake_model), [])
        self.assertEqual(fake_model.calls, [])

        with self.assertRaises(ValidationError):
            generate_embeddings(["   "], model_instance=fake_model)
        with self.assertRaises(ValidationError):
            generate_embeddings("not-a-list", model_instance=fake_model)
        with self.assertRaises(ValidationError):
            generate_chunk_embeddings(
                [{"chunk_index": 0, "chunk_text": ""}],
                model_instance=fake_model,
            )
        with self.assertRaises(ValidationError):
            generate_embeddings(["hello"], batch_size=0, model_instance=fake_model)

    def test_urdu_and_english_multilingual_embeddings(self) -> None:
        fake_model = _FakeSentenceTransformer(dimension=384)
        texts = [
            "Matrices are rectangular arrays of numbers.",
            "قالب اعداد کی مستطیل ترتیب کو کہتے ہیں۔",
        ]
        vectors = generate_embeddings(
            texts,
            model_name="intfloat/multilingual-e5-small",
            model_instance=fake_model,
        )
        self.assertEqual(len(vectors), 2)
        self.assertEqual(len(vectors[0]), 384)
        self.assertEqual(len(vectors[1]), 384)
        self.assertNotEqual(vectors[0], vectors[1])
        self.assertIn("قالب", fake_model.calls[0]["sentences"][1])

    def test_model_caching_and_error_handling(self) -> None:
        load_count = 0

        def fake_loader(name: str, device: str):
            nonlocal load_count
            load_count += 1
            return _FakeSentenceTransformer()

        with patch(
            "app.services.embedding_service._default_model_loader",
            side_effect=fake_loader,
        ):
            m1 = get_embedding_model("intfloat/multilingual-e5-small", "cpu")
            m2 = get_embedding_model("intfloat/multilingual-e5-small", "cpu")
            self.assertIs(m1, m2)
            self.assertEqual(load_count, 1)

        clear_model_cache()
        with patch(
            "app.services.embedding_service._default_model_loader",
            side_effect=RuntimeError("offline weights missing"),
        ):
            with self.assertRaises(EmbeddingError):
                get_embedding_model("intfloat/multilingual-e5-small", "cpu")

        class _BrokenEncoder:
            def encode(self, *args, **kwargs):
                return [[float("nan"), 0.1]]

        with self.assertRaises(EmbeddingError):
            generate_embeddings(["valid"], model_instance=_BrokenEncoder())


class Phase5EmbeddingsApiTestCase(unittest.TestCase):
    """Verify integration between Phase 5.1 document chunks and Phase 5.2 embeddings."""

    def setUp(self) -> None:
        clear_model_cache()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_root = Path(self.temp_dir.name)
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": self.temp_root / "database" / "test_examcraft.db",
                "STORAGE_DIR": self.temp_root / "storage",
                "CHUNK_SIZE": 180,
                "CHUNK_OVERLAP": 30,
            }
        )
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        clear_model_cache()
        self.temp_dir.cleanup()

    def test_embed_document_chunks_preserves_syllabus_and_textbook_roles(self) -> None:
        classes = self.client.get("/api/classes").get_json()["data"]
        class_9 = next(c for c in classes if c["grade_level"] == 9)
        subjects = self.client.get(
            f"/api/classes/{class_9['id']}/subjects"
        ).get_json()["data"]
        math = next(s for s in subjects if s["code"] == "MATH")
        curricula = self.client.get("/api/curricula").get_json()["data"]
        pctb = next(c for c in curricula if c["short_code"] == "PCTB")

        syl_resp = self.client.post(
            "/api/documents",
            data={
                "class_id": str(class_9["id"]),
                "subject_id": str(math["id"]),
                "curriculum_id": str(pctb["id"]),
                "document_type": "Syllabus",
                "file": (
                    io.BytesIO(b"Unit 1 Matrices. " * 15),
                    "class9_syllabus.txt",
                ),
            },
            content_type="multipart/form-data",
        )
        tb_resp = self.client.post(
            "/api/documents",
            data={
                "class_id": str(class_9["id"]),
                "subject_id": str(math["id"]),
                "curriculum_id": str(pctb["id"]),
                "document_type": "Textbook",
                "file": (
                    io.BytesIO(b"A matrix is a rectangular array of real numbers. " * 10),
                    "class9_textbook.txt",
                ),
            },
            content_type="multipart/form-data",
        )
        syl_id = syl_resp.get_json()["data"]["id"]
        tb_id = tb_resp.get_json()["data"]["id"]

        fake_model = _FakeSentenceTransformer(dimension=384)
        with patch(
            "app.services.embedding_service._default_model_loader",
            return_value=fake_model,
        ):
            emb_syl = self.client.post(f"/api/documents/{syl_id}/embeddings", json={})
            emb_tb = self.client.post(f"/api/documents/{tb_id}/embeddings", json={})

        self.assertEqual(emb_syl.status_code, 200)
        syl_data = emb_syl.get_json()["data"]
        self.assertEqual(syl_data["document_role"], "syllabus_source")
        self.assertEqual(syl_data["embedding_dimension"], 384)
        self.assertGreaterEqual(syl_data["count"], 2)
        self.assertEqual(len(syl_data["items"][0]["embedding"]), 384)

        self.assertEqual(emb_tb.status_code, 200)
        tb_data = emb_tb.get_json()["data"]
        self.assertEqual(tb_data["document_role"], "content_source")
        self.assertEqual(tb_data["embedding_dimension"], 384)

        missing = self.client.post("/api/documents/99999/embeddings", json={})
        self.assertEqual(missing.status_code, 404)

    def test_processed_document_without_chunks_auto_chunks_on_embedding(self) -> None:
        """Reproduce pre-Phase-5.1 Processed document (extracted text present, 0 chunks)."""
        classes = self.client.get("/api/classes").get_json()["data"]
        class_9 = next(c for c in classes if c["grade_level"] == 9)
        subjects = self.client.get(
            f"/api/classes/{class_9['id']}/subjects"
        ).get_json()["data"]
        math_sub = next(s for s in subjects if s["code"] == "MATH")
        curricula = self.client.get("/api/curricula").get_json()["data"]
        pctb = next(c for c in curricula if c["short_code"] == "PCTB")

        up_resp = self.client.post(
            "/api/documents",
            data={
                "class_id": str(class_9["id"]),
                "subject_id": str(math_sub["id"]),
                "curriculum_id": str(pctb["id"]),
                "document_type": "Notes",
                "file": (
                    io.BytesIO(("Unit 1 Real Numbers and Radicals. " * 12).encode("utf-8")),
                    "Class_9_Mathematics_Definitions.txt",
                ),
            },
            content_type="multipart/form-data",
        )
        doc_id = up_resp.get_json()["data"]["id"]

        # Simulate a Phase 4 document row that has extracted text but 0 rows in document_chunks
        db_path = self.temp_root / "database" / "test_examcraft.db"
        conn = sqlite3.connect(db_path)
        conn.execute("DELETE FROM document_chunks WHERE document_id = ?;", (doc_id,))
        conn.commit()
        conn.close()

        # List endpoint should report chunk_count == 0 before backfill/auto-chunk
        docs_list = self.client.get("/api/documents").get_json()["data"]
        target_doc = next(d for d in docs_list if d["id"] == doc_id)
        self.assertEqual(target_doc["chunk_count"], 0)

        fake_model = _FakeSentenceTransformer(dimension=384)
        with patch(
            "app.services.embedding_service._default_model_loader",
            return_value=fake_model,
        ):
            emb_resp = self.client.post(f"/api/documents/{doc_id}/embeddings", json={})

        self.assertEqual(emb_resp.status_code, 200)
        emb_data = emb_resp.get_json()["data"]
        self.assertGreaterEqual(emb_data["count"], 2)
        self.assertEqual(emb_data["embedding_dimension"], 384)

        # Chunks should now also be persisted in SQLite
        chunks_resp = self.client.get(f"/api/documents/{doc_id}/chunks")
        self.assertEqual(chunks_resp.status_code, 200)
        self.assertEqual(chunks_resp.get_json()["count"], emb_data["count"])

    def test_startup_backfills_missing_chunks_for_processed_documents(self) -> None:
        classes = self.client.get("/api/classes").get_json()["data"]
        class_9 = next(c for c in classes if c["grade_level"] == 9)
        subjects = self.client.get(
            f"/api/classes/{class_9['id']}/subjects"
        ).get_json()["data"]
        math_sub = next(s for s in subjects if s["code"] == "MATH")
        curricula = self.client.get("/api/curricula").get_json()["data"]
        pctb = next(c for c in curricula if c["short_code"] == "PCTB")

        up_resp = self.client.post(
            "/api/documents",
            data={
                "class_id": str(class_9["id"]),
                "subject_id": str(math_sub["id"]),
                "curriculum_id": str(pctb["id"]),
                "document_type": "Notes",
                "file": (
                    io.BytesIO(("Unit 2 Logarithms properties. " * 10).encode("utf-8")),
                    "legacy_doc.txt",
                ),
            },
            content_type="multipart/form-data",
        )
        doc_id = up_resp.get_json()["data"]["id"]

        db_path = self.temp_root / "database" / "test_examcraft.db"
        conn = sqlite3.connect(db_path)
        conn.execute("DELETE FROM document_chunks WHERE document_id = ?;", (doc_id,))
        conn.commit()
        conn.close()

        # Re-initializing the app simulates server restart after Migration 3
        restarted_app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": db_path,
                "STORAGE_DIR": self.temp_root / "storage",
                "CHUNK_SIZE": 180,
                "CHUNK_OVERLAP": 30,
            }
        )
        restarted_client = restarted_app.test_client()
        chunks_resp = restarted_client.get(f"/api/documents/{doc_id}/chunks")
        self.assertEqual(chunks_resp.status_code, 200)
        self.assertGreaterEqual(chunks_resp.get_json()["count"], 2)


if __name__ == "__main__":
    unittest.main()
