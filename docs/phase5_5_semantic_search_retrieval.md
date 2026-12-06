# ExamCraft AI — Phase 5.5: Semantic Search and Intelligent Content Retrieval

## 1. Overview and Retrieval Architecture

Phase 5.5 implements semantic search and metadata-filtered retrieval on top of the Phase 5.1–5.4 document ingestion, chunking, embedding, and ChromaDB vector storage pipeline.

End-to-end flow:

```
HTTP Request (POST /api/retrieval/search)
  └─> retrieval_bp (backend/app/routes/retrieval.py)
        └─> retrieval_service.search_documents()
              ├─> validate_search_request()   (query, top_k, max_distance, DB ID checks, role/type checks)
              ├─> build_chroma_where_filter() (single dict or $and multi-field filter)
              ├─> collection.get(where=...)   (fast empty-match short-circuit & n_results cap)
              ├─> embedding_service.generate_embeddings(..., is_query=True)  ("query: " E5 prefix)
              ├─> collection.query(query_embeddings, n_results, where, include=["documents","metadatas","distances"])
              └─> _format_search_result()     (cosine_distance, cosine_similarity = 1 - distance, source attribution)
```

No LLM question generation, hybrid BM25/keyword fusion, cross-encoder reranking, or alternate vector collections are introduced in Phase 5.5; all vectors come strictly from the existing persistent `examcraft_document_chunks` collection in `vector_store/`.

---

## 2. Query Embedding Strategy and E5 Prefixing

- **Model:** `intfloat/multilingual-e5-small` (384 dimensions, normalized unit vectors via `EMBEDDING_NORMALIZE=True`, `cpu` device by default).
- **Reused Service:** `app.services.embedding_service.generate_embeddings(..., is_query=True)` applies `"query: "` prefixing (`EMBEDDING_QUERY_PREFIX`) to search queries while stored chunks were indexed with `"passage: "` (`is_query=False`).
- Using matched asymmetric E5 prefixes (`"query: "` vs `"passage: "`) preserves cosine geometry expected by `intfloat/multilingual-e5-small`.

---

## 3. ChromaDB Cosine Search and Similarity Scoring

- Collection `examcraft_document_chunks` is configured with HNSW cosine distance (`hnsw:space = "cosine"`).
- ChromaDB returns `cosine_distance` in `[0.0, 2.0]`, where `0.0` indicates identical normalized direction.
- `cosine_distance_to_similarity(distance)` computes `round(1.0 - float(distance), 4)`.
- Optional `max_distance` (`0.0 <= max_distance <= 2.0`) post-filters hits whose `cosine_distance > max_distance`, and hits are sorted ascending by `cosine_distance` (best matches first).
- Empty collections or metadata filter sets matching `0` vectors short-circuit cleanly with `results_count: 0`, avoiding ChromaDB `n_results > count` runtime errors.

---

## 4. Metadata Filtering Support

Supported exact-match metadata filters in `POST /api/retrieval/search`:

| Parameter | Type | Validation / Behavior |
|---|---|---|
| `class_id` | Integer (> 0) | Verified against SQLite `classes` table |
| `subject_id` | Integer (> 0) | Verified against SQLite `subjects` table |
| `curriculum_id` | Integer (> 0) | Verified against SQLite `curricula` table |
| `document_id` | Integer (> 0) | Scopes search to a single indexed document |
| `document_type` | String | `Syllabus`, `Textbook`, `Past Paper`, `Notes`, `Question Bank`, `Other` |
| `document_role` | String | `syllabus_source`, `content_source`, `supplementary` |
| `chapter` | String (<= 200 chars) | Exact match on stored scalar metadata (when populated) |
| `topic` | String (<= 200 chars) | Exact match on stored scalar metadata (when populated) |

When 1 filter is supplied, `build_chroma_where_filter()` emits `{field: value}`. When 2 or more filters are supplied, it emits `{"$and": [{...}, {...}]}` as required by ChromaDB.

---

## 5. Syllabus vs. Textbook Distinction (`document_role`)

`app.services.document_service.DOCUMENT_ROLE_MAP` maps uploaded document types to explicit semantic retrieval roles stored on every ChromaDB vector:

- `Syllabus` -> `syllabus_source` (prescribes scope, SLOs, topics, and weightage)
- `Textbook` -> `content_source` (authoritative instructional and definition material)
- `Notes`, `Past Paper`, `Question Bank`, `Other` -> `supplementary`

Callers in Phase 6 (Paper Generation) can execute separate role-filtered queries—for example filtering `document_role: "syllabus_source"` to check topic inclusion vs. `document_role: "content_source"` or `"supplementary"` to retrieve subject definitions and worked examples.

---

## 6. REST API Reference

### `GET /api/retrieval/status`

Returns ChromaDB collection readiness and retrieval defaults without raw vectors:

```json
{
  "status": "success",
  "data": {
    "collection_name": "examcraft_document_chunks",
    "total_vectors": 63,
    "distance_metric": "cosine",
    "similarity_formula": "1 - cosine_distance",
    "embedding_model": "intfloat/multilingual-e5-small",
    "default_top_k": 5,
    "max_top_k": 25,
    "available_roles": ["supplementary"],
    "supported_roles": ["syllabus_source", "content_source", "supplementary"]
  }
}
```

### `POST /api/retrieval/search`

**Request Body:**

```json
{
  "query": "Define rational and irrational numbers",
  "class_id": 9,
  "subject_id": 1,
  "curriculum_id": 1,
  "document_role": "supplementary",
  "top_k": 3,
  "max_distance": 0.25
}
```

**Success Response (`200 OK`):**

```json
{
  "status": "success",
  "success": true,
  "query": "Define rational and irrational numbers",
  "filters_applied": {
    "class_id": 9,
    "subject_id": 1,
    "curriculum_id": 1,
    "document_role": "supplementary"
  },
  "top_k": 3,
  "max_distance": 0.25,
  "distance_metric": "cosine",
  "similarity_formula": "1 - cosine_distance",
  "results_count": 3,
  "results": [
    {
      "chunk_id": "doc_2_chunk_1",
      "document_id": 2,
      "chunk_index": 1,
      "content": "...",
      "cosine_distance": 0.0937,
      "cosine_similarity": 0.9063,
      "source": {
        "filename": "Class_9_Mathematics_Definitions (2).pdf",
        "class_id": 9,
        "class_name": "Class 9",
        "subject_id": 1,
        "subject_name": "Mathematics",
        "curriculum_id": 1,
        "curriculum_code": "PCTB",
        "document_type": "Notes",
        "document_role": "supplementary",
        "academic_year": null,
        "edition": null,
        "chapter": null,
        "topic": null
      }
    }
  ]
}
```

**Security / Output Hygiene:** Raw embedding arrays and local filesystem paths (`storage_path`, `persist_directory`) are never exposed in retrieval responses.

---

## 7. Configurable Parameters

Configured in `backend/app/config.py` and `.env` / `.env.example`:

- `RETRIEVAL_DEFAULT_TOP_K` (default `5`)
- `RETRIEVAL_MAX_TOP_K` (default `25`)
- `RETRIEVAL_MAX_QUERY_LENGTH` (default `1000`)

---

## 8. Internal Retrieval Testing UI

Integrated directly into the **Document Library** view (`frontend/index.html`, `#retrieval-tester-card`, styled in `frontend/css/documents.css`, driven by `frontend/js/retrieval.js` and `frontend/js/api.js`):

- Displays live vector store status pill (`total_vectors`, model name).
- Supports query input, Class/Subject/Curriculum cascading dropdowns, Document Type, Document Role, `top_k` (1–25), optional `max_distance`, and optional `document_id`.
- Renders ranked result cards with chunk ID, cosine distance & similarity badges, source attribution chips, and full retrieved chunk text.

---

## 9. Live Verification Results (Real Model on Document ID 2)

Verified against a live Flask server and the real `Class_9_Mathematics_Definitions (2).pdf` document (`document_id=2`, 63 indexed vectors in `vector_store/`, `class_id=9`, `subject_id=1`, `curriculum_id=1`, `document_role="supplementary"`, real `intfloat/multilingual-e5-small` model on CPU):

| Query | Top Hit | Cosine Distance | Cosine Similarity | Warm Latency | Observed Relevance |
|---|---|---:|---:|---:|---|
| `Define rational and irrational numbers` | `doc_2_chunk_1` (`doc_2_chunk_2`, `doc_2_chunk_3`) | `0.0937` | `0.9063` | 51.53s cold load | Unit 1 Real Numbers, rational & irrational number definitions |
| `What is a logarithm?` | `doc_2_chunk_10` (`doc_2_chunk_7`, `doc_2_chunk_8`) | `0.1200` | `0.8800` | 0.07s warm | Unit 2 Logarithms, common/natural log and antilog definitions |
| `Explain factorization and algebraic manipulation` | `doc_2_chunk_16` (`doc_2_chunk_17`, `doc_2_chunk_19`) | `0.1338` | `0.8662` | 0.06s warm | Unit 4 Factorization and Algebraic Manipulation, HCF example |
| `Define probability and sample space` | `doc_2_chunk_58` (`doc_2_chunk_57`, `doc_2_chunk_55`) | `0.1199` | `0.8801` | 0.07s warm | Unit 13 Probability sample space and favourable outcome |
| `Define photosynthesis in plants` *(out-of-domain control)* | `doc_2_chunk_15` | `0.1843` | `0.8157` | 0.04s warm | Weakest match; cosine distance clearly higher than all math queries (`0.1843` vs `0.0937–0.1338`) |

Filter checks executed live:
- `document_role="supplementary"` -> HTTP `200`, `results_count=3`.
- `document_role="syllabus_source"` -> HTTP `200`, `results_count=0` (clean empty result).
- `class_id=1` -> HTTP `200`, `results_count=0` (clean empty result).
- `max_distance=0.25` -> HTTP `200`, `results_count=5`.
- Whitespace-only query -> HTTP `400`, `"Invalid semantic search request."`.

Automated full suite run (`python -m unittest discover -s tests -v`): **41 tests passed** (`0` failures, `0` errors), using temporary SQLite/ChromaDB directories and mocked embedding models for fast deterministic CI execution alongside the live E2E script above.

---

## 10. Known Limitations and Future Work

1. **Dense-only cosine compression:** As seen in the out-of-domain control query (`0.1843` distance / `0.8157` similarity), normalized E5 dense embeddings occupy a tight similarity band. Consumers using `max_distance` should calibrate thresholds empirically (e.g., `<= 0.16` for strict definition matching) or pair semantic scores with lexical/reranking signals in later phases.
2. **Cold start latency:** First query per process loads `intfloat/multilingual-e5-small` onto CPU (~25–50s); subsequent cached queries execute in `< 0.1s`.
3. **Chapter/topic sparsity:** `chapter` and `topic` metadata filters only match documents indexed with non-null chapter/topic tags (`Document ID 2` currently has `null` for both).
4. **No Syllabus uploaded yet:** As of Phase 5.5 verification, `available_roles` in `vector_store/` contains `["supplementary"]`; uploading and indexing an official PCTB Class 9 Mathematics `Syllabus` PDF will populate `syllabus_source` vectors for Phase 6.
