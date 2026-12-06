# ExamCraft AI

**Organization:** Alams Schooling Pakistan  

ExamCraft AI is an AI-powered examination paper generation platform designed to support Classes 1–9 and configurable subjects (beginning with Class 9 Mathematics under the Punjab Curriculum and Textbook Board (PCTB) curriculum).

## Technology Stack

- **Frontend:** HTML, CSS, JavaScript (served separately on port `5500`)
- **Backend:** Python, Flask, Flask-CORS, python-dotenv (running on port `5000`)
- **Database:** SQLite (`database/examcraft.db`) with versioned migrations
- **Future Vector Store:** ChromaDB (planned for Phase 5)

## Project Structure

```text
ExamCraft AI/
│
├── frontend/
│   ├── index.html
│   ├── css/
│   │   ├── style.css
│   │   ├── dashboard.css
│   │   └── generator.css
│   ├── js/
│   │   ├── api.js
│   │   ├── app.js
│   │   ├── dashboard.js
│   │   └── generator.js
│   └── assets/
│
├── backend/
│   ├── .venv/
│   ├── app/
│   │   ├── __init__.py
│   │   ├── config.py
│   │   ├── database.py
│   │   ├── routes/
│   │   │   ├── __init__.py
│   │   │   ├── health.py
│   │   │   ├── dashboard.py
│   │   │   ├── classes.py
│   │   │   └── configurations.py
│   │   ├── services/
│   │   │   ├── __init__.py
│   │   │   ├── exceptions.py
│   │   │   ├── dashboard_service.py
│   │   │   ├── class_service.py
│   │   │   └── configuration_service.py
│   │   └── models/
│   │       ├── __init__.py
│   │       └── schemas.py
│   ├── .env
│   ├── .env.example
│   ├── requirements.txt
│   └── run.py
│
├── database/
│   └── examcraft.db
├── storage/
├── vector_store/
├── tests/
├── docs/
├── .gitignore
└── README.md
```

## Python Environment Setup

Open Windows PowerShell in the project root (`D:\ExamCraft AI`):

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

## Dependency Installation

With the virtual environment activated inside `backend\`:

```powershell
python -m pip install --upgrade pip
pip install -r requirements.txt
```

## Environment Variables

Copy `backend\.env.example` to `backend\.env` and adjust settings if needed (already configured for local development). Never commit `backend\.env` to Git.

## Running the Applications

Run the backend and frontend in **two separate PowerShell terminals** from `D:\ExamCraft AI`.

### Terminal 1 — Start Flask Backend (Port 5000)

```powershell
cd "D:\ExamCraft AI\backend"
.\.venv\Scripts\Activate.ps1
python run.py
```

### Terminal 2 — Start Frontend Static Server (Port 5500)

```powershell
cd "D:\ExamCraft AI\frontend"
python -m http.server 5500 --bind 127.0.0.1
```

Open `http://127.0.0.1:5500` in your browser.

## API Endpoints (Phases 3–4)

- `GET /api/health` — Backend health status
- `GET /api/dashboard/stats` — Live dashboard counts and recent paper configuration activity
- `GET /api/classes` — Active classes (Classes 1–9)
- `GET /api/classes/<class_id>/subjects` — Active subjects mapped to the selected class
- `GET /api/curricula` — Active curricula (PCTB)
- `GET /api/examination-patterns` — Active examination patterns (School, Board)
- `POST /api/paper-configurations` — Validate and save a draft examination paper configuration
- `GET /api/paper-configurations` — List saved draft configurations
- `GET /api/paper-configurations/<id>` — Retrieve a saved configuration
- `DELETE /api/paper-configurations/<id>` — Delete a saved configuration
- `GET /api/documents/meta` — Supported document types, formats, statuses, and upload limit
- `GET /api/documents` — List uploaded documents with search and filters
- `POST /api/documents` — Upload a document (`PDF`, `DOCX`, `TXT`), store metadata, and extract text
- `GET /api/documents/<id>` — Retrieve document details and extracted text
- `PUT /api/documents/<id>` — Replace an uploaded document file and re-extract text
- `DELETE /api/documents/<id>` — Delete a document record and managed storage files
- `POST /api/documents/<id>/process` — Process text extraction and chunking for a stored document
- `POST /api/documents/<id>/reprocess` — Reprocess text extraction and chunking for a stored document
- `GET /api/documents/<id>/chunks` — List persisted text chunks and metadata for a document
- `POST /api/documents/<id>/chunk` — Generate or regenerate chunks for a processed document (`chunk_size`, `chunk_overlap`)
- `POST /api/documents/<id>/embeddings` — Generate numerical embeddings (`intfloat/multilingual-e5-small`, 384-d) for a document's chunks
- `POST /api/documents/<id>/index` — Index document chunks and embeddings into persistent ChromaDB (`vector_store/`)
- `GET /api/documents/<id>/index` — Inspect ChromaDB indexing status and stored vector count for a document
- `GET /api/retrieval/status` — Inspect ChromaDB collection readiness, available roles, and retrieval limits
- `POST /api/retrieval/search` — Perform semantic search with metadata filtering (`class_id`, `subject_id`, `curriculum_id`, `document_type`, `document_role`, `document_id`, `chapter`, `topic`, `top_k`, `max_distance`)

## Vector Store & Running Tests

- **ChromaDB Location:** `vector_store/` (collection: `examcraft_document_chunks`, cosine similarity). See [docs/phase5_3_vector_storage.md](docs/phase5_3_vector_storage.md), [docs/phase5_5_semantic_search_retrieval.md](docs/phase5_5_semantic_search_retrieval.md), and [docs/phase5_6_retrieval_quality_verification.md](docs/phase5_6_retrieval_quality_verification.md).
- **Run Automated Tests:**

```powershell
cd "D:\ExamCraft AI"
.\backend\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## SQLite Database Location

- **Path:** `database/examcraft.db` (relative to project root)
- Automatically runs versioned migrations (`schema_migrations`) and idempotent reference seeding on backend startup. See [docs/phase3_database_schema.md](docs/phase3_database_schema.md), [docs/phase4_database_schema.md](docs/phase4_database_schema.md), and [docs/phase5_1_chunking_schema.md](docs/phase5_1_chunking_schema.md).
