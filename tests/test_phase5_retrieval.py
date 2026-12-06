"""Phase 5.5 Semantic Search and Retrieval TDD unit, integration, and failure tests."""

from __future__ import annotations

import io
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
from app.services.embedding_service import EmbeddingError, clear_model_cache
from app.services.exceptions import ValidationError
from app.services.retrieval_service import (
    build_chroma_where_filter,
    cosine_distance_to_similarity,
    search_documents,
    validate_search_request,
)
from app.services.vector_store_service import VectorStoreError, clear_client_cache
from tests.test_phase5_embeddings import _FakeSentenceTransformer


class _StubCollection:
    """In-memory stub simulating ChromaDB collection query/get/count behavior."""

    def __init__(self, records: list[dict] | None = None, *, raise_on_query: bool = False) -> None:
        self.records = records or []
        self.raise_on_query = raise_on_query
        self.last_query_kwargs: dict | None = None

    def count(self) -> int:
        return len(self.records)

    def get(self, where=None, include=None):
        matched = self._filter(where)
        return {
            "ids": [r["id"] for r in matched],
            "documents": [r["document"] for r in matched],
            "metadatas": [r["metadata"] for r in matched],
        }

    def query(self, *, query_embeddings, n_results, where=None, include=None):
        if self.raise_on_query:
            raise RuntimeError("chromadb internal error")
        self.last_query_kwargs = {
            "query_embeddings": query_embeddings,
            "n_results": n_results,
            "where": where,
            "include": include,
        }
        matched = self._filter(where)[:n_results]
        return {
            "ids": [[r["id"] for r in matched]],
            "documents": [[r["document"] for r in matched]],
            "metadatas": [[r["metadata"] for r in matched]],
            "distances": [[r["distance"] for r in matched]],
        }

    def _filter(self, where):
        if not where:
            return list(self.records)
        clauses = where["$and"] if "$and" in where else [where]
        out = []
        for rec in self.records:
            meta = rec["metadata"]
            if all(meta.get(k) == v for clause in clauses for k, v in clause.items()):
                out.append(rec)
        return out


class RetrievalUnitTestCase(unittest.TestCase):
    """Unit tests for query validation, E5 query prefix, filters, distance/similarity, and errors."""

    def setUp(self) -> None:
        clear_model_cache()
        clear_client_cache()

    def tearDown(self) -> None:
        clear_model_cache()
        clear_client_cache()

    def test_validate_search_request_rejects_invalid_queries_and_params(self) -> None:
        with self.assertRaises(ValidationError):
            validate_search_request(None, {})
        with self.assertRaises(ValidationError):
            validate_search_request(None, {"query": ""})
        with self.assertRaises(ValidationError):
            validate_search_request(None, {"query": "   \n\t "})
        with self.assertRaises(ValidationError):
            validate_search_request(None, {"query": "a" * 1001}, max_query_length=1000)
        with self.assertRaises(ValidationError):
            validate_search_request(None, {"query": "Matrices", "top_k": 0})
        with self.assertRaises(ValidationError):
            validate_search_request(None, {"query": "Matrices", "top_k": True})
        with self.assertRaises(ValidationError):
            validate_search_request(None, {"query": "Matrices", "top_k": 30}, max_top_k=25)
        with self.assertRaises(ValidationError):
            validate_search_request(None, {"query": "Matrices", "max_distance": -0.1})
        with self.assertRaises(ValidationError):
            validate_search_request(None, {"query": "Matrices", "max_distance": 2.5})
        with self.assertRaises(ValidationError):
            validate_search_request(None, {"query": "Matrices", "document_role": "invalid_role"})
        with self.assertRaises(ValidationError):
            validate_search_request(None, {"query": "Matrices", "document_type": "BlogPost"})

    def test_build_chroma_where_filter_constructs_single_and_compound_filters(self) -> None:
        self.assertIsNone(build_chroma_where_filter({}))
        self.assertEqual(
            build_chroma_where_filter({"class_id": 9}),
            {"class_id": 9},
        )
        self.assertEqual(
            build_chroma_where_filter({"class_id": 9, "subject_id": 1, "document_role": "syllabus_source"}),
            {
                "$and": [
                    {"class_id": 9},
                    {"subject_id": 1},
                    {"document_role": "syllabus_source"},
                ]
            },
        )

    def test_cosine_distance_to_similarity_conversion(self) -> None:
        self.assertEqual(cosine_distance_to_similarity(0.0), 1.0)
        self.assertEqual(cosine_distance_to_similarity(0.25), 0.75)
        self.assertEqual(cosine_distance_to_similarity(1.0), 0.0)
        self.assertEqual(cosine_distance_to_similarity(1.5), -0.5)

    def test_search_documents_applies_e5_query_prefix_and_max_distance(self) -> None:
        fake_model = _FakeSentenceTransformer(dimension=384)
        stub_col = _StubCollection(
            records=[
                {
                    "id": "doc_2_chunk_0",
                    "document": "Rational numbers can be written as p/q.",
                    "distance": 0.18,
                    "metadata": {
                        "chunk_uid": "doc_2_chunk_0",
                        "document_id": 2,
                        "chunk_index": 0,
                        "class_id": 9,
                        "class_name": "Class 9",
                        "subject_id": 1,
                        "subject_name": "Mathematics",
                        "curriculum_id": 1,
                        "curriculum_code": "PCTB",
                        "document_type": "Textbook",
                        "document_role": "content_source",
                        "original_filename": "math9.pdf",
                    },
                },
                {
                    "id": "doc_2_chunk_9",
                    "document": "Unrelated far chunk.",
                    "distance": 0.92,
                    "metadata": {
                        "chunk_uid": "doc_2_chunk_9",
                        "document_id": 2,
                        "chunk_index": 9,
                        "class_id": 9,
                        "subject_id": 1,
                        "curriculum_id": 1,
                        "document_type": "Textbook",
                        "document_role": "content_source",
                        "original_filename": "math9.pdf",
                    },
                },
            ]
        )

        res = search_documents(
            None,
            {"query": "Define rational numbers", "class_id": 9, "top_k": 5, "max_distance": 0.5},
            collection_override=stub_col,
            model_instance=fake_model,
        )

        self.assertEqual(
            fake_model.calls[0]["sentences"],
            ["query: Define rational numbers"],
        )
        self.assertEqual(res["results_count"], 1)
        item = res["results"][0]
        self.assertEqual(item["chunk_id"], "doc_2_chunk_0")
        self.assertEqual(item["cosine_distance"], 0.18)
        self.assertEqual(item["cosine_similarity"], 0.82)
        self.assertIsNone(item["source"]["chapter"])
        self.assertIsNone(item["source"]["topic"])

    def test_empty_collection_and_chroma_and_embedding_failures(self) -> None:
        fake_model = _FakeSentenceTransformer(dimension=384)
        empty_col = _StubCollection(records=[])
        empty_res = search_documents(
            None,
            {"query": "What is a logarithm?"},
            collection_override=empty_col,
            model_instance=fake_model,
        )
        self.assertEqual(empty_res["results_count"], 0)
        self.assertEqual(empty_res["results"], [])

        broken_col = _StubCollection(
            records=[{"id": "1", "document": "x", "distance": 0.1, "metadata": {"document_id": 1}}],
            raise_on_query=True,
        )
        with self.assertRaises(VectorStoreError):
            search_documents(
                None,
                {"query": "What is a logarithm?"},
                collection_override=broken_col,
                model_instance=fake_model,
            )

        with patch(
            "app.services.embedding_service._default_model_loader",
            side_effect=RuntimeError("model unavailable"),
        ):
            with self.assertRaises(EmbeddingError):
                search_documents(
                    None,
                    {"query": "What is a logarithm?"},
                    collection_override=broken_col,
                )


class RetrievalIntegrationAndApiTestCase(unittest.TestCase):
    """Integration tests with real SQLite, real ChromaDB, and Flask retrieval API."""

    def setUp(self) -> None:
        clear_model_cache()
        clear_client_cache()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_root = Path(self.temp_dir.name)
        self.db_path = self.temp_root / "database" / "test_examcraft.db"
        self.storage_dir = self.temp_root / "storage"
        self.vector_dir = self.temp_root / "vector_store"

        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": self.db_path,
                "STORAGE_DIR": self.storage_dir,
                "VECTOR_STORE_DIR": self.vector_dir,
                "CHROMA_COLLECTION_NAME": "test_retrieval_chunks",
                "CHUNK_SIZE": 220,
                "CHUNK_OVERLAP": 30,
            }
        )
        self.client = self.app.test_client()
        self.refs = self._setup_subjects_and_docs()

    def tearDown(self) -> None:
        clear_model_cache()
        clear_client_cache()
        self.temp_dir.cleanup()

    def _setup_subjects_and_docs(self) -> dict[str, int]:
        classes = self.client.get("/api/classes").get_json()["data"]
        class_9 = next(c for c in classes if c["grade_level"] == 9)
        class_1 = next(c for c in classes if c["grade_level"] == 1)

        # Map English to Class 9 in isolated test DB to verify cross-subject filtering
        conn = sqlite3.connect(self.db_path)
        eng_id = conn.execute("SELECT id FROM subjects WHERE code = 'ENG';").fetchone()[0]
        math_id = conn.execute("SELECT id FROM subjects WHERE code = 'MATH';").fetchone()[0]
        conn.execute(
            "INSERT OR IGNORE INTO class_subjects (class_id, subject_id) VALUES (?, ?);",
            (class_9["id"], eng_id),
        )
        conn.commit()
        conn.close()

        pctb_id = self.client.get("/api/curricula").get_json()["data"][0]["id"]

        def upload_and_index(filename: str, text: str, doc_type: str, subj_id: int) -> int:
            resp = self.client.post(
                "/api/documents",
                data={
                    "class_id": str(class_9["id"]),
                    "subject_id": str(subj_id),
                    "curriculum_id": str(pctb_id),
                    "document_type": doc_type,
                    "academic_year": "2026-2027",
                    "file": (io.BytesIO(text.encode("utf-8")), filename),
                },
                content_type="multipart/form-data",
            )
            self.assertEqual(resp.status_code, 201)
            doc_id = resp.get_json()["data"]["id"]
            with patch(
                "app.services.embedding_service._default_model_loader",
                return_value=_FakeSentenceTransformer(dimension=384),
            ):
                idx = self.client.post(f"/api/documents/{doc_id}/index", json={})
                self.assertEqual(idx.status_code, 200)
            return doc_id

        syl_id = upload_and_index(
            "math9_syllabus.txt",
            "Syllabus Scope: Unit 1 Real Numbers and Unit 2 Logarithms are examinable.",
            "Syllabus",
            math_id,
        )
        tb_id = upload_and_index(
            "math9_textbook.txt",
            "Textbook Explanation: A rational number is expressed as p/q where q is not zero.",
            "Textbook",
            math_id,
        )
        eng_id_doc = upload_and_index(
            "english9_notes.txt",
            "English Grammar: Parts of speech include nouns, verbs, and adjectives.",
            "Notes",
            eng_id,
        )

        return {
            "class_9_id": class_9["id"],
            "class_1_id": class_1["id"],
            "math_id": math_id,
            "eng_id": eng_id,
            "pctb_id": pctb_id,
            "syl_id": syl_id,
            "tb_id": tb_id,
            "eng_doc_id": eng_id_doc,
        }

    def test_retrieval_api_filters_by_subject_and_preserves_syllabus_vs_textbook(self) -> None:
        fake_model = _FakeSentenceTransformer(dimension=384)
        with patch(
            "app.services.embedding_service._default_model_loader",
            return_value=fake_model,
        ):
            # 1. Status endpoint
            status_resp = self.client.get("/api/retrieval/status")
            self.assertEqual(status_resp.status_code, 200)
            self.assertEqual(status_resp.get_json()["data"]["total_vectors"], 3)

            # 2. Subject filter: Math only -> excludes English doc
            math_resp = self.client.post(
                "/api/retrieval/search",
                json={
                    "query": "Explain rational numbers",
                    "class_id": self.refs["class_9_id"],
                    "subject_id": self.refs["math_id"],
                    "top_k": 5,
                },
            )
            self.assertEqual(math_resp.status_code, 200)
            math_data = math_resp.get_json()
            self.assertEqual(math_data["results_count"], 2)
            self.assertTrue(
                all(r["source"]["subject_id"] == self.refs["math_id"] for r in math_data["results"])
            )
            roles = {r["source"]["document_role"] for r in math_data["results"]}
            self.assertEqual(roles, {"syllabus_source", "content_source"})
            self.assertNotIn("embedding", math_data["results"][0])

            # 3. Role filter: syllabus_source only
            syl_resp = self.client.post(
                "/api/retrieval/search",
                json={
                    "query": "Which units are examinable?",
                    "class_id": self.refs["class_9_id"],
                    "subject_id": self.refs["math_id"],
                    "document_role": "syllabus_source",
                    "top_k": 5,
                },
            )
            self.assertEqual(syl_resp.status_code, 200)
            syl_results = syl_resp.get_json()["results"]
            self.assertEqual(len(syl_results), 1)
            self.assertEqual(syl_results[0]["source"]["document_role"], "syllabus_source")
            self.assertEqual(syl_results[0]["document_id"], self.refs["syl_id"])

            # 4. Role filter: content_source only
            tb_resp = self.client.post(
                "/api/retrieval/search",
                json={
                    "query": "Definition of rational number",
                    "class_id": self.refs["class_9_id"],
                    "subject_id": self.refs["math_id"],
                    "document_role": "content_source",
                    "top_k": 5,
                },
            )
            self.assertEqual(tb_resp.status_code, 200)
            tb_results = tb_resp.get_json()["results"]
            self.assertEqual(len(tb_results), 1)
            self.assertEqual(tb_results[0]["source"]["document_role"], "content_source")
            self.assertEqual(tb_results[0]["document_id"], self.refs["tb_id"])

            # 5. Valid class with no matching documents -> empty results array
            empty_class_resp = self.client.post(
                "/api/retrieval/search",
                json={"query": "Real numbers", "class_id": self.refs["class_1_id"]},
            )
            self.assertEqual(empty_class_resp.status_code, 200)
            self.assertEqual(empty_class_resp.get_json()["results_count"], 0)
            self.assertEqual(empty_class_resp.get_json()["results"], [])

    def test_retrieval_api_validation_and_error_responses(self) -> None:
        self.assertEqual(
            self.client.post("/api/retrieval/search", json={}).status_code, 400
        )
        self.assertEqual(
            self.client.post("/api/retrieval/search", json={"query": "   "}).status_code, 400
        )
        self.assertEqual(
            self.client.post(
                "/api/retrieval/search", json={"query": "Matrices", "class_id": 99999}
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.post(
                "/api/retrieval/search", json={"query": "Matrices", "subject_id": 99999}
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.post(
                "/api/retrieval/search", json={"query": "Matrices", "top_k": 100}
            ).status_code,
            400,
        )


if __name__ == "__main__":
    unittest.main()
