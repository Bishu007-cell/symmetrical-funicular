"""Goals and Habit Tracking routes."""

from __future__ import annotations

import json
from datetime import timedelta
from flask import Blueprint, flash, redirect, render_template, request, url_for

from database.database import db_session, utcnow
from database.models import Goal, Habit, HabitLog
from modules import parse_date, parse_int
from services.productivity_service import log_activity

goals_bp = Blueprint("goals", __name__, url_prefix="/goals")

GOAL_HORIZONS = [
    ("daily", "Daily"),
    ("weekly", "Weekly"),
    ("monthly", "Monthly"),
    ("yearly", "Yearly"),
    ("long_term", "Long-Term"),
]


def _recalculate_habit_streaks(db, habit: Habit) -> None:
    logs = (
        db.query(HabitLog)
        .filter(HabitLog.habit_id == habit.id, HabitLog.completed.is_(True))
        .order_by(HabitLog.log_date.desc())
        .all()
    )
    dates = sorted({l.log_date for l in logs}, reverse=True)
    if not dates:
        habit.current_streak = 0
        return

    today = utcnow().date()
    streak = 0
    cursor = today if dates[0] == today else (today - timedelta(days=1) if dates[0] == today - timedelta(days=1) else None)
    if cursor:
        date_set = set(dates)
        while cursor in date_set:
            streak += 1
            cursor -= timedelta(days=1)
    habit.current_streak = streak

    # Best streak
    asc_dates = sorted(dates)
    best = 0
    run = 0
    prev = None
    for d in asc_dates:
        if prev is None or (d - prev).days == 1:
            run += 1
        else:
            run = 1
        best = max(best, run)
        prev = d
    habit.best_streak = max(habit.best_streak, best)


@goals_bp.route("/")
def goals_dashboard():
    today = utcnow().date()
    with db_session() as db:
        goals = db.query(Goal).order_by(Goal.target_date.asc().nullslast(), Goal.created_at.desc()).all()
        habits = db.query(Habit).filter(Habit.is_active.is_(True)).order_by(Habit.name.asc()).all()
        today_done_ids = {
            row.habit_id
            for row in db.query(HabitLog)
            .filter(HabitLog.log_date == today, HabitLog.completed.is_(True))
            .all()
        }

        parsed_goals = []
        for g in goals:
            try:
                ms = json.loads(g.milestones_json or "[]")
            except Exception:
                ms = []
            parsed_goals.append((g, ms))

        # 7-day habit consistency chart data
        chart_labels = []
        chart_counts = []
        for offset in range(6, -1, -1):
            d = today - timedelta(days=offset)
            cnt = (
                db.query(HabitLog)
                .filter(HabitLog.log_date == d, HabitLog.completed.is_(True))
                .count()
            )
            chart_labels.append(d.strftime("%a %d"))
            chart_counts.append(cnt)

        return render_template(
            "goals/index.html",
            goals=parsed_goals,
            habits=habits,
            today_done_ids=today_done_ids,
            horizons=GOAL_HORIZONS,
            today=today,
            chart_labels=chart_labels,
            chart_counts=chart_counts,
        )


@goals_bp.route("/create", methods=["POST"])
def create_goal():
    title = (request.form.get("title") or "").strip()
    if not title:
        flash("Goal title is required.", "danger")
        return redirect(url_for("goals.goals_dashboard"))

    milestones_raw = (request.form.get("milestones_text") or "").splitlines()
    milestones = [{"title": line.strip(), "done": False} for line in milestones_raw if line.strip()]

    with db_session() as db:
        goal = Goal(
            title=title,
            description=request.form.get("description") or "",
            horizon=request.form.get("horizon", "monthly"),
            target_date=parse_date(request.form.get("target_date")),
            progress=max(0, min(100, parse_int(request.form.get("progress"), 0) or 0)),
            milestones_json=json.dumps(milestones),
        )
        db.add(goal)
        db.flush()
        log_activity(db, "created", "goal", f"Created goal: {title}", goal.id)

    flash("Goal added.", "success")
    return redirect(url_for("goals.goals_dashboard"))


@goals_bp.route("/<int:goal_id>/progress", methods=["POST"])
def update_goal_progress(goal_id: int):
    progress = max(0, min(100, parse_int(request.form.get("progress"), 0) or 0))
    with db_session() as db:
        goal = db.get(Goal, goal_id)
        if goal:
            goal.progress = progress
            goal.status = "Completed" if progress == 100 else "Active"
            log_activity(db, "updated", "goal", f"Goal '{goal.title}' progress -> {progress}%", goal.id)
    return redirect(url_for("goals.goals_dashboard"))


@goals_bp.route("/<int:goal_id>/delete", methods=["POST"])
def delete_goal(goal_id: int):
    with db_session() as db:
        goal = db.get(Goal, goal_id)
        if goal:
            db.delete(goal)
    return redirect(url_for("goals.goals_dashboard"))


# --- Habits ---

@goals_bp.route("/habits/create", methods=["POST"])
def create_habit():
    name = (request.form.get("name") or "").strip()
    if name:
        with db_session() as db:
            habit = Habit(
                name=name,
                description=request.form.get("description") or "",
                frequency=request.form.get("frequency", "daily"),
                color=request.form.get("color", "#10b981"),
            )
            db.add(habit)
            db.flush()
            log_activity(db, "created", "habit", f"Created habit: {name}", habit.id)
        flash("Habit created.", "success")
    return redirect(url_for("goals.goals_dashboard"))


@goals_bp.route("/habits/<int:habit_id>/checkin", methods=["POST"])
def checkin_habit(habit_id: int):
    today = utcnow().date()
    with db_session() as db:
        habit = db.get(Habit, habit_id)
        if not habit:
            return redirect(url_for("goals.goals_dashboard"))
        existing = (
            db.query(HabitLog)
            .filter(HabitLog.habit_id == habit.id, HabitLog.log_date == today)
            .first()
        )
        if existing:
            db.delete(existing)
        else:
            db.add(HabitLog(habit_id=habit.id, log_date=today, completed=True))
        db.flush()
        _recalculate_habit_streaks(db, habit)
        log_activity(db, "checkin", "habit", f"Checked in habit: {habit.name}", habit.id)
    return redirect(url_for("goals.goals_dashboard"))


@goals_bp.route("/habits/<int:habit_id>/delete", methods=["POST"])
def delete_habit(habit_id: int):
    with db_session() as db:
        habit = db.get(Habit, habit_id)
        if habit:
            db.delete(habit)
    return redirect(url_for("goals.goals_dashboard"))
