"""Executive Dashboard, Quick Capture, and Workspace Lock routes."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from flask import (
    Blueprint,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session as flask_session,
    url_for,
)
from werkzeug.security import check_password_hash

from database.database import db_session, utcnow
from database.models import (
    ActivityLog,
    JournalEntry,
    Note,
    Project,
    Reminder,
    Task,
    User,
)
from modules import parse_date, parse_time
from services.productivity_service import (
    compute_daily_productivity_score,
    get_weekly_progress_series,
    log_activity,
)
from services.state_service import load_recovery_state

dashboard_bp = Blueprint("dashboard", __name__)


@dashboard_bp.route("/")
def index():
    """Restore user's last active view or default dashboard on launch."""
    with db_session() as db:
        state = load_recovery_state(db)
        preferred = state["preferred_view"] or "/dashboard"
        # Recovery state can contain browser discovery URLs (for example Chrome's
        # /.well-known/appspecific/com.chrome.devtools.json probe), which are not
        # application pages. Only restore a local app path.
        if (
            not preferred.startswith("/")
            or preferred.startswith("//")
            or preferred == "/"
            or preferred.startswith(("/.well-known/", "/static/"))
        ):
            preferred = "/dashboard"
    return redirect(preferred)


@dashboard_bp.route("/dashboard")
def dashboard_view():
    """Render the Executive Dashboard with real SQLite metrics."""
    today = utcnow().date()
    upcoming_date = today + timedelta(days=7)

    with db_session() as db:
        incomplete_tasks = (
            db.query(Task)
            .filter(Task.status.notin_(["Completed", "Cancelled"]))
            .order_by(Task.due_date.asc().nullslast(), Task.priority.asc())
            .all()
        )
        today_tasks = [t for t in incomplete_tasks if t.due_date == today or t.is_my_day]
        overdue_tasks = [t for t in incomplete_tasks if t.due_date and t.due_date < today]
        upcoming_tasks = [
            t for t in incomplete_tasks
            if t.due_date and today < t.due_date <= upcoming_date
        ]

        completed_today_count = (
            db.query(Task)
            .filter(
                Task.status == "Completed",
                Task.completed_at >= datetime.combine(today, time.min),
            )
            .count()
        )
        total_completed_count = db.query(Task).filter(Task.status == "Completed").count()

        pending_reminders = (
            db.query(Reminder)
            .filter(
                Reminder.is_active.is_(True),
                Reminder.is_completed.is_(False),
                Reminder.is_dismissed.is_(False),
            )
            .order_by(Reminder.next_trigger_at.asc())
            .limit(8)
            .all()
        )
        overdue_reminders_count = (
            db.query(Reminder)
            .filter(
                Reminder.is_active.is_(True),
                Reminder.is_completed.is_(False),
                Reminder.is_dismissed.is_(False),
                Reminder.next_trigger_at <= utcnow(),
            )
            .count()
        )

        active_projects = (
            db.query(Project)
            .filter(Project.status.in_(["Active", "Planning"]))
            .order_by(Project.deadline.asc().nullslast())
            .limit(6)
            .all()
        )

        recent_notes = (
            db.query(Note)
            .filter(Note.is_trashed.is_(False), Note.is_archived.is_(False))
            .order_by(Note.is_pinned.desc(), Note.updated_at.desc())
            .limit(6)
            .all()
        )

        recent_activities = (
            db.query(ActivityLog)
            .order_by(ActivityLog.created_at.desc())
            .limit(10)
            .all()
        )

        score = compute_daily_productivity_score(db, today)
        weekly = get_weekly_progress_series(db)

        return render_template(
            "dashboard/index.html",
            today_tasks=today_tasks,
            overdue_tasks=overdue_tasks,
            upcoming_tasks=upcoming_tasks,
            completed_today_count=completed_today_count,
            total_completed_count=total_completed_count,
            incomplete_count=len(incomplete_tasks),
            pending_reminders=pending_reminders,
            overdue_reminders_count=overdue_reminders_count,
            active_projects=active_projects,
            recent_notes=recent_notes,
            recent_activities=recent_activities,
            productivity_score=score,
            weekly_series=weekly,
            today=today,
        )


@dashboard_bp.route("/quick-capture", methods=["POST"])
def quick_capture():
    """Create a task, note, reminder, or journal entry from anywhere in seconds."""
    capture_type = request.form.get("capture_type", "task")
    title = (request.form.get("title") or "").strip()
    content = (request.form.get("content") or "").strip()

    if not title:
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return jsonify({"ok": False, "error": "Title is required."}), 400
        flash("Title is required for quick capture.", "danger")
        return redirect(request.referrer or url_for("dashboard.dashboard_view"))

    with db_session() as db:
        created_id = None
        if capture_type == "task":
            due_d = parse_date(request.form.get("due_date"))
            priority = request.form.get("priority", "Medium")
            is_my_day = request.form.get("is_my_day") == "1"
            task = Task(
                title=title,
                description=content,
                due_date=due_d,
                priority=priority,
                status="Inbox" if not is_my_day else "Not Started",
                is_my_day=is_my_day,
            )
            db.add(task)
            db.flush()
            created_id = task.id
            log_activity(db, "created", "task", f"Quick-captured task: {title}", task.id)
        elif capture_type == "note":
            note_type = request.form.get("note_type", "quick")
            note = Note(title=title, content=content, note_type=note_type)
            db.add(note)
            db.flush()
            created_id = note.id
            log_activity(db, "created", "note", f"Quick-captured note: {title}", note.id)
        elif capture_type == "reminder":
            r_date = parse_date(request.form.get("remind_date")) or utcnow().date()
            r_time = parse_time(request.form.get("remind_time")) or (utcnow() + timedelta(minutes=30)).time().replace(second=0, microsecond=0)
            trigger_dt = datetime.combine(r_date, r_time)
            rem = Reminder(
                title=title,
                description=content,
                remind_date=r_date,
                remind_time=r_time,
                next_trigger_at=trigger_dt,
                priority=request.form.get("priority", "Medium"),
            )
            db.add(rem)
            db.flush()
            created_id = rem.id
            log_activity(db, "created", "reminder", f"Quick-captured reminder: {title}", rem.id)
        elif capture_type == "journal":
            entry = JournalEntry(
                entry_date=utcnow().date(),
                title=title,
                content=content,
                mood=request.form.get("mood") or None,
            )
            db.add(entry)
            db.flush()
            created_id = entry.id
            log_activity(db, "created", "journal", f"Quick-captured journal: {title}", entry.id)

    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify({"ok": True, "id": created_id, "type": capture_type})
    flash(f"Captured {capture_type}: {title}", "success")
    return redirect(request.referrer or url_for("dashboard.dashboard_view"))


@dashboard_bp.route("/lock", methods=["GET", "POST"])
def lock_screen():
    """Optional local PIN lock screen."""
    with db_session() as db:
        user = db.query(User).first()
        if not user or not user.lock_enabled or not user.pin_hash:
            flask_session["unlocked"] = True
            return redirect(url_for("dashboard.dashboard_view"))

        if request.method == "POST":
            pin = (request.form.get("pin") or "").strip()
            if check_password_hash(user.pin_hash, pin):
                flask_session["unlocked"] = True
                return redirect(url_for("dashboard.dashboard_view"))
            flash("Incorrect PIN.", "danger")

    return render_template("components/lock.html")


@dashboard_bp.route("/lock-now", methods=["POST"])
def lock_now():
    flask_session["unlocked"] = False
    return redirect(url_for("dashboard.lock_screen"))
