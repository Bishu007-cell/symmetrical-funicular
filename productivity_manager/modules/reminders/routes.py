"""Reminders and In-App Notification routes."""

from __future__ import annotations

from datetime import datetime, timedelta
from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for

from database.database import db_session, utcnow
from database.models import NotificationHistory, Project, Reminder, Task
from modules import parse_date, parse_int, parse_time
from services.notification_service import (
    get_unread_notifications,
    mark_all_notifications_read,
    mark_notification_read,
)
from services.productivity_service import log_activity

reminders_bp = Blueprint("reminders", __name__, url_prefix="/reminders")

RECURRENCES = [
    ("none", "One-time"),
    ("daily", "Daily"),
    ("weekly", "Weekly"),
    ("monthly", "Monthly"),
    ("yearly", "Yearly"),
    ("custom", "Custom (Every N Days)"),
]

REMINDER_TYPES = [
    ("personal", "Personal"),
    ("task_deadline", "Task Deadline"),
    ("project_deadline", "Project Deadline"),
    ("meeting", "Meeting"),
]


@reminders_bp.route("/")
def list_reminders():
    filter_mode = request.args.get("view", "pending")
    now = utcnow()
    with db_session() as db:
        q = db.query(Reminder)
        if filter_mode == "completed":
            q = q.filter(Reminder.is_completed.is_(True))
        elif filter_mode == "overdue":
            q = q.filter(
                Reminder.is_active.is_(True),
                Reminder.is_completed.is_(False),
                Reminder.is_dismissed.is_(False),
                Reminder.next_trigger_at <= now,
            )
        else:
            q = q.filter(
                Reminder.is_active.is_(True),
                Reminder.is_completed.is_(False),
                Reminder.is_dismissed.is_(False),
            )

        reminders = q.order_by(Reminder.next_trigger_at.asc()).all()
        tasks = db.query(Task).filter(Task.status != "Completed").order_by(Task.title.asc()).all()
        projects = db.query(Project).order_by(Project.name.asc()).all()
        return render_template(
            "reminders/index.html",
            reminders=reminders,
            tasks=tasks,
            projects=projects,
            recurrences=RECURRENCES,
            reminder_types=REMINDER_TYPES,
            filter_mode=filter_mode,
            now=now,
        )


@reminders_bp.route("/create", methods=["POST"])
def create_reminder():
    title = (request.form.get("title") or "").strip()
    if not title:
        flash("Reminder title is required.", "danger")
        return redirect(url_for("reminders.list_reminders"))

    r_date = parse_date(request.form.get("remind_date")) or utcnow().date()
    r_time = parse_time(request.form.get("remind_time")) or utcnow().time().replace(second=0, microsecond=0)
    recurrence = request.form.get("recurrence", "none")
    interval = max(1, parse_int(request.form.get("recurrence_interval"), 1) or 1)

    with db_session() as db:
        rem = Reminder(
            title=title,
            description=request.form.get("description") or "",
            reminder_type=request.form.get("reminder_type", "personal"),
            remind_date=r_date,
            remind_time=r_time,
            next_trigger_at=datetime.combine(r_date, r_time),
            recurrence=recurrence,
            recurrence_interval=interval,
            priority=request.form.get("priority", "Medium"),
            task_id=parse_int(request.form.get("task_id")),
            project_id=parse_int(request.form.get("project_id")),
        )
        db.add(rem)
        db.flush()
        log_activity(db, "created", "reminder", f"Scheduled reminder: {title}", rem.id)

    flash("Reminder scheduled.", "success")
    return redirect(url_for("reminders.list_reminders"))


@reminders_bp.route("/<int:reminder_id>/snooze", methods=["POST"])
def snooze_reminder(reminder_id: int):
    minutes = max(1, parse_int(request.form.get("minutes"), 15) or 15)
    with db_session() as db:
        rem = db.get(Reminder, reminder_id)
        if rem:
            target = utcnow() + timedelta(minutes=minutes)
            rem.snoozed_until = target
            rem.next_trigger_at = target
            rem.remind_date = target.date()
            rem.remind_time = target.time().replace(microsecond=0)
            log_activity(db, "snoozed", "reminder", f"Snoozed '{rem.title}' for {minutes}m", rem.id)
    flash(f"Reminder snoozed for {minutes} minutes.", "info")
    return redirect(request.referrer or url_for("reminders.list_reminders"))


@reminders_bp.route("/<int:reminder_id>/complete", methods=["POST"])
def complete_reminder(reminder_id: int):
    with db_session() as db:
        rem = db.get(Reminder, reminder_id)
        if rem:
            rem.is_completed = True
            rem.is_active = False
            log_activity(db, "completed", "reminder", f"Completed reminder: {rem.title}", rem.id)
    return redirect(request.referrer or url_for("reminders.list_reminders"))


@reminders_bp.route("/<int:reminder_id>/dismiss", methods=["POST"])
def dismiss_reminder(reminder_id: int):
    with db_session() as db:
        rem = db.get(Reminder, reminder_id)
        if rem:
            rem.is_dismissed = True
            rem.is_active = False
    return redirect(request.referrer or url_for("reminders.list_reminders"))


@reminders_bp.route("/<int:reminder_id>/delete", methods=["POST"])
def delete_reminder(reminder_id: int):
    with db_session() as db:
        rem = db.get(Reminder, reminder_id)
        if rem:
            db.delete(rem)
    flash("Reminder deleted.", "info")
    return redirect(url_for("reminders.list_reminders"))


# --- Notification Polling API ---

@reminders_bp.route("/api/notifications")
def api_notifications():
    with db_session() as db:
        unread = get_unread_notifications(db, limit=15)
        recent = (
            db.query(NotificationHistory)
            .order_by(NotificationHistory.created_at.desc())
            .limit(20)
            .all()
        )
        return jsonify({
            "unread_count": len(unread),
            "notifications": [
                {
                    "id": n.id,
                    "title": n.title,
                    "message": n.message,
                    "level": n.level,
                    "is_read": n.is_read,
                    "created_at": n.created_at.strftime("%Y-%m-%d %H:%M UTC"),
                }
                for n in recent
            ],
        })


@reminders_bp.route("/api/notifications/<int:notif_id>/read", methods=["POST"])
def api_mark_read(notif_id: int):
    with db_session() as db:
        ok = mark_notification_read(db, notif_id)
    return jsonify({"ok": ok})


@reminders_bp.route("/api/notifications/read-all", methods=["POST"])
def api_mark_all_read():
    with db_session() as db:
        count = mark_all_notifications_read(db)
    return jsonify({"ok": True, "marked": count})
