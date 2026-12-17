"""Transaction-safe SQLite backup, verification, restore, and export service."""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.orm import Session

from database.models import BackupRecord, Note, Task
from services.productivity_service import log_activity

logger = logging.getLogger(__name__)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def create_backup(
    session: Session,
    db_path: Path,
    backups_dir: Path,
    storage_dirs: list[Path] | None = None,
    backup_type: str = "manual",
    retention_count: int = 14,
) -> BackupRecord:
    """Create a verified zip backup containing a consistent SQLite snapshot and storage files."""
    backups_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    archive_name = f"productivity_backup_{stamp}.zip"
    archive_path = backups_dir / archive_name

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_db = Path(tmpdir) / "productivity.db"
        src_conn = sqlite3.connect(str(db_path))
        dst_conn = sqlite3.connect(str(tmp_db))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()

        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(tmp_db, arcname="instance/productivity.db")
            for sdir in storage_dirs or []:
                if sdir.exists():
                    for file_path in sdir.rglob("*"):
                        if file_path.is_file():
                            rel = Path("storage") / sdir.name / file_path.relative_to(sdir)
                            zf.write(file_path, arcname=rel.as_posix())

    verified = verify_backup_archive(archive_path)
    checksum = _sha256_file(archive_path)
    size_bytes = archive_path.stat().st_size

    record = BackupRecord(
        filename=archive_name,
        file_path=str(archive_path),
        size_bytes=size_bytes,
        checksum_sha256=checksum,
        backup_type=backup_type,
        verified=verified,
    )
    session.add(record)
    log_activity(
        session,
        action="created",
        entity_type="backup",
        summary=f"Created {backup_type} backup ({archive_name})",
    )

    _enforce_retention(session, backups_dir, retention_count)
    return record


def verify_backup_archive(archive_path: Path) -> bool:
    """Verify zip archive integrity and presence of SQLite database."""
    if not archive_path.exists():
        return False
    try:
        with zipfile.ZipFile(archive_path, "r") as zf:
            bad_file = zf.testzip()
            if bad_file is not None:
                logger.error("Corrupt file in backup archive %s: %s", archive_path, bad_file)
                return False
            if "instance/productivity.db" not in zf.namelist():
                logger.error("Backup archive %s missing database file.", archive_path)
                return False
        return True
    except Exception as exc:
        logger.error("Backup verification failed for %s: %s", archive_path, exc)
        return False


def _enforce_retention(session: Session, backups_dir: Path, retention_count: int) -> None:
    """Keep at least the newest `retention_count` valid backups."""
    if retention_count < 1:
        return
    records = (
        session.query(BackupRecord)
        .filter(BackupRecord.verified.is_(True))
        .order_by(BackupRecord.created_at.desc())
        .all()
    )
    if len(records) <= retention_count:
        return
    for old in records[retention_count:]:
        try:
            p = Path(old.file_path)
            if p.exists():
                p.unlink()
            session.delete(old)
        except Exception as exc:
            logger.warning("Failed to prune old backup %s: %s", old.filename, exc)


def restore_backup_archive(
    archive_path: Path,
    db_path: Path,
    storage_root: Path,
    backups_dir: Path,
) -> None:
    """Restore SQLite DB and storage files from a verified backup archive."""
    if not verify_backup_archive(archive_path):
        raise ValueError("Backup archive failed integrity verification.")

    # Safety snapshot before restoring
    if db_path.exists():
        backups_dir.mkdir(parents=True, exist_ok=True)
        safety_path = backups_dir / f"pre_restore_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}.db"
        src = sqlite3.connect(str(db_path))
        dst = sqlite3.connect(str(safety_path))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        with zipfile.ZipFile(archive_path, "r") as zf:
            zf.extractall(tmp)

        extracted_db = tmp / "instance" / "productivity.db"
        if not extracted_db.exists():
            raise ValueError("Extracted backup does not contain productivity.db")

        # Validate SQLite header/integrity
        check_conn = sqlite3.connect(str(extracted_db))
        try:
            integrity = check_conn.execute("PRAGMA integrity_check;").fetchone()
            if not integrity or integrity[0] != "ok":
                raise ValueError("Extracted SQLite database failed integrity_check.")
        finally:
            check_conn.close()

        db_path.parent.mkdir(parents=True, exist_ok=True)
        # Remove stale WAL/SHM files before replacing DB
        for suffix in ("-wal", "-shm"):
            sidecar = Path(str(db_path) + suffix)
            if sidecar.exists():
                sidecar.unlink()
        shutil.copy2(extracted_db, db_path)

        extracted_storage = tmp / "storage"
        if extracted_storage.exists():
            for sub in extracted_storage.iterdir():
                if sub.is_dir():
                    dest_sub = storage_root / sub.name
                    dest_sub.mkdir(parents=True, exist_ok=True)
                    for item in sub.rglob("*"):
                        if item.is_file():
                            rel = item.relative_to(sub)
                            target = dest_sub / rel
                            target.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(item, target)


def export_workspace_json(session: Session, exports_dir: Path) -> Path:
    """Export notes and tasks to a portable JSON file."""
    exports_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    out_path = exports_dir / f"workspace_export_{stamp}.json"

    notes = session.query(Note).order_by(Note.updated_at.desc()).all()
    tasks = session.query(Task).order_by(Task.created_at.desc()).all()

    payload = {
        "exported_at_utc": datetime.now(timezone.utc).isoformat(),
        "notes": [
            {
                "id": n.id,
                "title": n.title,
                "content": n.content,
                "note_type": n.note_type,
                "tags": [t.name for t in n.tags],
                "created_at": n.created_at.isoformat(),
                "updated_at": n.updated_at.isoformat(),
            }
            for n in notes
        ],
        "tasks": [
            {
                "id": t.id,
                "title": t.title,
                "description": t.description,
                "status": t.status,
                "priority": t.priority,
                "due_date": t.due_date.isoformat() if t.due_date else None,
                "progress": t.progress,
                "created_at": t.created_at.isoformat(),
            }
            for t in tasks
        ],
    }
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return out_path
