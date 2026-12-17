"""Personal Calendar module with Daily, Weekly, and Monthly views."""

from __future__ import annotations

import calendar as pycal
from datetime import date, datetime, time, timedelta
from flask import Blueprint, flash, redirect, render_template, request, url_for

from database.database import db_session, utcnow
from database.models import (
    CalendarEvent,
    Meeting,
    Project,
    ProjectMilestone,
    Reminder,
    Task,
)
from modules import parse_date, parse_int, parse_time
from services.productivity_service import log_activity

calendar_bp = Blueprint("calendar", __name__, url_prefix="/calendar")


def _gather_calendar_items(db, start_dt: datetime, end_dt: datetime) -> list[dict]:
    """Collect events, task deadlines, reminders, milestones, and meetings in range."""
    items: list[dict] = []

    events = (
        db.query(CalendarEvent)
        .filter(CalendarEvent.start_at >= start_dt, CalendarEvent.start_at <= end_dt)
        .all()
    )
    for ev in events:
        items.append({
            "kind": "event",
            "id": ev.id,
            "title": ev.title,
            "date": ev.start_at.date(),
            "time_str": "All Day" if ev.all_day else ev.start_at.strftime("%H:%M"),
            "color": ev.color,
            "description": ev.description,
            "location": ev.location,
            "url": None,
        })

    tasks = (
        db.query(Task)
        .filter(
            Task.due_date >= start_dt.date(),
            Task.due_date <= end_dt.date(),
            Task.status != "Cancelled",
        )
        .all()
    )
    for t in tasks:
        items.append({
            "kind": "task",
            "id": t.id,
            "title": f"Task: {t.title}",
            "date": t.due_date,
            "time_str": t.due_time.strftime("%H:%M") if t.due_time else "Due",
            "color": "#10b981" if t.status == "Completed" else "#f59e0b",
            "description": t.description,
            "url": url_for("tasks.detail_task", task_id=t.id),
        })

    reminders = (
        db.query(Reminder)
        .filter(
            Reminder.next_trigger_at >= start_dt,
            Reminder.next_trigger_at <= end_dt,
            Reminder.is_completed.is_(False),
        )
        .all()
    )
    for r in reminders:
        items.append({
            "kind": "reminder",
            "id": r.id,
            "title": f"Reminder: {r.title}",
            "date": r.next_trigger_at.date(),
            "time_str": r.next_trigger_at.strftime("%H:%M"),
            "color": "#ef4444",
            "description": r.description,
            "url": url_for("reminders.list_reminders"),
        })

    meetings = (
        db.query(Meeting)
        .filter(Meeting.meeting_at >= start_dt, Meeting.meeting_at <= end_dt)
        .all()
    )
    for m in meetings:
        items.append({
            "kind": "meeting",
            "id": m.id,
            "title": f"Meeting: {m.title}",
            "date": m.meeting_at.date(),
            "time_str": m.meeting_at.strftime("%H:%M"),
            "color": "#8b5cf6",
            "description": m.agenda,
            "url": url_for("meetings.detail_meeting", meeting_id=m.id),
        })

    milestones = (
        db.query(ProjectMilestone)
        .filter(
            ProjectMilestone.due_date >= start_dt.date(),
            ProjectMilestone.due_date <= end_dt.date(),
        )
        .all()
    )
    for ms in milestones:
        items.append({
            "kind": "milestone",
            "id": ms.id,
            "title": f"Milestone: {ms.title}",
            "date": ms.due_date,
            "time_str": "Milestone",
            "color": "#06b6d4",
            "description": ms.description,
            "url": url_for("projects.detail_project", project_id=ms.project_id),
        })

    return items


@calendar_bp.route("/")
def calendar_view():
    view_mode = request.args.get("view", "month")
    today = utcnow().date()
    year = parse_int(request.args.get("year"), today.year) or today.year
    month = parse_int(request.args.get("month"), today.month) or today.month
    day = parse_int(request.args.get("day"), today.day) or today.day

    # Clamp month/day safely
    month = max(1, min(12, month))
    max_day = pycal.monthrange(year, month)[1]
    day = max(1, min(max_day, day))
    focus_date = date(year, month, day)

    if view_mode == "day":
        start_d, end_d = focus_date, focus_date
    elif view_mode == "week":
        start_d = focus_date - timedelta(days=focus_date.weekday())
        end_d = start_d + timedelta(days=6)
    else:
        start_d = date(year, month, 1)
        end_d = date(year, month, max_day)

    start_dt = datetime.combine(start_d, time.min)
    end_dt = datetime.combine(end_d, time.max)

    with db_session() as db:
        items = _gather_calendar_items(db, start_dt, end_dt)
        events_by_date: dict[date, list[dict]] = {}
        for item in items:
            events_by_date.setdefault(item["date"], []).append(item)

        raw_events = (
            db.query(CalendarEvent)
            .filter(CalendarEvent.start_at >= start_dt, CalendarEvent.start_at <= end_dt)
            .order_by(CalendarEvent.start_at.asc())
            .all()
        )
        projects = db.query(Project).order_by(Project.name.asc()).all()

    cal = pycal.Calendar(firstweekday=0)
    month_weeks = cal.monthdatescalendar(year, month)

    prev_month_date = (date(year, month, 1) - timedelta(days=1)).replace(day=1)
    next_month_date = (date(year, month, max_day) + timedelta(days=1)).replace(day=1)

    return render_template(
        "calendar/index.html",
        view_mode=view_mode,
        focus_date=focus_date,
        today=today,
        year=year,
        month=month,
        month_name=pycal.month_name[month],
        month_weeks=month_weeks,
        week_days=[start_d + timedelta(days=i) for i in range(7)] if view_mode == "week" else [],
        events_by_date=events_by_date,
        raw_events=raw_events,
        projects=projects,
        prev_month=prev_month_date,
        next_month=next_month_date,
    )


@calendar_bp.route("/events/create", methods=["POST"])
def create_event():
    title = (request.form.get("title") or "").strip()
    if not title:
        flash("Event title is required.", "danger")
        return redirect(url_for("calendar.calendar_view"))

    e_date = parse_date(request.form.get("start_date")) or utcnow().date()
    e_time = parse_time(request.form.get("start_time")) or time(9, 0)
    all_day = request.form.get("all_day") == "1"
    start_at = datetime.combine(e_date, time.min if all_day else e_time)

    end_date = parse_date(request.form.get("end_date")) or e_date
    end_time = parse_time(request.form.get("end_time"))
    end_at = datetime.combine(end_date, end_time) if end_time else None

    with db_session() as db:
        ev = CalendarEvent(
            title=title,
            description=request.form.get("description") or "",
            event_type=request.form.get("event_type", "personal"),
            start_at=start_at,
            end_at=end_at,
            all_day=all_day,
            location=request.form.get("location") or None,
            color=request.form.get("color", "#0ea5e9"),
            project_id=parse_int(request.form.get("project_id")),
        )
        db.add(ev)
        db.flush()
        log_activity(db, "created", "calendar_event", f"Added event: {title}", ev.id)

    flash("Calendar event created.", "success")
    return redirect(url_for("calendar.calendar_view", year=e_date.year, month=e_date.month))


@calendar_bp.route("/events/<int:event_id>/delete", methods=["POST"])
def delete_event(event_id: int):
    with db_session() as db:
        ev = db.get(CalendarEvent, event_id)
        if ev:
            db.delete(ev)
    flash("Event deleted.", "info")
    return redirect(request.referrer or url_for("calendar.calendar_view"))
