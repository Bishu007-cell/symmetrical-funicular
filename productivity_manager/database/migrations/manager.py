"""Safe, non-destructive SQLite schema migration manager."""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from sqlalchemy import text
from sqlalchemy.engine import Engine

logger = logging.getLogger(__name__)


def _backup_sqlite_before_migration(engine: Engine, backup_dir: Path | None) -> None:
    """Create a transaction-safe SQLite backup before running pending migrations."""
    if backup_dir is None:
        return
    url_str = str(engine.url)
    if not url_str.startswith("sqlite:///"):
        return
    db_file = Path(url_str.replace("sqlite:///", "", 1))
    if not db_file.exists() or db_file.stat().st_size == 0:
        return

    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    dest = backup_dir / f"pre_migration_{stamp}.db"
    src_conn = sqlite3.connect(str(db_file))
    dst_conn = sqlite3.connect(str(dest))
    try:
        src_conn.backup(dst_conn)
        logger.info("Created pre-migration SQLite backup at %s", dest)
    finally:
        dst_conn.close()
        src_conn.close()


def _migration_001_initial_indexes(conn) -> None:
    """Ensure extra helpful composite indexes exist."""
    conn.execute(
        text(
            "CREATE INDEX IF NOT EXISTS ix_notes_updated_at ON notes (updated_at DESC);"
        )
    )
    conn.execute(
        text(
            "CREATE INDEX IF NOT EXISTS ix_tasks_status_priority ON tasks (status, priority);"
        )
    )


MIGRATIONS: list[tuple[str, str, Callable]] = [
    ("001_initial_indexes", "Add composite performance indexes", _migration_001_initial_indexes),
]


def run_safe_migrations(engine: Engine, backup_dir: Path | None = None) -> None:
    """Verify schema_migrations table and apply any unapplied migrations safely."""
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version TEXT PRIMARY KEY,
                    description TEXT NOT NULL,
                    applied_at TEXT NOT NULL
                );
                """
            )
        )
        applied = {
            row[0]
            for row in conn.execute(text("SELECT version FROM schema_migrations;")).fetchall()
        }

    pending = [m for m in MIGRATIONS if m[0] not in applied]
    if not pending:
        return

    _backup_sqlite_before_migration(engine, backup_dir)

    for version, description, fn in pending:
        with engine.begin() as conn:
            fn(conn)
            conn.execute(
                text(
                    "INSERT INTO schema_migrations (version, description, applied_at) "
                    "VALUES (:version, :description, :applied_at);"
                ),
                {
                    "version": version,
                    "description": description,
                    "applied_at": datetime.now(timezone.utc).isoformat(),
                },
            )
            logger.info("Applied migration %s: %s", version, description)
