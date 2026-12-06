"""SQLite database connection and initialization helpers."""

from __future__ import annotations

import logging
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from flask import Flask, current_app, g

from app.models.schemas import apply_migrations, seed_reference_data
from app.services.chunking_service import (
    DEFAULT_CHUNK_OVERLAP,
    DEFAULT_CHUNK_SIZE,
    backfill_missing_chapters,
    backfill_missing_chunks,
)

logger = logging.getLogger(__name__)


def get_db_connection(db_path: str | Path) -> sqlite3.Connection:
    """Create a configured SQLite connection with safe defaults.

    Ensures the parent directory exists, enables foreign key enforcement,
    and configures row_factory for dict-like column access.
    """
    resolved_path = Path(db_path)
    resolved_path.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(str(resolved_path), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


@contextmanager
def db_session(db_path: str | Path) -> Iterator[sqlite3.Connection]:
    """Context manager for safe transactional SQLite usage outside Flask requests."""
    conn = get_db_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_db() -> sqlite3.Connection:
    """Return a request-scoped SQLite connection stored on Flask's `g`."""
    if "db" not in g:
        db_path = current_app.config["DATABASE_PATH"]
        g.db = get_db_connection(db_path)
    return g.db


def close_db(exception: BaseException | None = None) -> None:
    """Close the request-scoped SQLite connection if opened."""
    conn: sqlite3.Connection | None = g.pop("db", None)
    if conn is not None:
        conn.close()


def initialize_database(
    db_path: str | Path,
    *,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
) -> Path:
    """Ensure the database exists, apply schema migrations, and seed reference data."""
    resolved_path = Path(db_path)
    resolved_path.parent.mkdir(parents=True, exist_ok=True)

    with db_session(resolved_path) as conn:
        schema_version = apply_migrations(conn)
        seed_reference_data(conn)
        backfilled = backfill_missing_chunks(
            conn,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
        )
        backfill_missing_chapters(
            conn,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
        )
        conn.execute("SELECT 1;").fetchone()

    logger.info(
        "SQLite database initialized at %s (schema_version=%s, backfilled_docs=%s)",
        resolved_path,
        schema_version,
        backfilled,
    )
    return resolved_path


def init_app(app: Flask) -> None:
    """Register database teardown hooks and initialize the SQLite file."""
    app.teardown_appcontext(close_db)
    initialize_database(
        app.config["DATABASE_PATH"],
        chunk_size=int(app.config.get("CHUNK_SIZE", DEFAULT_CHUNK_SIZE)),
        chunk_overlap=int(app.config.get("CHUNK_OVERLAP", DEFAULT_CHUNK_OVERLAP)),
    )
