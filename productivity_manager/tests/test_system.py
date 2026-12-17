"""Comprehensive tests for persistence, reminders, backups, attachments, and restart recovery."""

from __future__ import annotations

import io
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app import create_app
from config import TestConfig
from database.database import db_session, reset_engine, utcnow
from database.models import Attachment, Note, NotificationHistory, Project, Reminder, Task
from services.backup_service import create_backup, restore_backup_archive, verify_backup_archive
from services.scheduler_service import process_due_reminders


@pytest.fixture()
def isolated_app(tmp_path):
    """Create an isolated Flask app backed by a temporary SQLite DB and storage."""
    db_file = tmp_path / "instance" / "test_productivity.db"

    class LocalTestConfig(TestConfig):
        DB_FILE_PATH = db_file
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{db_file.as_posix()}"
        ATTACHMENTS_DIR = tmp_path / "storage" / "attachments"
        VOICE_NOTES_DIR = tmp_path / "storage" / "voice_notes"
        IMAGES_DIR = tmp_path / "storage" / "images"
        EXPORTS_DIR = tmp_path / "storage" / "exports"
        BACKUPS_DIR = tmp_path / "storage" / "backups"
        LOGS_DIR = tmp_path / "logs"

    reset_engine()
    app = create_app(LocalTestConfig, start_jobs=False)
    yield app, LocalTestConfig, tmp_path
    reset_engine()


def test_restart_preserves_data_and_state(isolated_app):
    app1, cfg, _ = isolated_app
    client1 = app1.test_client()

    # Create note, project, and task
    res = client1.post("/projects/create", data={"name": "Apollo", "status": "Active"}, follow_redirects=True)
    assert res.status_code == 200

    res = client1.post("/notes/create", data={"title": "Persistent Note", "content": "Hello SQLite"}, follow_redirects=True)
    assert res.status_code == 200

    res = client1.post("/tasks/create", data={"title": "Ship v1", "status": "In Progress", "priority": "High"}, follow_redirects=True)
    assert res.status_code == 200

    # Simulate full application restart
    reset_engine()
    app2 = create_app(cfg, start_jobs=False)
    client2 = app2.test_client()

    dash = client2.get("/dashboard")
    assert dash.status_code == 200
    assert b"Apollo" in dash.data
    assert b"Persistent Note" in dash.data
    assert b"Ship v1" in dash.data


def test_reminder_persistence_deduplication_and_recurrence(isolated_app):
    _, _, _ = isolated_app
    past = utcnow() - timedelta(minutes=5)

    with db_session() as db:
        rem = Reminder(
            title="Daily Standup",
            remind_date=past.date(),
            remind_time=past.time().replace(microsecond=0),
            next_trigger_at=past,
            recurrence="daily",
            recurrence_interval=1,
        )
        db.add(rem)
        db.flush()
        rem_id = rem.id

    with db_session() as db:
        triggered = process_due_reminders(db)
        assert triggered == 1
        # Running again immediately must not duplicate notification
        triggered_again = process_due_reminders(db)
        assert triggered_again == 0

        updated = db.get(Reminder, rem_id)
        assert updated.next_trigger_at > utcnow()
        assert db.query(NotificationHistory).filter(NotificationHistory.reminder_id == rem_id).count() == 1


def test_attachment_upload_and_download(isolated_app):
    app, _, _ = isolated_app
    client = app.test_client()

    data = {
        "file": (io.BytesIO(b"important offline document"), "report.txt"),
        "description": "Test file",
    }
    res = client.post("/attachments/upload", data=data, content_type="multipart/form-data", follow_redirects=True)
    assert res.status_code == 200

    with db_session() as db:
        att = db.query(Attachment).first()
        assert att is not None
        att_id = att.id

    dl = client.get(f"/attachments/{att_id}/download")
    assert dl.status_code == 200
    assert b"important offline document" in dl.data


def test_backup_creation_verification_and_restore(isolated_app):
    _, cfg, tmp_path = isolated_app

    with db_session() as db:
        db.add(Note(title="Before Backup", content="Safe content"))

    with db_session() as db:
        rec = create_backup(
            session=db,
            db_path=cfg.DB_FILE_PATH,
            backups_dir=cfg.BACKUPS_DIR,
            storage_dirs=[cfg.ATTACHMENTS_DIR, cfg.VOICE_NOTES_DIR, cfg.IMAGES_DIR],
        )
        archive_path = Path(rec.file_path)

    assert verify_backup_archive(archive_path)

    # Mutate DB after backup
    with db_session() as db:
        db.add(Note(title="After Backup", content="Should be reverted"))

    # Restore from backup
    reset_engine()
    restore_backup_archive(
        archive_path=archive_path,
        db_path=cfg.DB_FILE_PATH,
        storage_root=tmp_path / "storage",
        backups_dir=cfg.BACKUPS_DIR,
    )

    app_restored = create_app(cfg, start_jobs=False)
    with app_restored.test_client():
        with db_session() as db:
            titles = {n.title for n in db.query(Note).all()}
            assert "Before Backup" in titles
            assert "After Backup" not in titles
