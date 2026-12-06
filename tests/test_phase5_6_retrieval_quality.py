"""Phase 5.6 Retrieval Quality Verification, Filtering, Threshold & Separation Tests."""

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
from app.services.exceptions import ValidationError
from app.services.retrieval_service import search_documents, validate_search_request
from app.services.vector_store_service import clear_client_cache, get_chroma_client, get_or_create_collection
from tests.test_phase5_embeddings import _FakeSentenceTransformer
from tests.test_phase5_retrieval import _StubCollection


def _compute_p_r_mrr(retrieved_ids: list[str], relevant_ids: set[str], k: int) -> tuple[float, float, float]:
    """Compute Precision@K, Recall@K, and Reciprocal Rank for one evaluated query."""
    top = retrieved_ids[:k]
    hits = sum(1 for cid in top if cid in relevant_ids)
    precision = hits / len(top) if top else 0.0
    recall = hits / len(relevant_ids) if relevant_ids else 0.0
    rr = 0.0
    for rank, cid in enumerate(retrieved_ids, start=1):
        if cid in relevant_ids:
            rr = 1.0 / rank
            break
    return precision, recall, rr


class RetrievalQualityUnitTestCase(unittest.TestCase):
    """Unit tests for configurable thresholds, ranking order, attribution hygiene, and fixture validity."""

    def setUp(self) -> None:
        clear_model_cache()
        clear_client_cache()

    def tearDown(self) -> None:
        clear_model_cache()
        clear_client_cache()

    def test_default_max_distance_enforced_and_explicit_null_overrides(self) -> None:
        fake_model = _FakeSentenceTransformer(dimension=384)
        stub_col = _StubCollection(
            records=[
                {
                    "id": "doc_2_chunk_1",
                    "document": "A rational number is expressed as p/q.",
                    "distance": 0.11,
                    "metadata": {"chunk_uid": "doc_2_chunk_1", "document_id": 2, "chunk_index": 1},
                },
                {
                    "id": "doc_2_chunk_15",
                    "document": "Photosynthesis unrelated high-distance mock chunk.",
                    "distance": 0.24,
                    "metadata": {"chunk_uid": "doc_2_chunk_15", "document_id": 2, "chunk_index": 15},
                },
            ]
        )

        # Default threshold 0.175 excludes distance 0.24 while keeping 0.11
        filtered = search_documents(
            None,
            {"query": "Define rational numbers"},
            default_max_distance=0.175,
            collection_override=stub_col,
            model_instance=fake_model,
        )
        self.assertEqual(filtered["max_distance"], 0.175)
        self.assertEqual([r["chunk_id"] for r in filtered["results"]], ["doc_2_chunk_1"])

        # Strict threshold returns empty list instead of misleading hits
        strict_empty = search_documents(
            None,
            {"query": "Explain photosynthesis"},
            default_max_distance=0.05,
            collection_override=stub_col,
            model_instance=fake_model,
        )
        self.assertEqual(strict_empty["results_count"], 0)
        self.assertEqual(strict_empty["results"], [])

        # Explicit null overrides configured default threshold
        unfiltered = search_documents(
            None,
            {"query": "Define rational numbers", "max_distance": None},
            default_max_distance=0.175,
            collection_override=stub_col,
            model_instance=fake_model,
        )
        self.assertIsNone(unfiltered["max_distance"])
        self.assertEqual(unfiltered["results_count"], 2)

        with self.assertRaises(ValidationError):
            validate_search_request(None, {"query": "test"}, default_max_distance=2.5)

    def test_results_sorted_ascending_by_distance_and_attribution_clean(self) -> None:
        fake_model = _FakeSentenceTransformer(dimension=384)
        stub_col = _StubCollection(
            records=[
                {
                    "id": "doc_2_chunk_5",
                    "document": "Zero is a rational number.",
                    "distance": 0.145,
                    "metadata": {
                        "chunk_uid": "doc_2_chunk_5",
                        "document_id": 2,
                        "chunk_index": 5,
                        "original_filename": "Class_9_Mathematics_Definitions (2).pdf",
                        "class_id": 9,
                        "class_name": "Class 9",
                        "subject_id": 1,
                        "subject_name": "Mathematics",
                        "curriculum_id": 1,
                        "curriculum_code": "PCTB",
                        "document_type": "Notes",
                        "document_role": "supplementary",
                        "storage_path": "D:\\secret\\path.pdf",
                    },
                },
                {
                    "id": "doc_2_chunk_1",
                    "document": "Rational numbers definition.",
                    "distance": 0.105,
                    "metadata": {
                        "chunk_uid": "doc_2_chunk_1",
                        "document_id": 2,
                        "chunk_index": 1,
                        "original_filename": "Class_9_Mathematics_Definitions (2).pdf",
                        "class_id": 9,
                        "class_name": "Class 9",
                        "subject_id": 1,
                        "subject_name": "Mathematics",
                        "curriculum_id": 1,
                        "curriculum_code": "PCTB",
                        "document_type": "Notes",
                        "document_role": "supplementary",
                        "chapter": "Unit 1",
                        "topic": "Real Numbers",
                    },
                },
            ]
        )

        res = search_documents(
            None,
            {"query": "rational numbers", "top_k": 5},
            collection_override=stub_col,
            model_instance=fake_model,
        )
        self.assertEqual([r["chunk_id"] for r in res["results"]], ["doc_2_chunk_1", "doc_2_chunk_5"])
        top = res["results"][0]
        self.assertEqual(top["cosine_distance"], 0.105)
        self.assertEqual(top["cosine_similarity"], 0.895)
        self.assertEqual(top["source"]["chapter"], "Unit 1")
        self.assertEqual(top["source"]["topic"], "Real Numbers")
        serialized = json.dumps(res)
        self.assertNotIn("storage_path", serialized)
        self.assertNotIn("D:\\\\secret", serialized)
        self.assertNotIn("embedding", top)

    def test_evaluation_fixture_structure_and_ranking_metrics(self) -> None:
        fixture_path = PROJECT_ROOT / "tests" / "fixtures" / "phase5_6_retrieval_cases.json"
        self.assertTrue(fixture_path.exists())
        data = json.loads(fixture_path.read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(data["relevant_queries"]), 10)
        self.assertGreaterEqual(len(data["irrelevant_queries"]), 5)
        self.assertGreaterEqual(len(data["ambiguous_queries"]), 4)
        self.assertFalse(data["metadata"]["real_syllabus_available"])

        p3, r3, rr = _compute_p_r_mrr(["c1", "c2", "c3"], {"c2", "c3", "c4"}, 3)
        self.assertAlmostEqual(p3, 2 / 3)
        self.assertAlmostEqual(r3, 2 / 3)
        self.assertAlmostEqual(rr, 0.5)


class RetrievalQualityIntegrationTestCase(unittest.TestCase):
    """Integration verification for multi-class/all-filter isolation and syllabus vs textbook separation."""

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
                "CHROMA_COLLECTION_NAME": "test_p56_chunks",
                "CHUNK_SIZE": 300,
                "CHUNK_OVERLAP": 30,
                "RETRIEVAL_DEFAULT_MAX_DISTANCE": None,
            }
        )
        self.client = self.app.test_client()
        self.refs = self._seed_documents()

    def tearDown(self) -> None:
        clear_model_cache()
        clear_client_cache()
        self.temp_dir.cleanup()

    def _seed_documents(self) -> dict[str, int]:
        classes = self.client.get("/api/classes").get_json()["data"]
        class_9 = next(c for c in classes if c["grade_level"] == 9)
        class_8 = next(c for c in classes if c["grade_level"] == 8)
        pctb_id = self.client.get("/api/curricula").get_json()["data"][0]["id"]

        conn = sqlite3.connect(self.db_path)
        math_id = conn.execute("SELECT id FROM subjects WHERE code = 'MATH';").fetchone()[0]
        conn.execute(
            "INSERT OR IGNORE INTO class_subjects (class_id, subject_id) VALUES (?, ?);",
            (class_8["id"], math_id),
        )
        conn.commit()
        conn.close()

        def upload_and_index(cls_id: int, filename: str, text: str, doc_type: str) -> int:
            resp = self.client.post(
                "/api/documents",
                data={
                    "class_id": str(cls_id),
                    "subject_id": str(math_id),
                    "curriculum_id": str(pctb_id),
                    "document_type": doc_type,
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

        syl_9 = upload_and_index(
            class_9["id"],
            "class9_math_syllabus.txt",
            "Examinable Syllabus Topics: Unit 1 Real Numbers and Unit 2 Logarithms only.",
            "Syllabus",
        )
        tb_9 = upload_and_index(
            class_9["id"],
            "class9_math_textbook.txt",
            "Textbook Unit 1 Real Numbers and Unit 10 Complex Numbers (excluded topic explanation).",
            "Textbook",
        )
        tb_8 = upload_and_index(
            class_8["id"],
            "class8_math_textbook.txt",
            "Class 8 Mathematics textbook explaining rational powers and integers.",
            "Textbook",
        )

        # Attach optional chapter/topic metadata on Class 9 Textbook vector directly to verify optional filtering
        chroma_client = get_chroma_client(self.vector_dir)
        collection = get_or_create_collection(chroma_client, "test_p56_chunks")
        existing = collection.get(where={"document_id": tb_9}, include=["metadatas", "documents", "embeddings"])
        updated_meta = dict(existing["metadatas"][0])
        updated_meta["chapter"] = "Unit 10"
        updated_meta["topic"] = "Complex Numbers"
        collection.upsert(
            ids=existing["ids"],
            embeddings=existing["embeddings"],
            documents=existing["documents"],
            metadatas=[updated_meta],
        )

        return {
            "class_9_id": class_9["id"],
            "class_8_id": class_8["id"],
            "math_id": math_id,
            "pctb_id": pctb_id,
            "syl_9": syl_9,
            "tb_9": tb_9,
            "tb_8": tb_8,
        }

    def test_all_metadata_filters_cross_class_isolation_and_syllabus_separation(self) -> None:
        with patch(
            "app.services.embedding_service._default_model_loader",
            return_value=_FakeSentenceTransformer(dimension=384),
        ):
            # 1. Cross-class isolation: Class 9 filter excludes Class 8 Math textbook
            c9_resp = self.client.post(
                "/api/retrieval/search",
                json={"query": "Real numbers textbook", "class_id": self.refs["class_9_id"]},
            )
            self.assertEqual(c9_resp.status_code, 200)
            c9_ids = {r["document_id"] for r in c9_resp.get_json()["results"]}
            self.assertEqual(c9_ids, {self.refs["syl_9"], self.refs["tb_9"]})
            self.assertNotIn(self.refs["tb_8"], c9_ids)

            # 2. Document ID isolation
            doc_resp = self.client.post(
                "/api/retrieval/search",
                json={"query": "Integers", "document_id": self.refs["tb_8"]},
            )
            self.assertEqual(doc_resp.status_code, 200)
            self.assertEqual([r["document_id"] for r in doc_resp.get_json()["results"]], [self.refs["tb_8"]])

            # 3. Scenario A vs Scenario B vs Scenario C: out-of-syllabus topic in textbook
            tb_topic = self.client.post(
                "/api/retrieval/search",
                json={
                    "query": "Complex Numbers",
                    "class_id": self.refs["class_9_id"],
                    "subject_id": self.refs["math_id"],
                    "document_role": "content_source",
                    "chapter": "Unit 10",
                    "topic": "Complex Numbers",
                },
            )
            self.assertEqual(tb_topic.status_code, 200)
            self.assertEqual(tb_topic.get_json()["results_count"], 1)
            self.assertEqual(tb_topic.get_json()["results"][0]["document_id"], self.refs["tb_9"])

            syl_topic = self.client.post(
                "/api/retrieval/search",
                json={
                    "query": "Complex Numbers",
                    "class_id": self.refs["class_9_id"],
                    "subject_id": self.refs["math_id"],
                    "document_role": "syllabus_source",
                },
            )
            self.assertEqual(syl_topic.status_code, 200)
            syl_hits = syl_topic.get_json()["results"]
            self.assertEqual(len(syl_hits), 1)
            self.assertNotIn("Complex Numbers", syl_hits[0]["content"])
            self.assertEqual(syl_hits[0]["source"]["document_role"], "syllabus_source")

            # 4. Missing optional chapter metadata returns empty cleanly (no error)
            missing_chapter = self.client.post(
                "/api/retrieval/search",
                json={"query": "Real numbers", "document_id": self.refs["syl_9"], "chapter": "Unit 99"},
            )
            self.assertEqual(missing_chapter.status_code, 200)
            self.assertEqual(missing_chapter.get_json()["results_count"], 0)

            # 5. Configured default max_distance surfaced in status and enforced when no hits qualify
            class _OrthogonalQueryEncoder(_FakeSentenceTransformer):
                def encode(self, sentences, *, batch_size=32, normalize_embeddings=True, show_progress_bar=False):
                    # Flip direction to last dimension so cosine_distance against [1/(i+1)] hits is ~1.0
                    vec = [0.0] * self.dimension
                    vec[-1] = 1.0
                    return [vec for _ in sentences]

            self.app.config["RETRIEVAL_DEFAULT_MAX_DISTANCE"] = 0.01
            st_resp = self.client.get("/api/retrieval/status")
            self.assertEqual(st_resp.status_code, 200)
            self.assertEqual(st_resp.get_json()["data"]["default_max_distance"], 0.01)

            clear_model_cache()
            with patch(
                "app.services.embedding_service._default_model_loader",
                return_value=_OrthogonalQueryEncoder(dimension=384),
            ):
                empty_by_thresh = self.client.post(
                    "/api/retrieval/search",
                    json={"query": "Unrelated topic", "class_id": self.refs["class_9_id"]},
                )
            self.assertEqual(empty_by_thresh.status_code, 200)
            self.assertEqual(empty_by_thresh.get_json()["max_distance"], 0.01)
            self.assertEqual(empty_by_thresh.get_json()["results_count"], 0)
            self.assertEqual(empty_by_thresh.get_json()["results"], [])


if __name__ == "__main__":
    unittest.main()
