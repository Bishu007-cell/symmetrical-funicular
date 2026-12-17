"""Application configuration for Personal Productivity Manager."""

from __future__ import annotations

import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
INSTANCE_DIR = BASE_DIR / "instance"
STORAGE_DIR = BASE_DIR / "storage"
LOGS_DIR = BASE_DIR / "logs"

DB_PATH = INSTANCE_DIR / "productivity.db"


def _get_or_create_secret_key() -> str:
    """Return a persistent local secret key stored in instance/secret.key."""
    env_key = os.environ.get("PRODUCTIVITY_SECRET_KEY")
    if env_key:
        return env_key
    INSTANCE_DIR.mkdir(parents=True, exist_ok=True)
    key_file = INSTANCE_DIR / "secret.key"
    if key_file.exists():
        stored = key_file.read_text(encoding="utf-8").strip()
        if stored:
            return stored
    generated = secrets.token_hex(32)
    key_file.write_text(generated, encoding="utf-8")
    return generated


class Config:
    """Default configuration for the local-first Flask application."""

    APP_NAME = "NexusFlow Productivity"
    HOST = os.environ.get("PRODUCTIVITY_HOST", "127.0.0.1")
    PORT = int(os.environ.get("PRODUCTIVITY_PORT", "5000"))
    DEBUG = os.environ.get("PRODUCTIVITY_DEBUG", "0") == "1"

    SECRET_KEY = _get_or_create_secret_key()

    # Database
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "PRODUCTIVITY_DATABASE_URI", f"sqlite:///{DB_PATH.as_posix()}"
    )
    DB_FILE_PATH = DB_PATH

    # Storage paths
    ATTACHMENTS_DIR = STORAGE_DIR / "attachments"
    VOICE_NOTES_DIR = STORAGE_DIR / "voice_notes"
    IMAGES_DIR = STORAGE_DIR / "images"
    EXPORTS_DIR = STORAGE_DIR / "exports"
    BACKUPS_DIR = STORAGE_DIR / "backups"
    LOGS_DIR = LOGS_DIR

    # File upload security
    MAX_CONTENT_LENGTH = 50 * 1024 * 1024  # 50 MB
    ALLOWED_ATTACHMENT_EXTENSIONS = {
        "pdf", "doc", "docx", "xls", "xlsx", "txt", "md", "csv",
        "zip", "png", "jpg", "jpeg", "gif", "webp", "svg",
        "mp3", "wav", "ogg", "webm", "m4a",
    }
    ALLOWED_IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "gif", "webp"}
    ALLOWED_AUDIO_EXTENSIONS = {"webm", "ogg", "wav", "mp3", "m4a"}

    # Scheduler
    SCHEDULER_API_ENABLED = False
    REMINDER_CHECK_INTERVAL_SECONDS = 15

    # Default preferences
    DEFAULT_TIMEZONE = "UTC"
    DEFAULT_DATE_FORMAT = "%Y-%m-%d"
    DEFAULT_TIME_FORMAT = "%H:%M"
    DEFAULT_BACKUP_RETENTION = 14
    VOICE_TRANSCRIPTION_LANGUAGE = os.environ.get("PRODUCTIVITY_VOICE_LANGUAGE", "auto")


class TestConfig(Config):
    """Isolated configuration for automated tests."""

    TESTING = True
    SECRET_KEY = "test-secret-key"
