"""SQLite database engine, session management, and pragma configuration."""

from __future__ import annotations

import logging
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Generator

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, scoped_session, sessionmaker

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    """Base declarative class for all SQLAlchemy models."""


_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None
SessionLocal: scoped_session[Session] | None = None


def utcnow() -> datetime:
    """Return current UTC datetime (naive UTC for SQLite consistency)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _configure_sqlite_connection(dbapi_connection, _connection_record) -> None:
    """Enforce foreign keys and WAL mode on every SQLite connection."""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys = ON;")
    cursor.execute("PRAGMA journal_mode = WAL;")
    cursor.execute("PRAGMA synchronous = NORMAL;")
    cursor.execute("PRAGMA temp_store = MEMORY;")
    cursor.close()


def get_engine(database_uri: str | None = None) -> Engine:
    """Return or initialize the singleton SQLAlchemy engine."""
    global _engine, _session_factory, SessionLocal
    if _engine is None:
        if not database_uri:
            raise RuntimeError("Database URI must be provided on first initialization.")
        if database_uri.startswith("sqlite:///"):
            db_path = Path(database_uri.replace("sqlite:///", "", 1))
            db_path.parent.mkdir(parents=True, exist_ok=True)
        _engine = create_engine(
            database_uri,
            connect_args={"check_same_thread": False, "timeout": 30},
            future=True,
            pool_pre_ping=True,
        )
        event.listen(_engine, "connect", _configure_sqlite_connection)
        _session_factory = sessionmaker(
            bind=_engine, autoflush=False, autocommit=False, expire_on_commit=False
        )
        SessionLocal = scoped_session(_session_factory)
    return _engine


def reset_engine() -> None:
    """Dispose the current engine (used in tests or clean shutdown)."""
    global _engine, _session_factory, SessionLocal
    if SessionLocal is not None:
        SessionLocal.remove()
        SessionLocal = None
    if _engine is not None:
        _engine.dispose()
        _engine = None
    _session_factory = None


def get_session() -> Session:
    """Return the active scoped session."""
    if SessionLocal is None:
        raise RuntimeError("Database not initialized. Call init_db() first.")
    return SessionLocal()


@contextmanager
def db_session() -> Generator[Session, None, None]:
    """Transactional context manager with an isolated Session per block."""
    if _session_factory is None:
        raise RuntimeError("Database not initialized. Call init_db() first.")
    session = _session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def init_db(database_uri: str, backup_dir: Path | None = None) -> Engine:
    """Connect to SQLite, create missing tables, and run safe migrations."""
    engine = get_engine(database_uri)

    # Import models so all metadata tables are registered on Base.metadata
    from . import models  # noqa: F401
    from .migrations.manager import run_safe_migrations

    Base.metadata.create_all(bind=engine)
    run_safe_migrations(engine, backup_dir=backup_dir)

    with engine.connect() as conn:
        fk_status = conn.execute(text("PRAGMA foreign_keys;")).scalar()
        wal_status = conn.execute(text("PRAGMA journal_mode;")).scalar()
        logger.info(
            "SQLite connected (foreign_keys=%s, journal_mode=%s)",
            fk_status,
            wal_status,
        )
    return engine
