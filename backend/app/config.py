"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BACKEND_DIR.parent

# Load environment variables from backend/.env if present
load_dotenv(BACKEND_DIR / ".env")


def _parse_bool(value: str | None, default: bool = False) -> bool:
    """Parse boolean environment variable values safely."""
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_optional_float(value: str | None, default: float | None = None) -> float | None:
    """Parse an optional floating-point environment variable safely."""
    if value is None or not value.strip():
        return default
    return float(value.strip())


def _parse_origins(raw_origins: str | None) -> list[str]:
    """Parse comma-separated CORS origins, rejecting empty entries and wildcards."""
    if not raw_origins:
        return ["http://127.0.0.1:5500", "http://localhost:5500"]
    origins = [origin.strip() for origin in raw_origins.split(",") if origin.strip()]
    return [origin for origin in origins if origin != "*"]


def _resolve_project_path(raw_path: str | None, default_rel: str) -> Path:
    """Resolve a path relative to project root when not absolute."""
    target = Path(raw_path or default_rel)
    if target.is_absolute():
        return target
    return (PROJECT_ROOT / target).resolve()


class Config:
    """Base configuration for ExamCraft AI Flask backend."""

    PROJECT_NAME: str = "ExamCraft AI"
    ORGANIZATION: str = "Alams Schooling Pakistan"

    ENV: str = os.getenv("FLASK_ENV", "development")
    DEBUG: bool = _parse_bool(os.getenv("FLASK_DEBUG"), default=False)
    SECRET_KEY: str = os.getenv("SECRET_KEY", "dev-insecure-fallback-change-in-env")

    HOST: str = os.getenv("BACKEND_HOST", "127.0.0.1")
    PORT: int = int(os.getenv("BACKEND_PORT", "5000"))

    CORS_ALLOWED_ORIGINS: list[str] = _parse_origins(
        os.getenv("CORS_ALLOWED_ORIGINS")
    )

    DATABASE_PATH: Path = _resolve_project_path(
        os.getenv("DATABASE_PATH"), "database/examcraft.db"
    )
    STORAGE_DIR: Path = _resolve_project_path(os.getenv("STORAGE_DIR"), "storage")
    MAX_UPLOAD_SIZE_MB: int = int(os.getenv("MAX_UPLOAD_SIZE_MB", "25"))
    MAX_CONTENT_LENGTH: int = MAX_UPLOAD_SIZE_MB * 1024 * 1024
    CHUNK_SIZE: int = int(os.getenv("CHUNK_SIZE", "800"))
    CHUNK_OVERLAP: int = int(os.getenv("CHUNK_OVERLAP", "120"))
    EMBEDDING_MODEL_NAME: str = os.getenv(
        "EMBEDDING_MODEL_NAME", "intfloat/multilingual-e5-small"
    )
    EMBEDDING_DEVICE: str = os.getenv("EMBEDDING_DEVICE", "cpu")
    EMBEDDING_BATCH_SIZE: int = int(os.getenv("EMBEDDING_BATCH_SIZE", "32"))
    EMBEDDING_NORMALIZE: bool = _parse_bool(
        os.getenv("EMBEDDING_NORMALIZE"), default=True
    )
    EMBEDDING_PASSAGE_PREFIX: str = os.getenv("EMBEDDING_PASSAGE_PREFIX", "")
    EMBEDDING_QUERY_PREFIX: str = os.getenv("EMBEDDING_QUERY_PREFIX", "")
    PREWARM_EMBEDDING_MODEL: bool = _parse_bool(
        os.getenv("PREWARM_EMBEDDING_MODEL"), default=True
    )
    VECTOR_STORE_DIR: Path = _resolve_project_path(
        os.getenv("VECTOR_STORE_DIR"), "vector_store"
    )
    CHROMA_COLLECTION_NAME: str = os.getenv(
        "CHROMA_COLLECTION_NAME", "examcraft_document_chunks"
    )
    CHROMA_ANONYMIZED_TELEMETRY: bool = _parse_bool(
        os.getenv("CHROMA_ANONYMIZED_TELEMETRY"), default=False
    )
    RETRIEVAL_DEFAULT_TOP_K: int = int(os.getenv("RETRIEVAL_DEFAULT_TOP_K", "5"))
    RETRIEVAL_MAX_TOP_K: int = int(os.getenv("RETRIEVAL_MAX_TOP_K", "25"))
    RETRIEVAL_MAX_QUERY_LENGTH: int = int(
        os.getenv("RETRIEVAL_MAX_QUERY_LENGTH", "1000")
    )
    RETRIEVAL_DEFAULT_MAX_DISTANCE: float | None = _parse_optional_float(
        os.getenv("RETRIEVAL_DEFAULT_MAX_DISTANCE"), default=None
    )
    LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO").upper()
    LOG_DIR: Path = BACKEND_DIR / "logs"

    # LLM Provider Integration (Phase 6.1)
    LLM_PROVIDER: str = os.getenv("LLM_PROVIDER", "").strip().lower()
    LLM_API_KEY: str = os.getenv("LLM_API_KEY", "").strip()
    LLM_MODEL: str = os.getenv("LLM_MODEL", "gemini-3.5-flash-lite").strip()
    LLM_TIMEOUT_SECONDS: float = float(os.getenv("LLM_TIMEOUT_SECONDS", "45"))
    LLM_MAX_RETRIES: int = int(os.getenv("LLM_MAX_RETRIES", "2"))
    LLM_MAX_OUTPUT_TOKENS: int = int(os.getenv("LLM_MAX_OUTPUT_TOKENS", "8192"))
    LLM_MIN_OUTPUT_TOKENS: int = int(os.getenv("LLM_MIN_OUTPUT_TOKENS", "512"))
    LLM_MODEL_OUTPUT_LIMIT: int = int(os.getenv("LLM_MODEL_OUTPUT_LIMIT", "65536"))
    LLM_MODEL_INPUT_LIMIT: int = int(os.getenv("LLM_MODEL_INPUT_LIMIT", "1048576"))
    LLM_MAX_INPUT_TOKENS: int | None = (
        int(os.getenv("LLM_MAX_INPUT_TOKENS", "").strip())
        if os.getenv("LLM_MAX_INPUT_TOKENS", "").strip()
        else None
    )
    LLM_CONTEXT_TOKEN_BUDGET: int = int(os.getenv("LLM_CONTEXT_TOKEN_BUDGET", "2500"))
    LLM_ESTIMATED_CHARS_PER_TOKEN: float = float(os.getenv("LLM_ESTIMATED_CHARS_PER_TOKEN", "4.0"))
    LLM_MAX_INPUT_CHARS: int = int(os.getenv("LLM_MAX_INPUT_CHARS", "24000"))
    LLM_TEMPERATURE: float = float(os.getenv("LLM_TEMPERATURE", "0.2"))
    LLM_GEMINI_BASE_URL: str = os.getenv(
        "LLM_GEMINI_BASE_URL",
        "https://generativelanguage.googleapis.com/v1beta",
    ).strip()

    # Flask JSON settings
    JSON_SORT_KEYS: bool = False
