# ExamCraft AI — Phase 5.6: Retrieval Quality Verification and Evaluation

**Organization:** Alams Schooling Pakistan  
**Date:** 2026-12-05  
**Phase Status:** COMPLETE (Real-document syllabus-vs-textbook cross-comparison remains pending upload of `Syllabus` and `Textbook` PDFs)

---

## 1. Evaluation Objectives

Phase 5.6 evaluates the semantic retrieval layer built in Phase 5.5 (`retrieval_service.py`, `embedding_service.py`, `vector_store_service.py`, `retrieval.py`, `retrieval.js`) prior to Phase 6 AI question generation. Specifically, it verifies:
1. Retrieval accuracy on real educational content from Class 9 Mathematics.
2. Score distributions across relevant, irrelevant, and ambiguous queries.
3. Empirical justification and configurability of cosine distance acceptance thresholds (`max_distance` / `RETRIEVAL_DEFAULT_MAX_DISTANCE`).
4. Correctness of all 8 metadata filters and isolation across classes, subjects, documents, and roles.
5. Separation between `syllabus_source`, `content_source`, and `supplementary` documents.
6. Ranking quality (`Precision@K`, `Recall@K`, `MRR`), source attribution completeness, and frontend console accuracy.

---

## 2. Test Dataset and Query Categories

Evaluation dataset stored at [`tests/fixtures/phase5_6_retrieval_cases.json`](../tests/fixtures/phase5_6_retrieval_cases.json) (`23` real-model queries + `1` simulated/pending out-of-syllabus definition):
- **A. Relevant Queries (`12` queries, `rel_01`–`rel_12`):** Authored only after inspecting all `63` chunks of Document ID 2 across Units 1, 2, 3, 4, 7, 11, 12, and 13, with manually labeled ground-truth `expected_relevant_chunks`.
- **B. Irrelevant Queries (`6` queries, `irr_01`–`irr_06`):** Biology, Physics, Chemistry, and History concepts absent from Document ID 2.
- **C. Ambiguous Queries (`5` queries, `amb_01`–`amb_05`):** Broad/underspecified queries (`Explain numbers.`, `Define a function.`, `What is a formula?`, `Explain the chapter.`, `What is a set?`).
- **D. Out-of-Syllabus Scenarios (`oos_01`):** Marked `unverified_on_real_syllabus_doc` because no dedicated `Syllabus` document exists in `database/examcraft.db`; verified via isolated fixture integration tests.

---

## 3. Actual Source Documents Used

- **Real Database Document (`database/examcraft.db`):**
  - **Document ID:** `2`
  - **Filename:** `Class_9_Mathematics_Definitions (2).pdf`
  - **Scope Metadata:** `class_id=9` (`Class 9`), `subject_id=1` (`Mathematics`), `curriculum_id=1` (`PCTB`), `document_type="Notes"`, `document_role="supplementary"`, `processing_status="Processed"`
  - **Indexed Vectors:** `63` deterministic chunks (`doc_2_chunk_0`..`doc_2_chunk_62`) in ChromaDB `examcraft_document_chunks` (`vector_store/`, cosine distance, `intfloat/multilingual-e5-small` 384-d).
- **Simulated / Isolated Fixtures (`tests/test_phase5_6_retrieval_quality.py`):** Temporary SQLite DBs + temporary ChromaDB directories containing synthetic `Syllabus` (`syllabus_source`), Class 9 `Textbook` (`content_source`), and Class 8 `Textbook` documents with mocked deterministic embeddings.

---

## 4. Relevant Query Results (Real Model on Document ID 2, `top_k=5`)

| ID | Query | Expected Chunks | Top Hit (`#1`) | #1 Dist | #1 Sim | P@3 | P@5 | R@5 | RR |
|---|---|---|---|---:|---:|---:|---:|---:|---:|
| `rel_01` | Define rational numbers. | `1, 2, 5` | `doc_2_chunk_1` | 0.1101 | 0.8899 | 0.667 | 0.600 | 1.000 | 1.000 |
| `rel_02` | What are irrational numbers? | `1, 2, 3, 4` | `doc_2_chunk_2` | 0.1257 | 0.8743 | 1.000 | 0.800 | 1.000 | 1.000 |
| `rel_03` | Explain common and natural logarithms. | `7, 8, 10` | `doc_2_chunk_10` | 0.0899 | 0.9101 | 1.000 | 0.600 | 1.000 | 1.000 |
| `rel_04` | What is an antilogarithm? | `9, 10` | `doc_2_chunk_9` | 0.1344 | 0.8656 | 0.667 | 0.400 | 1.000 | 1.000 |
| `rel_05` | Explain characteristic and mantissa of a logarithm. | `8, 9` | `doc_2_chunk_8` | 0.0784 | 0.9216 | 0.667 | 0.400 | 1.000 | 1.000 |
| `rel_06` | Define proper and improper subsets. | `13, 14` | `doc_2_chunk_14` | 0.1133 | 0.8867 | 0.667 | 0.400 | 1.000 | 1.000 |
| `rel_07` | How are HCF and LCM related to two polynomials? | `16, 17, 18` | `doc_2_chunk_18` | 0.1151 | 0.8849 | 1.000 | 0.600 | 1.000 | 1.000 |
| `rel_08` | What is the slope or gradient of a line? | `30, 31` | `doc_2_chunk_30` | 0.1088 | 0.8912 | 0.667 | 0.400 | 1.000 | 1.000 |
| `rel_09` | Define centroid and orthocentre of a triangle. | `39, 40, 41, 42` | `doc_2_chunk_42` | 0.1140 | 0.8860 | 1.000 | 0.800 | 1.000 | 1.000 |
| `rel_10` | What is the difference between discrete and continuous data? | `46, 47` | `doc_2_chunk_47` | 0.1413 | 0.8587 | 0.667 | 0.400 | 1.000 | 1.000 |
| `rel_11` | Define arithmetic mean, median, and mode. | `50, 51, 53, 54, 55` | `doc_2_chunk_51` | 0.1211 | 0.8789 | 0.667 | 0.800 | 0.800 | 1.000 |
| `rel_12` | Define probability and sample space. | `55, 56, 57, 58` | `doc_2_chunk_58` | 0.1278 | 0.8722 | 1.000 | 0.600 | 0.750 | 1.000 |

All `12/12` queries retrieved an exact relevant chunk at Rank `#1` (`MRR = 1.000`).

---

## 5. Irrelevant Query Results (Real Model on Document ID 2)

| ID | Query | Subject Domain | #1 Hit | #1 Cosine Dist | #1 Cosine Sim | Observed Snippet |
|---|---|---|---|---:|---:|---|
| `irr_01` | Explain photosynthesis in plants. | Biology | `doc_2_chunk_15` | 0.1840 | 0.8160 | Power set / universal set 1–10 (unrelated math) |
| `irr_02` | Describe the human digestive system. | Biology | `doc_2_chunk_57` | 0.1886 | 0.8114 | Favourable outcome / rolling dice (unrelated math) |
| `irr_03` | What is Newton's second law of motion? | Physics | `doc_2_chunk_31` | 0.2088 | 0.7912 | Slope/gradient of an inclined path (unrelated math) |
| `irr_04` | Explain the structure of a plant cell. | Biology | `doc_2_chunk_49` | 0.1899 | 0.8101 | Class limits in frequency distribution (unrelated math) |
| `irr_05` | Describe covalent and ionic chemical bonding. | Chemistry | `doc_2_chunk_18` | 0.1995 | 0.8005 | LCM x HCF polynomial identity (unrelated math) |
| `irr_06` | What caused the Industrial Revolution in Europe? | History | `doc_2_chunk_40` | 0.2765 | 0.7235 | Centroid of a triangle (unrelated math) |

Notice that without a `max_distance` cutoff, ChromaDB dense nearest-neighbor search always returns `top_k` mathematics chunks with seemingly high cosine similarity (`0.7235–0.8160`) even for non-mathematics queries. Similarity scores are cosine geometry metrics, **not** calibrated probabilities or confidence percentages.

---

## 6. Ambiguous Query Results (Real Model on Document ID 2)

| ID | Query | #1 Hit | #1 Cosine Dist | #1 Cosine Sim | Assessment |
|---|---|---|---:|---:|---|
| `amb_01` | Explain numbers. | `doc_2_chunk_1` | 0.1394 | 0.8606 | Retrieves Unit 1 Real/Rational/Irrational Numbers |
| `amb_02` | Define a function. | `doc_2_chunk_36` | 0.1303 | 0.8697 | Retrieves Unit 10 Quadratic Function; note `doc_2_chunk_15` warns section 3.3 functions is excluded from 2027 smart syllabus |
| `amb_03` | What is a formula? | `doc_2_chunk_36` | 0.1644 | 0.8356 | Picks quadratic formula arbitrarily; topic underspecified |
| `amb_04` | Explain the chapter. | `doc_2_chunk_29` | 0.1902 | 0.8098 | Falls in irrelevant band (`>= 0.1840`); too vague to answer |
| `amb_05` | What is a set? | `doc_2_chunk_11` | 0.1482 | 0.8518 | Retrieves Unit 3 Set/Singleton/Empty Set |

---

## 7. Similarity and Distance Analysis

Top-1 cosine distance summary across all 23 real-model queries:
- **Relevant Top-1:** `min = 0.0784`, `max = 0.1413`, `mean = 0.1150` (`cosine_similarity`: `0.8587–0.9216`)
- **Irrelevant Top-1:** `min = 0.1840`, `max = 0.2765`, `mean = 0.2079` (`cosine_similarity`: `0.7235–0.8160`)
- **Ambiguous Top-1:** `min = 0.1303`, `max = 0.1902`, `mean = 0.1545` (`cosine_similarity`: `0.8098–0.8697`)

**Important Overlap Finding:** While Top-1 distances separate cleanly (`<= 0.1413` relevant vs `>= 0.1840` irrelevant), secondary relevant chunks overlap slightly at the boundary: in `rel_10` (*"What is the difference between discrete and continuous data?"*), relevant secondary chunk `doc_2_chunk_46` scored `0.1841` (`sim 0.8159`), whereas `irr_01` (*"Explain photosynthesis in plants."*) scored `0.1840` (`sim 0.8160`). Thus, `0.80` or `0.81` cosine similarity cannot universally separate relevant vs irrelevant prose across arbitrary documents.

---

## 8. Threshold Calibration

Empirical sweep across candidate `max_distance` values on the 23 real-model queries (`34` expected relevant hits present within top-5):

| `max_distance` | Min Similarity | Relevant Queries Answered | Relevant Chunks Kept | Irrelevant FP Queries | Ambiguous Answered |
|---:|---:|---:|---:|---:|---:|
| `0.130` | `0.870` | 10 / 12 | 19 / 34 | 0 / 6 | 0 / 5 |
| `0.140` | `0.860` | 11 / 12 | 22 / 34 | 0 / 6 | 2 / 5 |
| `0.150` | `0.850` | 12 / 12 | 29 / 34 | 0 / 6 | 3 / 5 |
| `0.160` | `0.840` | 12 / 12 | 31 / 34 | 0 / 6 | 3 / 5 |
| `0.175` | `0.825` | **12 / 12** | **33 / 34** | **0 / 6** | **4 / 5** (`amb_04` dropped) |
| `0.185` | `0.815` | 12 / 12 | 34 / 34 | **1 / 6** (`irr_01`) | 4 / 5 |
| `0.200` | `0.800` | 12 / 12 | 34 / 34 | **4 / 6** | 5 / 5 |
| `0.250` | `0.750` | 12 / 12 | 34 / 34 | **5 / 6** | 5 / 5 |

**Design Decision:**
- **Calibrated benchmark threshold:** `0.175` cleanly answers `12/12` relevant queries, preserves `33/34` top-5 relevant chunks, rejects `6/6` irrelevant queries (`0` false positives), and rejects completely vague `amb_04` (*"Explain the chapter."*).
- **Configurable server default:** Added `RETRIEVAL_DEFAULT_MAX_DISTANCE` in [`backend/app/config.py`](../backend/app/config.py), [`.env`](../backend/.env), and [`backend/app/services/retrieval_service.py`](../backend/app/services/retrieval_service.py). Kept unset (`None`) out-of-the-box so long multi-paragraph future textbooks are not silently over-filtered without calibration, while operators or Phase 6 can enable `RETRIEVAL_DEFAULT_MAX_DISTANCE=0.175` globally or pass `max_distance=0.175` per search request / UI input. Any request with configured/requested threshold whose hits exceed `max_distance` returns `200 OK` with `results_count: 0` and `results: []`.

---

## 9. Metadata Filter Verification

All 8 filters (`class_id`, `subject_id`, `curriculum_id`, `document_id`, `document_type`, `document_role`, `chapter`, `topic`), 6-field compound `$and` filters, missing optional fields, and invalid parameter validation (`400`) passed on **both**:
1. **Live real ChromaDB (`Document ID 2`):** Verified all 20 positive, empty-match, optional-missing, combined, and invalid-input HTTP checks against Document ID 2 (`63` vectors untouched).
2. **Isolated integration tests ([`tests/test_phase5_6_retrieval_quality.py`](../tests/test_phase5_6_retrieval_quality.py)):** Verified Class 9 vs. Class 8 cross-class isolation, document ID isolation, indexed `chapter`/`topic` exact filtering, missing optional `chapter` returning `0`, and `RETRIEVAL_DEFAULT_MAX_DISTANCE` cutoff returning empty `[]`.

---

## 10. Syllabus / Textbook Separation Verification

- **Real-Document Reality:** As of 2026-12-05, `database/examcraft.db` contains **only Document ID 2** (`document_type="Notes"`, `document_role="supplementary"`). Therefore, cross-document comparison against a real `Syllabus` (`syllabus_source`) and `Textbook` (`content_source`) PDF remains **pending real document upload**. (Document ID 2 does contain inline notes excluding sections 3.3, 4.4, and 5.3 from the 2027 smart syllabus.)
- **Isolated Integration Verification:** [`test_phase5_6_retrieval_quality.py`](../tests/test_phase5_6_retrieval_quality.py) verified Scenarios A, B, and C using isolated `Syllabus` (`syllabus_source`) and `Textbook` (`content_source`) documents: a topic (`Complex Numbers`) present only in `content_source` retrieved cleanly under `document_role="content_source"`, while querying `document_role="syllabus_source"` did not report `Complex Numbers` as examinable.

---

## 11. Ranking Evaluation

Across the `12` manually labeled relevant queries on Document ID 2 (`top_k=5`, real `intfloat/multilingual-e5-small`):
- **Mean Reciprocal Rank (MRR):** **`1.000`** (`12/12` relevant queries placed a ground-truth chunk at rank `#1`)
- **Mean Precision@3:** **`0.8056`**
- **Mean Precision@5:** **`0.5667`** *(bounded mathematically by the fact that 7 of 12 queries only have 2–3 relevant chunks across the whole PDF, capping their maximum achievable P@5 at `0.40–0.60`)*
- **Mean Recall@5:** **`0.9625`**
- **Caveat:** These metrics measure `12` English definition queries against `1` crisp Notes document (`63` chunks). Larger multi-book corpora or long narrative textbook chapters will likely require higher `top_k` or Phase 6 verification once full textbooks and syllabi are ingested.

---

## 12. Frontend Verification

- **Verified via HTTP + DOM Marker Audit (`verify_phase5_6_live.py`):**
  - [`frontend/index.html`](../frontend/index.html), [`frontend/js/retrieval.js`](../frontend/js/retrieval.js), [`frontend/css/documents.css`](../frontend/css/documents.css) served `HTTP 200` on `http://127.0.0.1:5500`.
  - Code inspection & HTTP checks verified: Class -> Subject cascading (`handleClassChange`), Curriculum/Role/`top_k`/`max_distance` form inputs (`#ret-max-distance`), client-side validation (`query`, `top_k` `1–25`, `max_distance` `0.0–2.0`), loading indicator, empty-state threshold messaging, API error alert handling, cosine distance & similarity labels (without false probability/confidence wording), and complete source attribution fields (`Doc ID`, `Chunk Index`, `filename`, `chunk_id`, `class`, `subject`, `curriculum`, `document_type`, `document_role`, `chapter`, `topic`).
- **Not Verified Live in Headless/Desktop Browser:** Interactive DOM click/submit behavior in Chrome remains unverified because Chrome DevTools MCP browser automation is unavailable in this environment.

---

## 13. Issues Identified and Fixes Applied

1. **Missing Configurable Acceptance Threshold Default (`RETRIEVAL_DEFAULT_MAX_DISTANCE`):**
   - **Finding:** `search_documents()` had `max_distance` only per-request with no central config default or explicit opt-out semantics, causing out-of-domain queries like `"Explain photosynthesis in plants."` to return `top_k` math chunks by default when callers omitted `max_distance`.
   - **Fix:** Added `RETRIEVAL_DEFAULT_MAX_DISTANCE` in [`config.py`](../backend/app/config.py), [`.env`](../backend/.env), [`.env.example`](../backend/.env.example), [`retrieval_service.py`](../backend/app/services/retrieval_service.py), and [`retrieval.py`](../backend/app/routes/retrieval.py) (defaulting to `None`, supporting `"max_distance": null` explicit opt-out, surfaced in `GET /api/retrieval/status`), plus optional `Max Distance` input (`#ret-max-distance`) and threshold-aware empty messaging in [`frontend/index.html`](../frontend/index.html) and [`frontend/js/retrieval.js`](../frontend/js/retrieval.js).
2. **Incomplete Source Attribution Display in Frontend Cards (`retrieval.js`):**
   - **Finding:** Result cards displayed filename and `chunk_id`, omitting explicit `Doc ID` and `Chunk Index` labels.
   - **Fix:** Added `Doc ID` and `Chunk Index` pills in `renderResults()` and extracted `renderStatusSummary()` in [`frontend/js/retrieval.js`](../frontend/js/retrieval.js).
3. **Fake Encoder Collinearity Observed in Test Design (`test_phase5_6_retrieval_quality.py`):**
   - **Finding:** `_FakeSentenceTransformer` outputs collinear vectors (`cosine_distance = 0.0` for normalized vectors), so real non-zero distance cutoff testing required an orthogonal stub encoder in threshold integration tests rather than assuming collinear fake vectors test threshold rejection.

---

## 14. Automated Test Results

- **Complete Regression Suite (`python -m unittest discover -s tests -v`):** **`45` passed, `0` failed, `0` errors** (`20.319s`):
  - `test_foundation.py`: `4` passed (mocked/temp DB)
  - `test_phase3_api.py`: `4` passed (temp DB)
  - `test_phase4_documents.py`: `4` passed (temp DB/storage)
  - `test_phase5_chunking.py`: `8` passed (temp DB)
  - `test_phase5_embeddings.py`: `8` passed (unit/API with `_FakeSentenceTransformer`)
  - `test_phase5_vector_store.py`: `6` passed (unit/API with real ChromaDB + `_FakeSentenceTransformer`)
  - `test_phase5_retrieval.py`: `7` passed (unit/API with real ChromaDB + `_FakeSentenceTransformer`)
  - `test_phase5_6_retrieval_quality.py`: `4` passed (unit/API with real ChromaDB + stub encoders + fixture check)
- **Live Non-Mocked Real-Model E2E & Evaluation Runs (against `D:\ExamCraft AI\vector_store\` & `intfloat/multilingual-e5-small`):**
  - `evaluate_phase5_6_live.py`: `23/23` live evaluation queries executed cleanly; `MRR = 1.000`, `Recall@5 = 0.9625`.
  - `evaluate_filters_and_thresholds.py`: `20/20` live metadata filter & error-validation HTTP assertions passed on Document ID 2 (`63` vectors untouched).
  - `verify_phase5_6_live.py`: Live HTTP server (`5000`/`5500`) verified updated frontend assets (`HTTP 200`), `total_vectors == 63`, and `max_distance=0.175` passing relevant math query while returning `results_count: 0` on `"Explain photosynthesis in plants."`, `"What is Newton's second law of motion?"`, and `"Explain the chapter."`.

---

## 15. Remaining Limitations

1. **No Real Syllabus or Full Textbook Uploaded Yet:** Scenarios B and C (`syllabus_source` vs. `content_source` separation) are verified in isolated integration tests, not yet on real uploaded PCTB `Syllabus` and `Textbook` PDFs.
2. **Cosine Band Compression:** Dense E5 distances between borderline math sub-topics (`0.1841`) and unrelated biology text (`0.1840`) overlap near `0.184`; threshold `0.175` is empirically calibrated for crisp Class 9 Mathematics definitions and should be re-evaluated when long-form textbooks or additional subjects are ingested.
3. **Chapter/Topic Metadata Unpopulated During Ingestion:** Document chunk ingestion does not yet extract `chapter`/`topic` tags automatically (`null` on Document ID 2), so filtering by `chapter` or `topic` currently returns `0` matches on Document ID 2.
4. **Live Interactive Browser Verification Not Run:** UI verification rests on JS/HTML inspection and HTTP asset serving rather than automated Chrome clicks.
