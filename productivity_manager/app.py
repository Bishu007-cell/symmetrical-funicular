"""Main entry point for the Personal Productivity, Notes, Task & Reminder Management System."""

from __future__ import annotations

import logging
import os
import signal
import sys
import threading
import webbrowser
from pathlib import Path

from flask import Flask, redirect, request, send_from_directory, session as flask_session, url_for

from config import Config
from database.database import SessionLocal, db_session, init_db, utcnow
from database.models import NotificationHistory, Setting, TaskTimeLog, User
from modules import get_csrf_token, validate_csrf
from modules.analytics.routes import analytics_bp
from modules.attachments.routes import attachments_bp
from modules.calendar.routes import calendar_bp
from modules.contacts.routes import contacts_bp
from modules.dashboard.routes import dashboard_bp
from modules.goals.routes import goals_bp
from modules.journal.routes import journal_bp
from modules.meetings.routes import meetings_bp
from modules.notes.routes import notes_bp
from modules.projects.routes import projects_bp
from modules.reminders.routes import reminders_bp
from modules.search.routes import search_bp
from modules.settings.routes import settings_bp
from modules.tasks.routes import tasks_bp
from services.productivity_service import format_local_dt, get_setting
from services.scheduler_service import shutdown_scheduler, start_scheduler
from services.state_service import load_recovery_state


def _configure_logging(logs_dir: Path) -> None:
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_file = logs_dir / "app.log"
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.FileHandler(log_file, encoding="utf-8"),
            logging.StreamHandler(sys.stdout),
        ],
    )


def create_app(config_object: type[Config] = Config, start_jobs: bool = True) -> Flask:
    """Create and configure the Flask application."""
    app = Flask(__name__)
    app.config.from_object(config_object)

    # Ensure storage directories exist
    for key in (
        "ATTACHMENTS_DIR",
        "VOICE_NOTES_DIR",
        "IMAGES_DIR",
        "EXPORTS_DIR",
        "BACKUPS_DIR",
        "LOGS_DIR",
    ):
        Path(app.config[key]).mkdir(parents=True, exist_ok=True)

    _configure_logging(Path(app.config["LOGS_DIR"]))
    logger = logging.getLogger(__name__)

    # 1. Connect to SQLite, verify schema, apply safe migrations
    init_db(
        app.config["SQLALCHEMY_DATABASE_URI"],
        backup_dir=Path(app.config["BACKUPS_DIR"]),
    )

    # 2. Recover previous state & ensure default workspace
    with db_session() as db:
        load_recovery_state(db)

    # 3. Start single controlled background scheduler
    if start_jobs and not app.config.get("TESTING"):
        if not app.debug or os.environ.get("WERKZEUG_RUN_MAIN") == "true":
            start_scheduler(
                check_interval_seconds=app.config["REMINDER_CHECK_INTERVAL_SECONDS"],
                db_path=Path(app.config["DB_FILE_PATH"]),
                backups_dir=Path(app.config["BACKUPS_DIR"]),
                storage_dirs=[
                    Path(app.config["ATTACHMENTS_DIR"]),
                    Path(app.config["VOICE_NOTES_DIR"]),
                    Path(app.config["IMAGES_DIR"]),
                ],
            )

    # 4. Register blueprints
    @app.route("/sw.js")
    def service_worker():
        return send_from_directory(
            Path(app.static_folder), "sw.js", mimetype="application/javascript"
        )

    for bp in (
        dashboard_bp,
        notes_bp,
        tasks_bp,
        projects_bp,
        reminders_bp,
        calendar_bp,
        journal_bp,
        meetings_bp,
        goals_bp,
        contacts_bp,
        attachments_bp,
        search_bp,
        analytics_bp,
        settings_bp,
    ):
        app.register_blueprint(bp)

    # 5. Request hooks: CSRF, PIN lock, route state persistence
    @app.before_request
    def _before_request():
        if request.endpoint == "static":
            return None
        validate_csrf()

        # Optional PIN lock check
        if request.endpoint not in ("dashboard.lock_screen", "static"):
            with db_session() as db:
                user = db.query(User).first()
                if user and user.lock_enabled and user.pin_hash and not flask_session.get("unlocked"):
                    return redirect(url_for("dashboard.lock_screen"))

        # Track last visited GET page for automatic state continuation
        if (
            request.method == "GET"
            and request.path not in ("/", "/lock", "/favicon.ico", "/sw.js")
            and not request.path.startswith("/.well-known/")
            and not request.path.startswith("/reminders/api/")
            and not request.path.startswith("/static/")
            and request.headers.get("X-Requested-With") != "XMLHttpRequest"
        ):
            with db_session() as db:
                user = db.query(User).first()
                if user:
                    user.last_active_route = request.full_path.rstrip("?")
                    user.last_active_at = utcnow()
        return None

    @app.teardown_appcontext
    def _remove_session(_exception=None):
        if SessionLocal is not None:
            SessionLocal.remove()

    @app.context_processor
    def _inject_globals():
        with db_session() as db:
            settings_map = {s.key: s.value for s in db.query(Setting).all()}
            unread_count = (
                db.query(NotificationHistory)
                .filter(NotificationHistory.is_read.is_(False))
                .count()
            )
            active_timer = (
                db.query(TaskTimeLog)
                .filter(TaskTimeLog.is_running.is_(True))
                .first()
            )
            user = db.query(User).first()

        tz_name = settings_map.get("timezone", "UTC")
        dt_fmt = f"{settings_map.get('date_format', '%Y-%m-%d')} {settings_map.get('time_format', '%H:%M')}"

        def format_dt(dt):
            return format_local_dt(dt, tz_name=tz_name, fmt=dt_fmt)

        return {
            "app_name": settings_map.get("app_name", app.config["APP_NAME"]),
            "current_theme": settings_map.get("theme", "light"),
            "notifications_enabled": settings_map.get("notifications_enabled", "true") == "true",
            "notification_sound": settings_map.get("notification_sound", "true") == "true",
            "csrf_token": get_csrf_token,
            "unread_notifications_count": unread_count,
            "global_active_timer": active_timer,
            "current_user": user,
            "now_utc": utcnow(),
            "format_dt": format_dt,
        }

    logger.info("Application initialized successfully.")
    return app


def _open_browser_later(url: str) -> None:
    threading.Timer(1.2, lambda: webbrowser.open(url)).start()


def main() -> None:
    app = create_app(Config, start_jobs=True)
    host = app.config["HOST"]
    port = app.config["PORT"]
    url = f"http://{host}:{port}"

    def _handle_sig(_signum, _frame):
        shutdown_scheduler()
        sys.exit(0)

    signal.signal(signal.SIGINT, _handle_sig)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_sig)

    if os.environ.get("PRODUCTIVITY_NO_BROWSER") != "1":
        _open_browser_later(url)

    app.run(host=host, port=port, debug=app.config["DEBUG"], use_reloader=False)


if __name__ == "__main__":
    main()
