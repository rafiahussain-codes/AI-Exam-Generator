"""Phase 5.3 ChromaDB Vector Storage TDD unit, integration, and E2E tests."""

from __future__ import annotations

import io
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import create_app
from app.services.embedding_service import clear_model_cache
from app.services.exceptions import ValidationError
from app.services.vector_store_service import (
    VectorStoreError,
    clear_client_cache,
    delete_document_vectors,
    get_chroma_client,
    get_document_vectors,
    get_or_create_collection,
    index_document_vectors,
    upsert_chunk_vectors,
)
from tests.test_phase5_embeddings import _FakeSentenceTransformer


class VectorStoreUnitTestCase(unittest.TestCase):
    """Unit tests for ChromaDB client, collection, upsert, delete, and validation."""

    def setUp(self) -> None:
        clear_client_cache()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.vector_dir = Path(self.temp_dir.name) / "vector_store"

    def tearDown(self) -> None:
        clear_client_cache()
        self.temp_dir.cleanup()

    def _sample_record(
        self,
        *,
        chunk_uid: str = "doc_1_chunk_0",
        doc_id: int = 1,
        chunk_index: int = 0,
        text: str = "Unit 1: Matrices and Determinants",
        role: str = "syllabus_source",
        doc_type: str = "Syllabus",
        dim: int = 4,
        vector: list[float] | None = None,
    ) -> dict:
        return {
            "chunk_uid": chunk_uid,
            "chunk_index": chunk_index,
            "document_id": doc_id,
            "class_id": 9,
            "subject_id": 1,
            "curriculum_id": 1,
            "document_type": doc_type,
            "document_role": role,
            "original_filename": "class9_math_syllabus.pdf",
            "chunk_text": text,
            "embedding": vector if vector is not None else [0.1, 0.2, 0.3, 0.4][:dim],
            "embedding_dimension": dim,
            "metadata": {
                "class_name": "Class 9",
                "subject_name": "Mathematics",
                "curriculum_code": "PCTB",
                "academic_year": "2026-2027",
                "edition": "PCTB 2026",
            },
        }

    def test_client_init_and_collection_creation(self) -> None:
        client = get_chroma_client(self.vector_dir)
        collection = get_or_create_collection(client, "test_collection")
        self.assertEqual(collection.name, "test_collection")
        self.assertTrue(self.vector_dir.exists())
        self.assertEqual(collection.count(), 0)

    def test_vector_insertion_upsert_metadata_and_deletion(self) -> None:
        client = get_chroma_client(self.vector_dir)
        collection = get_or_create_collection(client, "test_collection")

        rec0 = self._sample_record(chunk_uid="doc_1_chunk_0", doc_id=1, chunk_index=0)
        rec1 = self._sample_record(
            chunk_uid="doc_1_chunk_1",
            doc_id=1,
            chunk_index=1,
            text="Unit 2: Real and Complex Numbers",
        )
        rec_other = self._sample_record(
            chunk_uid="doc_2_chunk_0",
            doc_id=2,
            chunk_index=0,
            role="content_source",
            doc_type="Textbook",
            text="A matrix is a rectangular array of numbers.",
        )

        res = upsert_chunk_vectors(collection, [rec0, rec1, rec_other])
        self.assertEqual(res["stored_count"], 3)
        self.assertEqual(collection.count(), 3)

        # Upsert existing ID with updated text without creating duplicates
        updated_rec0 = self._sample_record(
            chunk_uid="doc_1_chunk_0",
            doc_id=1,
            chunk_index=0,
            text="Unit 1 Updated: Matrices",
        )
        upsert_chunk_vectors(collection, [updated_rec0])
        self.assertEqual(collection.count(), 3)

        stored_doc1 = get_document_vectors(collection, 1, include_embeddings=True)
        self.assertEqual(stored_doc1["count"], 2)
        by_id = {item["chunk_uid"]: item for item in stored_doc1["items"]}
        self.assertEqual(by_id["doc_1_chunk_0"]["chunk_text"], "Unit 1 Updated: Matrices")
        self.assertEqual(by_id["doc_1_chunk_0"]["metadata"]["document_role"], "syllabus_source")
        self.assertEqual(by_id["doc_1_chunk_0"]["metadata"]["class_id"], 9)
        self.assertEqual(by_id["doc_1_chunk_0"]["metadata"]["subject_id"], 1)
        self.assertEqual(by_id["doc_1_chunk_0"]["metadata"]["academic_year"], "2026-2027")

        # Delete vectors for document 1 only
        deleted_count = delete_document_vectors(collection, 1)
        self.assertEqual(deleted_count, 2)
        self.assertEqual(collection.count(), 1)
        self.assertEqual(get_document_vectors(collection, 2)["count"], 1)

    def test_empty_input_duplicate_ids_and_invalid_dimensions(self) -> None:
        client = get_chroma_client(self.vector_dir)
        collection = get_or_create_collection(client, "test_collection")

        empty_res = upsert_chunk_vectors(collection, [])
        self.assertEqual(empty_res["stored_count"], 0)
        self.assertEqual(collection.count(), 0)

        # Duplicate chunk_uid within same batch should not fail or duplicate
        rec_a = self._sample_record(chunk_uid="dup_1", text="First version")
        rec_b = self._sample_record(chunk_uid="dup_1", text="Latest version")
        dup_res = upsert_chunk_vectors(collection, [rec_a, rec_b])
        self.assertEqual(dup_res["stored_count"], 1)
        self.assertEqual(collection.count(), 1)

        # Mismatched vector dimension inside batch rejected cleanly
        bad_dim_rec = self._sample_record(
            chunk_uid="bad_dim",
            vector=[0.1, 0.2],
            dim=2,
        )
        with self.assertRaises(ValidationError):
            upsert_chunk_vectors(collection, [rec_a, bad_dim_rec])

        # Mismatched dimension against existing collection vectors raises VectorStoreError/ValidationError
        with self.assertRaises((ValidationError, VectorStoreError)):
            upsert_chunk_vectors(collection, [bad_dim_rec])

    def test_invalid_persist_directory_raises_vector_store_error(self) -> None:
        blocking_file = Path(self.temp_dir.name) / "not_a_directory"
        blocking_file.write_text("file", encoding="utf-8")
        with self.assertRaises(VectorStoreError):
            get_chroma_client(blocking_file)


class VectorStoreIntegrationAndE2ETestCase(unittest.TestCase):
    """Integration and E2E tests for embedding -> ChromaDB persistence & document lifecycle."""

    def setUp(self) -> None:
        clear_model_cache()
        clear_client_cache()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_root = Path(self.temp_dir.name)
        self.db_path = self.temp_root / "database" / "test_examcraft.db"
        self.storage_dir = self.temp_root / "storage"
        self.vector_dir = self.temp_root / "vector_store"
        self.collection_name = "test_examcraft_chunks"

        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": self.db_path,
                "STORAGE_DIR": self.storage_dir,
                "VECTOR_STORE_DIR": self.vector_dir,
                "CHROMA_COLLECTION_NAME": self.collection_name,
                "CHUNK_SIZE": 180,
                "CHUNK_OVERLAP": 30,
            }
        )
        self.client = self.app.test_client()
        self.refs = self._get_refs()

    def tearDown(self) -> None:
        clear_model_cache()
        clear_client_cache()
        self.temp_dir.cleanup()

    def _get_refs(self) -> dict[str, int]:
        classes = self.client.get("/api/classes").get_json()["data"]
        class_9 = next(c for c in classes if c["grade_level"] == 9)
        subjects = self.client.get(
            f"/api/classes/{class_9['id']}/subjects"
        ).get_json()["data"]
        math_sub = next(s for s in subjects if s["code"] == "MATH")
        curricula = self.client.get("/api/curricula").get_json()["data"]
        pctb = next(c for c in curricula if c["short_code"] == "PCTB")
        return {
            "class_9_id": class_9["id"],
            "math_id": math_sub["id"],
            "pctb_id": pctb["id"],
        }

    def _upload_txt(self, filename: str, text: str, doc_type: str = "Textbook") -> int:
        resp = self.client.post(
            "/api/documents",
            data={
                "class_id": str(self.refs["class_9_id"]),
                "subject_id": str(self.refs["math_id"]),
                "curriculum_id": str(self.refs["pctb_id"]),
                "document_type": doc_type,
                "academic_year": "2026-2027",
                "edition": "PCTB 2026",
                "file": (io.BytesIO(text.encode("utf-8")), filename),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(resp.status_code, 201)
        return int(resp.get_json()["data"]["id"])

    def test_e2e_index_persistence_reindex_replace_failure_and_delete(self) -> None:
        text_v1 = (
            "Unit 1: Matrices and Determinants. "
            "A rectangular array of real numbers enclosed in square brackets is a matrix. "
        ) * 5
        doc_id = self._upload_txt("math9_textbook.txt", text_v1, doc_type="Textbook")
        chunks_resp = self.client.get(f"/api/documents/{doc_id}/chunks").get_json()
        expected_chunks = chunks_resp["count"]
        self.assertGreaterEqual(expected_chunks, 2)

        fake_model = _FakeSentenceTransformer(dimension=384)
        with patch(
            "app.services.embedding_service._default_model_loader",
            return_value=fake_model,
        ):
            # 1. Index document via API (vectors must NOT be leaked in response)
            idx_resp = self.client.post(f"/api/documents/{doc_id}/index", json={})
            self.assertEqual(idx_resp.status_code, 200)
            idx_data = idx_resp.get_json()["data"]
            self.assertEqual(idx_data["document_id"], doc_id)
            self.assertEqual(idx_data["chunks_processed"], expected_chunks)
            self.assertEqual(idx_data["vectors_stored"], expected_chunks)
            self.assertEqual(idx_data["indexing_status"], "Indexed")
            self.assertNotIn("embedding", idx_data)
            self.assertNotIn("items", idx_data)

            # 2. Verify GET indexing status
            status_resp = self.client.get(f"/api/documents/{doc_id}/index")
            self.assertEqual(status_resp.status_code, 200)
            self.assertEqual(status_resp.get_json()["data"]["vectors_count"], expected_chunks)

            # 3. Re-index same document -> zero duplicates
            reindex_resp = self.client.post(f"/api/documents/{doc_id}/index", json={})
            self.assertEqual(reindex_resp.status_code, 200)
            self.assertEqual(
                self.client.get(f"/api/documents/{doc_id}/index").get_json()["data"]["vectors_count"],
                expected_chunks,
            )

            # 4. Close and reopen PersistentClient -> data persists
            clear_client_cache()
            reopened_client = get_chroma_client(self.vector_dir)
            reopened_col = get_or_create_collection(reopened_client, self.collection_name)
            persisted = get_document_vectors(reopened_col, doc_id, include_embeddings=True)
            self.assertEqual(persisted["count"], expected_chunks)
            self.assertEqual(len(persisted["items"][0]["embedding"]), 384)
            self.assertEqual(persisted["items"][0]["metadata"]["document_role"], "content_source")

            # 5. Replace document with shorter text -> stale tail vectors removed, updated content indexed
            replace_resp = self.client.put(
                f"/api/documents/{doc_id}",
                data={
                    "document_type": "Syllabus",
                    "file": (io.BytesIO(b"Short updated syllabus: Matrices only."), "math9_syllabus.txt"),
                },
                content_type="multipart/form-data",
            )
            self.assertEqual(replace_resp.status_code, 200)
            after_replace = self.client.get(f"/api/documents/{doc_id}/index").get_json()["data"]
            self.assertEqual(after_replace["vectors_count"], 1)
            self.assertEqual(after_replace["document_roles"], ["syllabus_source"])

        # 6. Replace with scanned PDF (Requires Attention) -> stale vectors removed cleanly
        pdf = pymupdf.open()
        page = pdf.new_page()
        page.draw_rect(pymupdf.Rect(10, 10, 100, 100))
        scanned_bytes = pdf.tobytes()
        pdf.close()

        fail_replace = self.client.put(
            f"/api/documents/{doc_id}",
            data={"file": (io.BytesIO(scanned_bytes), "scanned.pdf")},
            content_type="multipart/form-data",
        )
        self.assertEqual(fail_replace.status_code, 200)
        self.assertEqual(fail_replace.get_json()["data"]["processing_status"], "Requires Attention")
        self.assertEqual(
            self.client.get(f"/api/documents/{doc_id}/index").get_json()["data"]["vectors_count"],
            0,
        )

        # 7. Re-upload valid text, index, then delete document -> vectors removed
        doc_id_2 = self._upload_txt("delete_test.txt", "Unit 3 Logarithms " * 12, doc_type="Notes")
        with patch(
            "app.services.embedding_service._default_model_loader",
            return_value=fake_model,
        ):
            self.assertEqual(self.client.post(f"/api/documents/{doc_id_2}/index", json={}).status_code, 200)
        self.assertGreater(
            self.client.get(f"/api/documents/{doc_id_2}/index").get_json()["data"]["vectors_count"],
            0,
        )

        del_resp = self.client.delete(f"/api/documents/{doc_id_2}")
        self.assertEqual(del_resp.status_code, 200)

        # Check directly in ChromaDB that 0 vectors remain for deleted doc_id_2
        clear_client_cache()
        check_col = get_or_create_collection(
            get_chroma_client(self.vector_dir), self.collection_name
        )
        self.assertEqual(get_document_vectors(check_col, doc_id_2)["count"], 0)

    def test_index_api_error_handling_metadata_and_unrelated_doc_isolation(self) -> None:
        # 1. Non-existent document ID -> 404
        self.assertEqual(self.client.get("/api/documents/99999/index").status_code, 404)
        self.assertEqual(self.client.post("/api/documents/99999/index", json={}).status_code, 404)

        # 2. Scanned PDF (Requires Attention, 0 chunks) -> 400 Validation Error
        pdf = pymupdf.open()
        pdf.new_page().draw_rect(pymupdf.Rect(10, 10, 80, 80))
        scanned_bytes = pdf.tobytes()
        pdf.close()

        scanned_resp = self.client.post(
            "/api/documents",
            data={
                "class_id": str(self.refs["class_9_id"]),
                "subject_id": str(self.refs["math_id"]),
                "curriculum_id": str(self.refs["pctb_id"]),
                "document_type": "Notes",
                "file": (io.BytesIO(scanned_bytes), "empty_scan.pdf"),
            },
            content_type="multipart/form-data",
        )
        scanned_id = scanned_resp.get_json()["data"]["id"]
        no_chunks_idx = self.client.post(f"/api/documents/{scanned_id}/index", json={})
        self.assertEqual(no_chunks_idx.status_code, 400)
        self.assertEqual(no_chunks_idx.get_json()["status"], "error")

        # 3. Valid documents A (Syllabus) and B (Textbook)
        doc_a = self._upload_txt("syllabus_a.txt", "Unit 1 Matrices syllabus scope. " * 6, doc_type="Syllabus")
        doc_b = self._upload_txt("textbook_b.txt", "Chapter 1 Matrices textbook content. " * 6, doc_type="Textbook")

        # Embedding failure -> 500 without partial vectors stored
        with patch(
            "app.services.embedding_service._default_model_loader",
            side_effect=RuntimeError("model load failure"),
        ):
            fail_idx = self.client.post(f"/api/documents/{doc_a}/index", json={})
        self.assertEqual(fail_idx.status_code, 500)
        self.assertEqual(fail_idx.get_json()["error"], "Embedding Error")
        self.assertEqual(
            self.client.get(f"/api/documents/{doc_a}/index").get_json()["data"]["vectors_count"],
            0,
        )

        # Index both A and B cleanly
        fake_model = _FakeSentenceTransformer(dimension=384)
        with patch(
            "app.services.embedding_service._default_model_loader",
            return_value=fake_model,
        ):
            res_a = self.client.post(f"/api/documents/{doc_a}/index", json={})
            res_b = self.client.post(f"/api/documents/{doc_b}/index", json={})
        self.assertEqual(res_a.status_code, 200)
        self.assertEqual(res_b.status_code, 200)
        count_a = res_a.get_json()["data"]["vectors_stored"]

        # Delete B and verify A remains untouched with valid deterministic IDs and metadata
        self.assertEqual(self.client.delete(f"/api/documents/{doc_b}").status_code, 200)
        clear_client_cache()
        col = get_or_create_collection(get_chroma_client(self.vector_dir), self.collection_name)
        self.assertEqual(get_document_vectors(col, doc_b)["count"], 0)
        stored_a = get_document_vectors(col, doc_a, include_embeddings=True)
        self.assertEqual(stored_a["count"], count_a)

        seen_ids = set()
        for idx, item in enumerate(stored_a["items"]):
            self.assertEqual(item["chunk_uid"], f"doc_{doc_a}_chunk_{idx}")
            self.assertNotIn(item["chunk_uid"], seen_ids)
            seen_ids.add(item["chunk_uid"])
            meta = item["metadata"]
            for req_key in (
                "chunk_uid",
                "document_id",
                "class_id",
                "subject_id",
                "curriculum_id",
                "document_type",
                "document_role",
                "chunk_index",
                "original_filename",
            ):
                self.assertIn(req_key, meta)
            self.assertEqual(meta["document_id"], doc_a)
            self.assertEqual(meta["class_id"], self.refs["class_9_id"])
            self.assertEqual(meta["subject_id"], self.refs["math_id"])
            self.assertEqual(meta["curriculum_id"], self.refs["pctb_id"])
            self.assertEqual(meta["document_role"], "syllabus_source")
            self.assertEqual(meta["original_filename"], "syllabus_a.txt")
            self.assertEqual(len(item["embedding"]), 384)


if __name__ == "__main__":
    unittest.main()
