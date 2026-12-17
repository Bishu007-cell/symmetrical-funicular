"""Application Settings, Backup & Restore, Export, and Security PIN routes."""

from __future__ import annotations

from pathlib import Path
from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)
from werkzeug.security import generate_password_hash

from database.database import db_session, reset_engine, init_db
from database.models import BackupRecord, Setting, User
from services.backup_service import (
    create_backup,
    export_workspace_json,
    restore_backup_archive,
    verify_backup_archive,
)
from services.productivity_service import get_setting, log_activity, set_setting

settings_bp = Blueprint("settings", __name__, url_prefix="/settings")


@settings_bp.route("/", methods=["GET", "POST"])
def settings_view():
    with db_session() as db:
        user = db.query(User).first()
        if request.method == "POST":
            if user:
                user.display_name = (request.form.get("display_name") or "").strip() or user.display_name
                user.email = (request.form.get("email") or "").strip() or None

            for key, cat in [
                ("app_name", "general"),
                ("theme", "appearance"),
                ("default_dashboard", "general"),
                ("timezone", "localization"),
                ("date_format", "localization"),
                ("time_format", "localization"),
                ("default_reminder_minutes", "notifications"),
                ("backup_frequency", "backup"),
                ("backup_retention", "backup"),
            ]:
                if key in request.form:
                    set_setting(db, key, request.form.get(key, "").strip(), cat)

            for bool_key, cat in [
                ("notifications_enabled", "notifications"),
                ("notification_sound", "notifications"),
                ("voice_auto_transcribe", "voice"),
            ]:
                set_setting(db, bool_key, "true" if request.form.get(bool_key) == "1" else "false", cat)

            log_activity(db, "updated", "settings", "Updated application preferences")
            flash("Settings saved.", "success")
            return redirect(url_for("settings.settings_view"))

        all_settings = {s.key: s.value for s in db.query(Setting).all()}
        backups = db.query(BackupRecord).order_by(BackupRecord.created_at.desc()).all()
        db_path = Path(current_app.config["DB_FILE_PATH"])
        db_size_kb = round(db_path.stat().st_size / 1024.0, 2) if db_path.exists() else 0.0

        return render_template(
            "settings/index.html",
            user=user,
            s=all_settings,
            backups=backups,
            db_path=str(db_path),
            db_size_kb=db_size_kb,
            backups_dir=str(current_app.config["BACKUPS_DIR"]),
        )


@settings_bp.route("/pin", methods=["POST"])
def update_pin():
    action = request.form.get("action", "set")
    pin = (request.form.get("pin") or "").strip()

    with db_session() as db:
        user = db.query(User).first()
        if user:
            if action == "disable":
                user.lock_enabled = False
                user.pin_hash = None
                flash("Application PIN lock disabled.", "info")
            elif len(pin) >= 4:
                user.pin_hash = generate_password_hash(pin)
                user.lock_enabled = True
                flash("Application PIN lock enabled.", "success")
            else:
                flash("PIN must be at least 4 characters.", "danger")
    return redirect(url_for("settings.settings_view"))


@settings_bp.route("/backup/create", methods=["POST"])
def manual_backup():
    with db_session() as db:
        retention = int(get_setting(db, "backup_retention", "14") or 14)
        rec = create_backup(
            session=db,
            db_path=Path(current_app.config["DB_FILE_PATH"]),
            backups_dir=Path(current_app.config["BACKUPS_DIR"]),
            storage_dirs=[
                Path(current_app.config["ATTACHMENTS_DIR"]),
                Path(current_app.config["VOICE_NOTES_DIR"]),
                Path(current_app.config["IMAGES_DIR"]),
            ],
            backup_type="manual",
            retention_count=retention,
        )
        filename = rec.filename
        verified = rec.verified
    flash(f"Backup created: {filename} (verified={verified})", "success")
    return redirect(url_for("settings.settings_view"))


@settings_bp.route("/backup/<int:backup_id>/download")
def download_backup(backup_id: int):
    with db_session() as db:
        rec = db.get(BackupRecord, backup_id)
        if not rec or not Path(rec.file_path).exists():
            flash("Backup file not found.", "warning")
            return redirect(url_for("settings.settings_view"))
        return send_file(rec.file_path, as_attachment=True, download_name=rec.filename)


@settings_bp.route("/backup/<int:backup_id>/restore", methods=["POST"])
def restore_backup(backup_id: int):
    with db_session() as db:
        rec = db.get(BackupRecord, backup_id)
        if not rec:
            flash("Backup record not found.", "danger")
            return redirect(url_for("settings.settings_view"))
        archive_path = Path(rec.file_path)

    if not verify_backup_archive(archive_path):
        flash("Backup archive failed integrity verification.", "danger")
        return redirect(url_for("settings.settings_view"))

    db_path = Path(current_app.config["DB_FILE_PATH"])
    backups_dir = Path(current_app.config["BACKUPS_DIR"])
    storage_root = db_path.parent.parent / "storage"

    # Dispose SQLAlchemy engine before replacing SQLite file, then re-init
    reset_engine()
    restore_backup_archive(archive_path, db_path, storage_root, backups_dir)
    init_db(current_app.config["SQLALCHEMY_DATABASE_URI"], backup_dir=backups_dir)

    flash("Database and storage restored from backup.", "success")
    return redirect(url_for("settings.settings_view"))


@settings_bp.route("/export/json")
def export_json():
    with db_session() as db:
        out_path = export_workspace_json(db, Path(current_app.config["EXPORTS_DIR"]))
    return send_file(out_path, as_attachment=True, download_name=out_path.name)
