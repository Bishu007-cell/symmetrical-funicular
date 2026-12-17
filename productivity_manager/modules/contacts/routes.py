"""Personal Contacts and Reference Directory routes."""

from __future__ import annotations

from flask import Blueprint, flash, redirect, render_template, request, url_for
from sqlalchemy import or_

from database.database import db_session
from database.models import Contact, Note
from modules import parse_int
from services.productivity_service import log_activity

contacts_bp = Blueprint("contacts", __name__, url_prefix="/contacts")


@contacts_bp.route("/")
def list_contacts():
    q = (request.args.get("q") or "").strip()
    with db_session() as db:
        query = db.query(Contact)
        if q:
            like = f"%{q}%"
            query = query.filter(
                or_(
                    Contact.name.ilike(like),
                    Contact.organization.ilike(like),
                    Contact.email.ilike(like),
                    Contact.position.ilike(like),
                )
            )
        contacts = query.order_by(Contact.name.asc()).all()
        notes = db.query(Note).filter(Note.is_trashed.is_(False)).order_by(Note.title.asc()).all()
        return render_template("contacts/index.html", contacts=contacts, notes=notes, search_query=q)


@contacts_bp.route("/create", methods=["POST"])
def create_contact():
    name = (request.form.get("name") or "").strip()
    if not name:
        flash("Contact name is required.", "danger")
        return redirect(url_for("contacts.list_contacts"))

    with db_session() as db:
        contact = Contact(
            name=name,
            organization=request.form.get("organization") or None,
            email=request.form.get("email") or None,
            phone=request.form.get("phone") or None,
            position=request.form.get("position") or None,
            description=request.form.get("description") or "",
            important_dates=request.form.get("important_dates") or None,
            related_note_id=parse_int(request.form.get("related_note_id")),
        )
        db.add(contact)
        db.flush()
        log_activity(db, "created", "contact", f"Added contact: {name}", contact.id)

    flash("Contact saved.", "success")
    return redirect(url_for("contacts.list_contacts"))


@contacts_bp.route("/<int:contact_id>/delete", methods=["POST"])
def delete_contact(contact_id: int):
    with db_session() as db:
        contact = db.get(Contact, contact_id)
        if contact:
            db.delete(contact)
    flash("Contact deleted.", "info")
    return redirect(url_for("contacts.list_contacts"))
