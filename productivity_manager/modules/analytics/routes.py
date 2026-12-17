"""Productivity Analytics and Reporting routes."""

from __future__ import annotations

from sqlalchemy import func
from flask import Blueprint, render_template

from database.database import db_session, utcnow
from database.models import Note, Project, Task, TaskTimeLog
from services.productivity_service import (
    compute_daily_productivity_score,
    get_weekly_progress_series,
)

analytics_bp = Blueprint("analytics", __name__, url_prefix="/analytics")


@analytics_bp.route("/")
def analytics_view():
    with db_session() as db:
        today = utcnow().date()
        score = compute_daily_productivity_score(db, today)
        weekly = get_weekly_progress_series(db)

        status_rows = (
            db.query(Task.status, func.count(Task.id))
            .group_by(Task.status)
            .all()
        )
        status_labels = [r[0] for r in status_rows]
        status_counts = [int(r[1]) for r in status_rows]

        priority_rows = (
            db.query(Task.priority, func.count(Task.id))
            .group_by(Task.priority)
            .all()
        )
        priority_labels = [r[0] for r in priority_rows]
        priority_counts = [int(r[1]) for r in priority_rows]

        # Time spent per project
        projects = db.query(Project).order_by(Project.name.asc()).all()
        project_time_labels = []
        project_time_minutes = []
        for p in projects:
            sec = (
                db.query(func.coalesce(func.sum(TaskTimeLog.accumulated_seconds), 0))
                .filter(TaskTimeLog.project_id == p.id)
                .scalar()
                or 0
            )
            if sec > 0 or p.status == "Active":
                project_time_labels.append(p.name)
                project_time_minutes.append(int(round(sec / 60)))

        total_notes = db.query(func.count(Note.id)).filter(Note.is_trashed.is_(False)).scalar() or 0
        total_tasks = db.query(func.count(Task.id)).scalar() or 0
        completed_tasks = db.query(func.count(Task.id)).filter(Task.status == "Completed").scalar() or 0
        total_focus_seconds = db.query(func.coalesce(func.sum(TaskTimeLog.accumulated_seconds), 0)).scalar() or 0

        return render_template(
            "analytics/index.html",
            score=score,
            weekly=weekly,
            status_labels=status_labels,
            status_counts=status_counts,
            priority_labels=priority_labels,
            priority_counts=priority_counts,
            project_time_labels=project_time_labels,
            project_time_minutes=project_time_minutes,
            total_notes=total_notes,
            total_tasks=total_tasks,
            completed_tasks=completed_tasks,
            total_focus_hours=round(total_focus_seconds / 3600.0, 1),
        )
