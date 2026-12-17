"""Automatic startup state recovery and continuation service."""

from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy.orm import Session

from database.database import utcnow
from database.models import (
    ActivityLog,
    Note,
    NoteFolder,
    Project,
    Reminder,
    Task,
    User,
)
from services.productivity_service import get_setting, set_setting

logger = logging.getLogger(__name__)

DEFAULT_SETTINGS = {
    "app_name": ("NexusFlow Productivity", "general"),
    "theme": ("light", "appearance"),
    "default_dashboard": ("/dashboard", "general"),
    "timezone": ("UTC", "localization"),
    "date_format": ("%Y-%m-%d", "localization"),
    "time_format": ("%H:%M", "localization"),
    "notifications_enabled": ("true", "notifications"),
    "notification_sound": ("true", "notifications"),
    "default_reminder_minutes": ("15", "notifications"),
    "backup_frequency": ("daily", "backup"),
    "backup_retention": ("14", "backup"),
    "voice_auto_transcribe": ("false", "voice"),
}


def ensure_initial_workspace(session: Session) -> User:
    """Ensure the primary local user, default settings, and default note folder exist without overwriting data."""
    user = session.query(User).first()
    if user is None:
        user = User(
            username="owner",
            display_name="Personal Workspace",
            last_active_route="/dashboard",
            last_active_at=utcnow(),
        )
        session.add(user)
        session.flush()

    for key, (val, cat) in DEFAULT_SETTINGS.items():
        if get_setting(session, key, None) is None:
            set_setting(session, key, val, cat)

    if session.query(NoteFolder).count() == 0:
        for name, icon, color in [
            ("Inbox", "bi-inbox", "#6366f1"),
            ("Work & Projects", "bi-briefcase", "#0ea5e9"),
            ("Ideas & Research", "bi-lightbulb", "#f59e0b"),
            ("Personal", "bi-person", "#10b981"),
        ]:
            session.add(NoteFolder(name=name, icon=icon, color=color))

    return user


def load_recovery_state(session: Session) -> dict:
    """Retrieve incomplete tasks, overdue tasks, active projects, pending reminders, and recent notes."""
    today = utcnow().date()
    upcoming_cutoff = utcnow() + timedelta(days=3)

    incomplete_tasks = (
        session.query(Task)
        .filter(Task.status.notin_(["Completed", "Cancelled"]))
        .order_by(Task.due_date.asc().nullslast(), Task.created_at.desc())
        .all()
    )
    overdue_tasks = [t for t in incomplete_tasks if t.due_date and t.due_date < today]
    today_tasks = [t for t in incomplete_tasks if t.due_date == today or t.is_my_day]

    active_projects = (
        session.query(Project)
        .filter(Project.status.in_(["Planning", "Active", "On Hold"]))
        .order_by(Project.deadline.asc().nullslast())
        .all()
    )

    pending_reminders = (
        session.query(Reminder)
        .filter(
            Reminder.is_active.is_(True),
            Reminder.is_completed.is_(False),
            Reminder.is_dismissed.is_(False),
            Reminder.next_trigger_at <= upcoming_cutoff,
        )
        .order_by(Reminder.next_trigger_at.asc())
        .all()
    )

    recent_notes = (
        session.query(Note)
        .filter(Note.is_trashed.is_(False), Note.is_archived.is_(False))
        .order_by(Note.updated_at.desc())
        .limit(8)
        .all()
    )

    recent_activities = (
        session.query(ActivityLog)
        .order_by(ActivityLog.created_at.desc())
        .limit(12)
        .all()
    )

    user = ensure_initial_workspace(session)
    preferred_view = user.last_active_route or get_setting(session, "default_dashboard", "/dashboard")

    state = {
        "user": user,
        "preferred_view": preferred_view,
        "incomplete_tasks_count": len(incomplete_tasks),
        "overdue_tasks_count": len(overdue_tasks),
        "today_tasks_count": len(today_tasks),
        "active_projects_count": len(active_projects),
        "pending_reminders_count": len(pending_reminders),
        "recent_notes_count": len(recent_notes),
        "recent_activities": recent_activities,
    }
    logger.info(
        "State recovered: %d incomplete tasks (%d overdue), %d active projects, %d pending reminders.",
        state["incomplete_tasks_count"],
        state["overdue_tasks_count"],
        state["active_projects_count"],
        state["pending_reminders_count"],
    )
    return state
