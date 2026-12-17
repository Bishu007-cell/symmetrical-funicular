"""Daily Journal and Reflection Log routes."""

from __future__ import annotations

from flask import Blueprint, flash, redirect, render_template, request, url_for
from sqlalchemy import or_

from database.database import db_session, utcnow
from database.models import JournalEntry, Note, Task
from modules import parse_date, parse_int
from services.productivity_service import log_activity

journal_bp = Blueprint("journal", __name__, url_prefix="/journal")

MOODS = ["Energized", "Focused", "Calm", "Grateful", "Tired", "Stressed", "Neutral"]


@journal_bp.route("/")
def list_entries():
    q = (request.args.get("q") or "").strip()
    mood = request.args.get("mood", "")

    with db_session() as db:
        query = db.query(JournalEntry)
        if q:
            like = f"%{q}%"
            query = query.filter(
                or_(
                    JournalEntry.title.ilike(like),
                    JournalEntry.content.ilike(like),
                    JournalEntry.achievements.ilike(like),
                    JournalEntry.lessons_learned.ilike(like),
                )
            )
        if mood:
            query = query.filter(JournalEntry.mood == mood)

        entries = query.order_by(JournalEntry.entry_date.desc(), JournalEntry.created_at.desc()).all()
        tasks = db.query(Task).order_by(Task.updated_at.desc()).limit(30).all()
        notes = db.query(Note).filter(Note.is_trashed.is_(False)).order_by(Note.updated_at.desc()).limit(30).all()

        grouped: dict = {}
        for e in entries:
            grouped.setdefault(e.entry_date, []).append(e)

        return render_template(
            "journal/index.html",
            grouped_entries=grouped,
            moods=MOODS,
            tasks=tasks,
            notes=notes,
            today=utcnow().date(),
            search_query=q,
            selected_mood=mood,
        )


@journal_bp.route("/create", methods=["POST"])
def create_entry():
    title = (request.form.get("title") or "").strip() or f"Journal - {utcnow().strftime('%Y-%m-%d')}"
    entry_date = parse_date(request.form.get("entry_date")) or utcnow().date()

    with db_session() as db:
        entry = JournalEntry(
            entry_date=entry_date,
            title=title,
            content=request.form.get("content") or "",
            mood=request.form.get("mood") or None,
            important_events=request.form.get("important_events") or None,
            achievements=request.form.get("achievements") or None,
            challenges=request.form.get("challenges") or None,
            lessons_learned=request.form.get("lessons_learned") or None,
            related_task_id=parse_int(request.form.get("related_task_id")),
            related_note_id=parse_int(request.form.get("related_note_id")),
        )
        db.add(entry)
        db.flush()
        log_activity(db, "created", "journal", f"Added journal entry: {title}", entry.id)

    flash("Journal entry saved.", "success")
    return redirect(url_for("journal.list_entries"))


@journal_bp.route("/<int:entry_id>/delete", methods=["POST"])
def delete_entry(entry_id: int):
    with db_session() as db:
        entry = db.get(JournalEntry, entry_id)
        if entry:
            db.delete(entry)
    flash("Journal entry deleted.", "info")
    return redirect(url_for("journal.list_entries"))
