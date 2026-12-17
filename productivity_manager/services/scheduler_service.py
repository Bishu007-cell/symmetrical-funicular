"""Single controlled APScheduler service for persistent reminders and backups."""

from __future__ import annotations

import atexit
import logging
from datetime import datetime, timedelta
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler
from dateutil.relativedelta import relativedelta
from sqlalchemy.orm import Session

from database.database import db_session, utcnow
from database.models import Reminder
from services.notification_service import create_notification
from services.productivity_service import get_setting, log_activity

logger = logging.getLogger(__name__)

_scheduler: BackgroundScheduler | None = None


def compute_next_trigger(
    current_trigger: datetime, recurrence: str, interval: int = 1
) -> datetime | None:
    """Compute the next UTC trigger datetime for a recurring reminder."""
    step = max(1, interval or 1)
    if recurrence == "daily":
        return current_trigger + timedelta(days=step)
    if recurrence == "weekly":
        return current_trigger + timedelta(weeks=step)
    if recurrence == "monthly":
        return current_trigger + relativedelta(months=step)
    if recurrence == "yearly":
        return current_trigger + relativedelta(years=step)
    if recurrence == "custom":
        return current_trigger + timedelta(days=step)
    return None


def process_due_reminders(session: Session, now: datetime | None = None) -> int:
    """Check SQLite for due reminders, emit deduplicated notifications, and advance recurrences."""
    current = now or utcnow()
    due_reminders = (
        session.query(Reminder)
        .filter(
            Reminder.is_active.is_(True),
            Reminder.is_completed.is_(False),
            Reminder.is_dismissed.is_(False),
            Reminder.next_trigger_at <= current,
        )
        .all()
    )

    triggered_count = 0
    for rem in due_reminders:
        if rem.snoozed_until and rem.snoozed_until > current:
            continue

        # Unique key per reminder + trigger timestamp prevents duplicate notifications across restarts
        trigger_stamp = rem.next_trigger_at.strftime("%Y%m%d%H%M%S")
        dedup_key = f"rem:{rem.id}:{trigger_stamp}"

        level = "danger" if rem.priority == "Critical" else (
            "warning" if rem.priority == "High" else "info"
        )
        created = create_notification(
            session,
            title=f"Reminder: {rem.title}",
            message=rem.description or f"Scheduled for {rem.next_trigger_at.strftime('%Y-%m-%d %H:%M UTC')}",
            level=level,
            reminder_id=rem.id,
            triggered_key=dedup_key,
        )
        if created:
            triggered_count += 1
            log_activity(
                session,
                action="triggered",
                entity_type="reminder",
                entity_id=rem.id,
                summary=f"Reminder triggered: {rem.title}",
            )

        rem.last_triggered_at = current
        rem.snoozed_until = None

        if rem.recurrence and rem.recurrence != "none":
            nxt = compute_next_trigger(rem.next_trigger_at, rem.recurrence, rem.recurrence_interval)
            while nxt and nxt <= current:
                nxt = compute_next_trigger(nxt, rem.recurrence, rem.recurrence_interval)
            if nxt:
                rem.next_trigger_at = nxt
                rem.remind_date = nxt.date()
                rem.remind_time = nxt.time().replace(microsecond=0)
        else:
            # One-time reminder stays active in overdue/pending panel until dismissed or completed,
            # but won't re-notify because triggered_key already exists.
            pass

    return triggered_count


def _reminder_job() -> None:
    """Background job executed periodically by APScheduler."""
    try:
        with db_session() as session:
            count = process_due_reminders(session)
            if count:
                logger.info("Processed %d due reminder(s).", count)
    except Exception as exc:
        logger.exception("Error in reminder background job: %s", exc)


def _daily_backup_job(db_path: Path, backups_dir: Path, storage_dirs: list[Path]) -> None:
    """Automatic daily backup job."""
    try:
        from services.backup_service import create_backup

        with db_session() as session:
            freq = get_setting(session, "backup_frequency", "daily")
            if freq == "off":
                return
            retention = int(get_setting(session, "backup_retention", "14") or 14)
            create_backup(
                session=session,
                db_path=db_path,
                backups_dir=backups_dir,
                storage_dirs=storage_dirs,
                backup_type="automatic",
                retention_count=retention,
            )
    except Exception as exc:
        logger.exception("Automatic backup job failed: %s", exc)


def start_scheduler(
    check_interval_seconds: int = 15,
    db_path: Path | None = None,
    backups_dir: Path | None = None,
    storage_dirs: list[Path] | None = None,
) -> BackgroundScheduler:
    """Start the single controlled BackgroundScheduler and reload pending reminders."""
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        return _scheduler

    # Process any reminders that became due while the app was closed
    with db_session() as session:
        missed = process_due_reminders(session)
        if missed:
            logger.info("Recovered and triggered %d pending reminder(s) on startup.", missed)

    _scheduler = BackgroundScheduler(
        daemon=True,
        job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 60},
    )
    _scheduler.add_job(
        _reminder_job,
        trigger="interval",
        seconds=max(5, check_interval_seconds),
        id="reminder_poller",
        replace_existing=True,
    )

    if db_path and backups_dir:
        _scheduler.add_job(
            _daily_backup_job,
            trigger="interval",
            hours=24,
            id="daily_backup",
            replace_existing=True,
            kwargs={
                "db_path": db_path,
                "backups_dir": backups_dir,
                "storage_dirs": storage_dirs or [],
            },
        )

    _scheduler.start()
    atexit.register(shutdown_scheduler)
    logger.info("Background scheduler started (interval=%ss).", check_interval_seconds)
    return _scheduler


def shutdown_scheduler() -> None:
    """Gracefully stop the background scheduler."""
    global _scheduler
    if _scheduler is not None:
        try:
            if _scheduler.running:
                _scheduler.shutdown(wait=False)
                logger.info("Background scheduler shut down cleanly.")
        except Exception as exc:
            logger.warning("Scheduler shutdown warning: %s", exc)
        finally:
            _scheduler = None
