"""Meetings and Action Items management routes."""

from __future__ import annotations

from datetime import datetime, time
from flask import Blueprint, flash, redirect, render_template, request, url_for

from database.database import db_session, utcnow
from database.models import Attachment, Contact, Meeting, Project, Task
from modules import parse_date, parse_int, parse_time
from services.file_service import save_uploaded_file
from services.productivity_service import log_activity

meetings_bp = Blueprint("meetings", __name__, url_prefix="/meetings")


@meetings_bp.route("/")
def list_meetings():
    with db_session() as db:
        meetings = db.query(Meeting).order_by(Meeting.meeting_at.desc()).all()
        projects = db.query(Project).order_by(Project.name.asc()).all()
        contacts = db.query(Contact).order_by(Contact.name.asc()).all()
        return render_template(
            "meetings/index.html",
            meetings=meetings,
            projects=projects,
            contacts=contacts,
            today=utcnow().date(),
        )


@meetings_bp.route("/create", methods=["POST"])
def create_meeting():
    title = (request.form.get("title") or "").strip()
    if not title:
        flash("Meeting title is required.", "danger")
        return redirect(url_for("meetings.list_meetings"))

    m_date = parse_date(request.form.get("meeting_date")) or utcnow().date()
    m_time = parse_time(request.form.get("meeting_time")) or time(10, 0)
    contact_ids = [parse_int(cid) for cid in request.form.getlist("participant_ids")]
    valid_ids = [cid for cid in contact_ids if cid]

    with db_session() as db:
        meeting = Meeting(
            title=title,
            meeting_at=datetime.combine(m_date, m_time),
            location=request.form.get("location") or None,
            participants_text=request.form.get("participants_text") or "",
            agenda=request.form.get("agenda") or "",
            discussion_notes=request.form.get("discussion_notes") or "",
            decisions=request.form.get("decisions") or "",
            action_items_text=request.form.get("action_items_text") or "",
            follow_up_date=parse_date(request.form.get("follow_up_date")),
            project_id=parse_int(request.form.get("project_id")),
        )
        if valid_ids:
            meeting.participants = db.query(Contact).filter(Contact.id.in_(valid_ids)).all()
        db.add(meeting)
        db.flush()
        log_activity(db, "created", "meeting", f"Recorded meeting: {title}", meeting.id)
        mid = meeting.id

    flash("Meeting saved.", "success")
    return redirect(url_for("meetings.detail_meeting", meeting_id=mid))


@meetings_bp.route("/<int:meeting_id>", methods=["GET", "POST"])
def detail_meeting(meeting_id: int):
    with db_session() as db:
        meeting = db.get(Meeting, meeting_id)
        if not meeting:
            flash("Meeting not found.", "warning")
            return redirect(url_for("meetings.list_meetings"))

        if request.method == "POST":
            m_date = parse_date(request.form.get("meeting_date")) or meeting.meeting_at.date()
            m_time = parse_time(request.form.get("meeting_time")) or meeting.meeting_at.time()
            meeting.title = (request.form.get("title") or "").strip() or meeting.title
            meeting.meeting_at = datetime.combine(m_date, m_time)
            meeting.location = request.form.get("location") or None
            meeting.participants_text = request.form.get("participants_text") or ""
            meeting.agenda = request.form.get("agenda") or ""
            meeting.discussion_notes = request.form.get("discussion_notes") or ""
            meeting.decisions = request.form.get("decisions") or ""
            meeting.action_items_text = request.form.get("action_items_text") or ""
            meeting.follow_up_date = parse_date(request.form.get("follow_up_date"))
            meeting.project_id = parse_int(request.form.get("project_id"))

            contact_ids = [parse_int(cid) for cid in request.form.getlist("participant_ids")]
            valid_ids = [cid for cid in contact_ids if cid]
            meeting.participants = db.query(Contact).filter(Contact.id.in_(valid_ids)).all() if valid_ids else []
            log_activity(db, "updated", "meeting", f"Updated meeting: {meeting.title}", meeting.id)
            flash("Meeting updated.", "success")
            return redirect(url_for("meetings.detail_meeting", meeting_id=meeting.id))

        projects = db.query(Project).order_by(Project.name.asc()).all()
        contacts = db.query(Contact).order_by(Contact.name.asc()).all()
        return render_template(
            "meetings/detail.html",
            meeting=meeting,
            projects=projects,
            contacts=contacts,
        )


@meetings_bp.route("/<int:meeting_id>/convert-action-item", methods=["POST"])
def convert_action_item(meeting_id: int):
    """Convert a meeting action item directly into a tracked Task."""
    action_title = (request.form.get("action_title") or "").strip()
    if not action_title:
        flash("Action item text is required.", "warning")
        return redirect(url_for("meetings.detail_meeting", meeting_id=meeting_id))

    with db_session() as db:
        meeting = db.get(Meeting, meeting_id)
        if not meeting:
            return redirect(url_for("meetings.list_meetings"))
        task = Task(
            title=action_title,
            description=f"Action item from meeting: {meeting.title}",
            due_date=parse_date(request.form.get("due_date")) or meeting.follow_up_date,
            priority=request.form.get("priority", "Medium"),
            status="Not Started",
            project_id=meeting.project_id,
            meeting_id=meeting.id,
        )
        db.add(task)
        db.flush()
        log_activity(db, "created", "task", f"Converted meeting action to task: {action_title}", task.id)

    flash(f"Created task: {action_title}", "success")
    return redirect(url_for("meetings.detail_meeting", meeting_id=meeting_id))


@meetings_bp.route("/<int:meeting_id>/attach", methods=["POST"])
def attach_meeting_file(meeting_id: int):
    uploaded = request.files.get("file")
    if uploaded and uploaded.filename:
        with db_session() as db:
            meeting = db.get(Meeting, meeting_id)
            if meeting:
                meta = save_uploaded_file(uploaded, category="attachments")
                db.add(
                    Attachment(
                        original_filename=meta["original_filename"],
                        stored_filename=meta["stored_filename"],
                        storage_category=meta["storage_category"],
                        mime_type=meta["mime_type"],
                        file_size=meta["file_size"],
                        checksum_sha256=meta["checksum_sha256"],
                        meeting_id=meeting.id,
                    )
                )
        flash("Attachment uploaded to meeting.", "success")
    return redirect(url_for("meetings.detail_meeting", meeting_id=meeting_id))


@meetings_bp.route("/<int:meeting_id>/delete", methods=["POST"])
def delete_meeting(meeting_id: int):
    with db_session() as db:
        meeting = db.get(Meeting, meeting_id)
        if meeting:
            db.delete(meeting)
    flash("Meeting deleted.", "info")
    return redirect(url_for("meetings.list_meetings"))
