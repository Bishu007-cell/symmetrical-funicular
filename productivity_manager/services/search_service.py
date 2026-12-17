"""Global search service across all productivity modules."""

from __future__ import annotations

from datetime import date
from sqlalchemy import or_
from sqlalchemy.orm import Session

from database.models import (
    Attachment,
    Contact,
    JournalEntry,
    Meeting,
    Note,
    Project,
    Reminder,
    Tag,
    Task,
)


def global_search(
    session: Session,
    query: str = "",
    category: str = "all",
    tag_name: str = "",
    status: str = "",
    date_from: date | None = None,
    date_to: date | None = None,
    limit: int = 25,
) -> dict[str, list]:
    """Search across notes, tasks, projects, reminders, journal, meetings, contacts, attachments."""
    q = (query or "").strip()
    like = f"%{q}%"
    results: dict[str, list] = {
        "notes": [],
        "tasks": [],
        "projects": [],
        "reminders": [],
        "journal": [],
        "meetings": [],
        "contacts": [],
        "attachments": [],
    }

    if category in ("all", "notes"):
        nq = session.query(Note).filter(Note.is_trashed.is_(False))
        if q:
            nq = nq.filter(or_(Note.title.ilike(like), Note.content.ilike(like), Note.transcript.ilike(like)))
        if tag_name:
            nq = nq.join(Note.tags).filter(Tag.name == tag_name)
        if date_from:
            nq = nq.filter(Note.updated_at >= date_from)
        if date_to:
            nq = nq.filter(Note.updated_at <= date_to)
        results["notes"] = nq.order_by(Note.updated_at.desc()).limit(limit).all()

    if category in ("all", "tasks"):
        tq = session.query(Task)
        if q:
            tq = tq.filter(or_(Task.title.ilike(like), Task.description.ilike(like), Task.category.ilike(like)))
        if status:
            tq = tq.filter(Task.status == status)
        if tag_name:
            tq = tq.join(Task.tags).filter(Tag.name == tag_name)
        if date_from:
            tq = tq.filter(Task.due_date >= date_from)
        if date_to:
            tq = tq.filter(Task.due_date <= date_to)
        results["tasks"] = tq.order_by(Task.updated_at.desc()).limit(limit).all()

    if category in ("all", "projects"):
        pq = session.query(Project)
        if q:
            pq = pq.filter(or_(Project.name.ilike(like), Project.description.ilike(like)))
        if status:
            pq = pq.filter(Project.status == status)
        results["projects"] = pq.order_by(Project.updated_at.desc()).limit(limit).all()

    if category in ("all", "reminders"):
        rq = session.query(Reminder)
        if q:
            rq = rq.filter(or_(Reminder.title.ilike(like), Reminder.description.ilike(like)))
        results["reminders"] = rq.order_by(Reminder.next_trigger_at.asc()).limit(limit).all()

    if category in ("all", "journal"):
        jq = session.query(JournalEntry)
        if q:
            jq = jq.filter(or_(JournalEntry.title.ilike(like), JournalEntry.content.ilike(like)))
        if date_from:
            jq = jq.filter(JournalEntry.entry_date >= date_from)
        if date_to:
            jq = jq.filter(JournalEntry.entry_date <= date_to)
        results["journal"] = jq.order_by(JournalEntry.entry_date.desc()).limit(limit).all()

    if category in ("all", "meetings"):
        mq = session.query(Meeting)
        if q:
            mq = mq.filter(or_(Meeting.title.ilike(like), Meeting.discussion_notes.ilike(like), Meeting.agenda.ilike(like)))
        results["meetings"] = mq.order_by(Meeting.meeting_at.desc()).limit(limit).all()

    if category in ("all", "contacts"):
        cq = session.query(Contact)
        if q:
            cq = cq.filter(or_(Contact.name.ilike(like), Contact.organization.ilike(like), Contact.email.ilike(like)))
        results["contacts"] = cq.order_by(Contact.name.asc()).limit(limit).all()

    if category in ("all", "attachments"):
        aq = session.query(Attachment)
        if q:
            aq = aq.filter(or_(Attachment.original_filename.ilike(like), Attachment.description.ilike(like)))
        results["attachments"] = aq.order_by(Attachment.created_at.desc()).limit(limit).all()

    return results
