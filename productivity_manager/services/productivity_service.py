"""Productivity metrics, activity logging, project progress, and timezone helpers."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func
from sqlalchemy.orm import Session

from database.database import utcnow
from database.models import (
    ActivityLog,
    HabitLog,
    Project,
    Setting,
    Task,
    TaskTimeLog,
)

logger = logging.getLogger(__name__)


def log_activity(
    session: Session,
    action: str,
    entity_type: str,
    summary: str,
    entity_id: int | None = None,
    details: str | None = None,
) -> ActivityLog:
    """Record a chronological activity entry in SQLite."""
    entry = ActivityLog(
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        summary=summary[:255],
        details=details,
    )
    session.add(entry)
    return entry


def recalculate_project_progress(session: Session, project_id: int | None) -> None:
    """Recompute real project progress from its tasks and milestones."""
    if not project_id:
        return
    project = session.get(Project, project_id)
    if not project:
        return

    tasks = session.query(Task).filter(Task.project_id == project_id, Task.status != "Cancelled").all()
    milestones = project.milestones

    total_items = len(tasks) + len(milestones)
    if total_items == 0:
        project.progress = 0
        return

    completed_weight = 0.0
    for t in tasks:
        if t.status == "Completed":
            completed_weight += 1.0
        else:
            completed_weight += max(0, min(100, t.progress)) / 100.0

    for m in milestones:
        if m.is_completed:
            completed_weight += 1.0

    project.progress = int(round((completed_weight / total_items) * 100))


def get_setting(session: Session, key: str, default: str = "") -> str:
    """Fetch a setting value by key."""
    row = session.query(Setting).filter(Setting.key == key).first()
    return row.value if row and row.value is not None else default


def set_setting(session: Session, key: str, value: str, category: str = "general") -> Setting:
    """Create or update a persistent setting."""
    row = session.query(Setting).filter(Setting.key == key).first()
    if row is None:
        row = Setting(key=key, value=value, category=category)
        session.add(row)
    else:
        row.value = value
        row.category = category
    return row


def format_local_dt(dt: datetime | None, tz_name: str = "UTC", fmt: str = "%Y-%m-%d %H:%M") -> str:
    """Convert a naive UTC datetime to the user's configured timezone string."""
    if dt is None:
        return ""
    aware_utc = dt.replace(tzinfo=timezone.utc)
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = timezone.utc
    return aware_utc.astimezone(tz).strftime(fmt)


def compute_daily_productivity_score(session: Session, target_date: date | None = None) -> int:
    """Calculate a real 0-100 productivity score from tasks, habits, and focus time."""
    today = target_date or utcnow().date()
    start_dt = datetime.combine(today, datetime.min.time())
    end_dt = datetime.combine(today, datetime.max.time())

    completed_today = (
        session.query(func.count(Task.id))
        .filter(Task.status == "Completed", Task.completed_at >= start_dt, Task.completed_at <= end_dt)
        .scalar()
        or 0
    )
    due_today = (
        session.query(func.count(Task.id))
        .filter(Task.due_date == today, Task.status != "Cancelled")
        .scalar()
        or 0
    )
    habit_done_today = (
        session.query(func.count(HabitLog.id))
        .filter(HabitLog.log_date == today, HabitLog.completed.is_(True))
        .scalar()
        or 0
    )
    focus_seconds = (
        session.query(func.coalesce(func.sum(TaskTimeLog.accumulated_seconds), 0))
        .filter(TaskTimeLog.started_at >= start_dt, TaskTimeLog.started_at <= end_dt)
        .scalar()
        or 0
    )

    if completed_today == 0 and habit_done_today == 0 and focus_seconds == 0:
        return 0

    task_score = min(50, completed_today * 12)
    if due_today > 0:
        task_score = min(50, int((completed_today / max(due_today, 1)) * 50))
    habit_score = min(25, habit_done_today * 10)
    focus_score = min(25, int((focus_seconds / 3600.0) * 10))
    return min(100, task_score + habit_score + focus_score)


def get_weekly_progress_series(session: Session) -> dict:
    """Return 7-day completed tasks and focus minutes for Chart.js."""
    today = utcnow().date()
    labels: list[str] = []
    tasks_completed: list[int] = []
    focus_minutes: list[int] = []

    for offset in range(6, -1, -1):
        day = today - timedelta(days=offset)
        start_dt = datetime.combine(day, datetime.min.time())
        end_dt = datetime.combine(day, datetime.max.time())

        c_count = (
            session.query(func.count(Task.id))
            .filter(Task.status == "Completed", Task.completed_at >= start_dt, Task.completed_at <= end_dt)
            .scalar()
            or 0
        )
        sec_sum = (
            session.query(func.coalesce(func.sum(TaskTimeLog.accumulated_seconds), 0))
            .filter(TaskTimeLog.started_at >= start_dt, TaskTimeLog.started_at <= end_dt)
            .scalar()
            or 0
        )
        labels.append(day.strftime("%a %d"))
        tasks_completed.append(int(c_count))
        focus_minutes.append(int(round(sec_sum / 60)))

    return {
        "labels": labels,
        "tasks_completed": tasks_completed,
        "focus_minutes": focus_minutes,
    }
