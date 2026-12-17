"""Central Attachment Management, Upload, Preview, and Download routes."""

from __future__ import annotations

from flask import Blueprint, current_app, flash, redirect, render_template, request, send_file, url_for

from database.database import db_session
from database.models import Attachment, Note, Project, Task
from modules import parse_int
from services.file_service import delete_stored_file, resolve_stored_file, save_uploaded_file
from services.productivity_service import log_activity

attachments_bp = Blueprint("attachments", __name__, url_prefix="/attachments")


@attachments_bp.route("/")
def list_attachments():
    with db_session() as db:
        items = db.query(Attachment).order_by(Attachment.created_at.desc()).all()
        notes = db.query(Note).filter(Note.is_trashed.is_(False)).order_by(Note.title.asc()).all()
        tasks = db.query(Task).order_by(Task.title.asc()).all()
        projects = db.query(Project).order_by(Project.name.asc()).all()
        return render_template(
            "attachments/index.html",
            attachments=items,
            notes=notes,
            tasks=tasks,
            projects=projects,
        )


@attachments_bp.route("/upload", methods=["POST"])
def upload_attachment():
    uploaded = request.files.get("file")
    if not uploaded or not uploaded.filename:
        flash("Please select a file.", "warning")
        return redirect(url_for("attachments.list_attachments"))

    ext = uploaded.filename.rsplit(".", 1)[-1].lower() if "." in uploaded.filename else ""
    cat = "images" if ext in current_app.config["ALLOWED_IMAGE_EXTENSIONS"] else "attachments"

    try:
        meta = save_uploaded_file(uploaded, category=cat)
    except ValueError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("attachments.list_attachments"))

    with db_session() as db:
        att = Attachment(
            original_filename=meta["original_filename"],
            stored_filename=meta["stored_filename"],
            storage_category=meta["storage_category"],
            mime_type=meta["mime_type"],
            file_size=meta["file_size"],
            checksum_sha256=meta["checksum_sha256"],
            description=request.form.get("description") or None,
            note_id=parse_int(request.form.get("note_id")),
            task_id=parse_int(request.form.get("task_id")),
            project_id=parse_int(request.form.get("project_id")),
        )
        db.add(att)
        db.flush()
        log_activity(db, "uploaded", "attachment", f"Uploaded file: {meta['original_filename']}", att.id)

    flash("File uploaded successfully.", "success")
    return redirect(request.referrer or url_for("attachments.list_attachments"))


@attachments_bp.route("/<int:attachment_id>/download")
def download_attachment(attachment_id: int):
    inline = request.args.get("inline") == "1"
    with db_session() as db:
        att = db.get(Attachment, attachment_id)
        if not att:
            return "Attachment not found", 404
        category = att.storage_category
        stored = att.stored_filename
        orig = att.original_filename
        mime = att.mime_type

    try:
        target = resolve_stored_file(category, stored)
        if not target.exists():
            return "File missing on disk", 404
        return send_file(
            target,
            mimetype=mime,
            as_attachment=not inline,
            download_name=orig,
        )
    except ValueError:
        return "Access denied", 403


@attachments_bp.route("/<int:attachment_id>/delete", methods=["POST"])
def delete_attachment(attachment_id: int):
    with db_session() as db:
        att = db.get(Attachment, attachment_id)
        if att:
            delete_stored_file(att.storage_category, att.stored_filename)
            log_activity(db, "deleted", "attachment", f"Deleted attachment: {att.original_filename}", att.id)
            db.delete(att)
    flash("Attachment deleted.", "info")
    return redirect(request.referrer or url_for("attachments.list_attachments"))
