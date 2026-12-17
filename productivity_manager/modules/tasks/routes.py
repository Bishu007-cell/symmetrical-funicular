"""Task Management, Kanban Board, Subtasks, and Task Time Tracker routes."""

from __future__ import annotations

from datetime import datetime, timedelta
from flask import (
    Blueprint,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)

from database.database import db_session, utcnow
from database.models import (
    Note,
    Project,
    Reminder,
    Subtask,
    Tag,
    Task,
    TaskHistory,
    TaskTimeLog,
)
from modules import parse_date, parse_int, parse_time, sync_tags
from services.productivity_service import log_activity, recalculate_project_progress

tasks_bp = Blueprint("tasks", __name__, url_prefix="/tasks")

TASK_PRIORITIES = ["Critical", "High", "Medium", "Low"]
TASK_STATUSES = [
    "Inbox",
    "Not Started",
    "In Progress",
    "On Hold",
    "Waiting",
    "Completed",
    "Cancelled",
]


def _record_task_history(db, task_id: int, field: str, old_val, new_val) -> None:
    if str(old_val) != str(new_val):
        db.add(
            TaskHistory(
                task_id=task_id,
                field_name=field,
                old_value=str(old_val) if old_val is not None else None,
                new_value=str(new_val) if new_val is not None else None,
            )
        )


def _sync_task_completion_fields(task: Task, new_status: str) -> None:
    if new_status == "Completed":
        task.progress = 100
        if task.completed_at is None:
            task.completed_at = utcnow()
    elif task.status == "Completed" and new_status != "Completed":
        task.completed_at = None
        if task.progress == 100:
            task.progress = 50


@tasks_bp.route("/")
def list_tasks():
    view = request.args.get("view", "all")
    layout = request.args.get("layout", "list")
    project_id = parse_int(request.args.get("project_id"))
    priority_filter = request.args.get("priority", "")
    tag_name = request.args.get("tag", "").strip()
    today = utcnow().date()

    with db_session() as db:
        query = db.query(Task)

        if view == "my_day":
            query = query.filter(
                (Task.is_my_day.is_(True)) | (Task.due_date == today),
                Task.status.notin_(["Completed", "Cancelled"]),
            )
        elif view == "inbox":
            query = query.filter(Task.status == "Inbox")
        elif view == "upcoming":
            query = query.filter(
                Task.due_date.is_not(None),
                Task.due_date > today,
                Task.due_date <= today + timedelta(days=14),
                Task.status.notin_(["Completed", "Cancelled"]),
            )
        elif view == "overdue":
            query = query.filter(
                Task.due_date.is_not(None),
                Task.due_date < today,
                Task.status.notin_(["Completed", "Cancelled"]),
            )
        elif view == "completed":
            query = query.filter(Task.status == "Completed")
        elif view == "priority":
            query = query.filter(
                Task.priority.in_(["Critical", "High"]),
                Task.status.notin_(["Completed", "Cancelled"]),
            )

        if project_id:
            query = query.filter(Task.project_id == project_id)
        if priority_filter:
            query = query.filter(Task.priority == priority_filter)
        if tag_name:
            query = query.join(Task.tags).filter(Tag.name == tag_name)

        tasks = query.order_by(Task.due_date.asc().nullslast(), Task.position.asc(), Task.created_at.desc()).all()
        projects = db.query(Project).order_by(Project.name.asc()).all()
        active_timer = (
            db.query(TaskTimeLog)
            .filter(TaskTimeLog.is_running.is_(True))
            .order_by(TaskTimeLog.started_at.desc())
            .first()
        )

        kanban_columns = {}
        if layout == "kanban":
            for st in TASK_STATUSES:
                kanban_columns[st] = [t for t in tasks if t.status == st]

        return render_template(
            "tasks/index.html",
            tasks=tasks,
            kanban_columns=kanban_columns,
            projects=projects,
            statuses=TASK_STATUSES,
            priorities=TASK_PRIORITIES,
            view=view,
            layout=layout,
            selected_project_id=project_id,
            selected_priority=priority_filter,
            active_timer=active_timer,
            today=today,
        )


@tasks_bp.route("/create", methods=["POST"])
def create_task():
    title = (request.form.get("title") or "").strip()
    if not title:
        flash("Task title is required.", "danger")
        return redirect(request.referrer or url_for("tasks.list_tasks"))

    status = request.form.get("status", "Not Started")
    if status not in TASK_STATUSES:
        status = "Not Started"
    priority = request.form.get("priority", "Medium")
    if priority not in TASK_PRIORITIES:
        priority = "Medium"

    project_id = parse_int(request.form.get("project_id"))
    due_date = parse_date(request.form.get("due_date"))
    due_time = parse_time(request.form.get("due_time"))
    start_date = parse_date(request.form.get("start_date"))
    estimated = parse_int(request.form.get("estimated_minutes"))
    progress = max(0, min(100, parse_int(request.form.get("progress"), 0) or 0))

    with db_session() as db:
        task = Task(
            title=title,
            description=request.form.get("description") or "",
            start_date=start_date,
            due_date=due_date,
            due_time=due_time,
            priority=priority,
            status=status,
            category=request.form.get("category") or "General",
            estimated_minutes=estimated,
            progress=progress,
            is_my_day=request.form.get("is_my_day") == "1",
            project_id=project_id,
        )
        _sync_task_completion_fields(task, status)
        task.tags = sync_tags(db, request.form.get("tags", ""))
        db.add(task)
        db.flush()

        # Optional inline reminder
        if request.form.get("create_reminder") == "1" and due_date:
            r_time = due_time or datetime.strptime("09:00", "%H:%M").time()
            db.add(
                Reminder(
                    title=f"Task Due: {task.title}",
                    description=task.description,
                    reminder_type="task_deadline",
                    remind_date=due_date,
                    remind_time=r_time,
                    next_trigger_at=datetime.combine(due_date, r_time),
                    priority=priority,
                    task_id=task.id,
                    project_id=project_id,
                )
            )

        recalculate_project_progress(db, project_id)
        log_activity(db, "created", "task", f"Created task: {title}", task.id)
        task_id = task.id

    flash("Task created.", "success")
    return redirect(request.referrer or url_for("tasks.detail_task", task_id=task_id))


@tasks_bp.route("/<int:task_id>", methods=["GET", "POST"])
def detail_task(task_id: int):
    with db_session() as db:
        task = db.get(Task, task_id)
        if not task:
            flash("Task not found.", "warning")
            return redirect(url_for("tasks.list_tasks"))

        if request.method == "POST":
            old_project_id = task.project_id
            new_title = (request.form.get("title") or "").strip() or task.title
            new_status = request.form.get("status", task.status)
            new_priority = request.form.get("priority", task.priority)
            new_project_id = parse_int(request.form.get("project_id"))

            _record_task_history(db, task.id, "title", task.title, new_title)
            _record_task_history(db, task.id, "status", task.status, new_status)
            _record_task_history(db, task.id, "priority", task.priority, new_priority)

            task.title = new_title
            task.description = request.form.get("description") or ""
            task.start_date = parse_date(request.form.get("start_date"))
            task.due_date = parse_date(request.form.get("due_date"))
            task.due_time = parse_time(request.form.get("due_time"))
            task.category = request.form.get("category") or "General"
            task.estimated_minutes = parse_int(request.form.get("estimated_minutes"))
            task.progress = max(0, min(100, parse_int(request.form.get("progress"), task.progress) or 0))
            task.is_my_day = request.form.get("is_my_day") == "1"
            task.priority = new_priority if new_priority in TASK_PRIORITIES else task.priority
            _sync_task_completion_fields(task, new_status)
            task.status = new_status if new_status in TASK_STATUSES else task.status
            task.project_id = new_project_id
            task.tags = sync_tags(db, request.form.get("tags", ""))

            recalculate_project_progress(db, old_project_id)
            recalculate_project_progress(db, new_project_id)
            log_activity(db, "updated", "task", f"Updated task: {task.title}", task.id)
            flash("Task updated.", "success")
            return redirect(url_for("tasks.detail_task", task_id=task.id))

        projects = db.query(Project).order_by(Project.name.asc()).all()
        notes = db.query(Note).filter(Note.task_id == task.id, Note.is_trashed.is_(False)).all()
        active_timer = (
            db.query(TaskTimeLog)
            .filter(TaskTimeLog.task_id == task.id, TaskTimeLog.is_running.is_(True))
            .first()
        )
        return render_template(
            "tasks/detail.html",
            task=task,
            projects=projects,
            notes=notes,
            statuses=TASK_STATUSES,
            priorities=TASK_PRIORITIES,
            active_timer=active_timer,
        )


@tasks_bp.route("/<int:task_id>/toggle-complete", methods=["POST"])
def toggle_complete(task_id: int):
    with db_session() as db:
        task = db.get(Task, task_id)
        if not task:
            return jsonify({"ok": False}), 404
        old_status = task.status
        new_status = "Not Started" if task.status == "Completed" else "Completed"
        _record_task_history(db, task.id, "status", old_status, new_status)
        _sync_task_completion_fields(task, new_status)
        task.status = new_status
        recalculate_project_progress(db, task.project_id)
        log_activity(db, "status_changed", "task", f"Task '{task.title}' -> {new_status}", task.id)

    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify({"ok": True, "status": new_status})
    return redirect(request.referrer or url_for("tasks.list_tasks"))


@tasks_bp.route("/<int:task_id>/move-status", methods=["POST"])
def move_status(task_id: int):
    """Kanban drag-and-drop status update endpoint."""
    data = request.get_json(silent=True) or request.form
    new_status = data.get("status", "")
    if new_status not in TASK_STATUSES:
        return jsonify({"ok": False, "error": "Invalid status"}), 400

    with db_session() as db:
        task = db.get(Task, task_id)
        if not task:
            return jsonify({"ok": False, "error": "Task not found"}), 404
        _record_task_history(db, task.id, "status", task.status, new_status)
        _sync_task_completion_fields(task, new_status)
        task.status = new_status
        recalculate_project_progress(db, task.project_id)
        log_activity(db, "moved", "task", f"Moved '{task.title}' to {new_status}", task.id)
    return jsonify({"ok": True, "status": new_status})


@tasks_bp.route("/<int:task_id>/delete", methods=["POST"])
def delete_task(task_id: int):
    with db_session() as db:
        task = db.get(Task, task_id)
        if task:
            pid = task.project_id
            log_activity(db, "deleted", "task", f"Deleted task: {task.title}", task.id)
            db.delete(task)
            db.flush()
            recalculate_project_progress(db, pid)
    flash("Task deleted.", "info")
    return redirect(url_for("tasks.list_tasks"))


# --- Subtasks ---

@tasks_bp.route("/<int:task_id>/subtasks/add", methods=["POST"])
def add_subtask(task_id: int):
    title = (request.form.get("title") or "").strip()
    if title:
        with db_session() as db:
            task = db.get(Task, task_id)
            if task:
                pos = len(task.subtasks)
                db.add(Subtask(task_id=task.id, title=title, position=pos))
    return redirect(url_for("tasks.detail_task", task_id=task_id))


@tasks_bp.route("/subtasks/<int:subtask_id>/toggle", methods=["POST"])
def toggle_subtask(subtask_id: int):
    with db_session() as db:
        sub = db.get(Subtask, subtask_id)
        if not sub:
            return redirect(url_for("tasks.list_tasks"))
        sub.is_completed = not sub.is_completed
        task = sub.task
        if task and task.subtasks:
            done = sum(1 for s in task.subtasks if s.is_completed)
            task.progress = int(round((done / len(task.subtasks)) * 100))
            recalculate_project_progress(db, task.project_id)
        tid = sub.task_id
    return redirect(url_for("tasks.detail_task", task_id=tid))


@tasks_bp.route("/subtasks/<int:subtask_id>/delete", methods=["POST"])
def delete_subtask(subtask_id: int):
    with db_session() as db:
        sub = db.get(Subtask, subtask_id)
        tid = sub.task_id if sub else None
        if sub:
            db.delete(sub)
    return redirect(url_for("tasks.detail_task", task_id=tid) if tid else url_for("tasks.list_tasks"))


# --- Time Tracker ---

@tasks_bp.route("/<int:task_id>/timer/start", methods=["POST"])
def timer_start(task_id: int):
    with db_session() as db:
        task = db.get(Task, task_id)
        if not task:
            return jsonify({"ok": False, "error": "Task not found"}), 404

        # Pause any other currently running timer
        others = db.query(TaskTimeLog).filter(TaskTimeLog.is_running.is_(True), TaskTimeLog.is_paused.is_(False)).all()
        now = utcnow()
        for o in others:
            o.accumulated_seconds += max(0, int((now - o.started_at).total_seconds()))
            o.is_paused = True
            o.paused_at = now

        existing = db.query(TaskTimeLog).filter(TaskTimeLog.task_id == task_id, TaskTimeLog.is_running.is_(True)).first()
        if existing:
            if existing.is_paused:
                existing.is_paused = False
                existing.started_at = now
                existing.paused_at = None
        else:
            log = TaskTimeLog(
                task_id=task.id,
                project_id=task.project_id,
                description=f"Working on {task.title}",
                started_at=now,
                is_running=True,
                is_paused=False,
            )
            db.add(log)
            if task.status in ("Inbox", "Not Started"):
                task.status = "In Progress"
        log_activity(db, "timer_started", "task", f"Started timer on: {task.title}", task.id)

    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify({"ok": True})
    return redirect(request.referrer or url_for("tasks.detail_task", task_id=task_id))


@tasks_bp.route("/<int:task_id>/timer/pause", methods=["POST"])
def timer_pause(task_id: int):
    with db_session() as db:
        log = (
            db.query(TaskTimeLog)
            .filter(TaskTimeLog.task_id == task_id, TaskTimeLog.is_running.is_(True))
            .first()
        )
        if log and not log.is_paused:
            now = utcnow()
            log.accumulated_seconds += max(0, int((now - log.started_at).total_seconds()))
            log.is_paused = True
            log.paused_at = now
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify({"ok": True})
    return redirect(request.referrer or url_for("tasks.detail_task", task_id=task_id))


@tasks_bp.route("/<int:task_id>/timer/stop", methods=["POST"])
def timer_stop(task_id: int):
    with db_session() as db:
        log = (
            db.query(TaskTimeLog)
            .filter(TaskTimeLog.task_id == task_id, TaskTimeLog.is_running.is_(True))
            .first()
        )
        if log:
            now = utcnow()
            if not log.is_paused:
                log.accumulated_seconds += max(0, int((now - log.started_at).total_seconds()))
            log.is_running = False
            log.is_paused = False
            log.ended_at = now

            task = db.get(Task, task_id)
            if task:
                total_sec = sum(tl.accumulated_seconds for tl in task.time_logs)
                task.actual_minutes = int(round(total_sec / 60))
                log_activity(
                    db,
                    "timer_stopped",
                    "task",
                    f"Logged {int(round(log.accumulated_seconds / 60))}m on {task.title}",
                    task.id,
                )
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify({"ok": True})
    return redirect(request.referrer or url_for("tasks.detail_task", task_id=task_id))


@tasks_bp.route("/<int:task_id>/timer/manual", methods=["POST"])
def timer_manual_log(task_id: int):
    minutes = max(1, parse_int(request.form.get("minutes"), 15) or 15)
    desc = (request.form.get("description") or "").strip()
    with db_session() as db:
        task = db.get(Task, task_id)
        if task:
            now = utcnow()
            db.add(
                TaskTimeLog(
                    task_id=task.id,
                    project_id=task.project_id,
                    description=desc or f"Manual log ({minutes}m)",
                    started_at=now - timedelta(minutes=minutes),
                    ended_at=now,
                    accumulated_seconds=minutes * 60,
                    is_running=False,
                    is_manual=True,
                )
            )
            task.actual_minutes += minutes
            log_activity(db, "time_logged", "task", f"Manually logged {minutes}m on {task.title}", task.id)
    flash(f"Logged {minutes} minutes.", "success")
    return redirect(url_for("tasks.detail_task", task_id=task_id))
