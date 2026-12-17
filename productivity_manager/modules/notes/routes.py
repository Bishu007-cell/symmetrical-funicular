"""Smart Notes, Voice Notes, Image Notes, Folders, Tags, and Trash management."""

from __future__ import annotations

import logging
import threading

from flask import (
    Blueprint,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)
from sqlalchemy import or_

from database.database import db_session, utcnow
from database.models import Attachment, Note, NoteFolder, Project, Tag, Task
from modules import parse_int, render_markdown_safe, sync_tags
from services.file_service import (
    delete_stored_file,
    resolve_stored_file,
    save_uploaded_file,
    transcribe_audio_offline,
)
from services.productivity_service import log_activity

notes_bp = Blueprint("notes", __name__, url_prefix="/notes")
logger = logging.getLogger(__name__)

NOTE_TYPES = [
    ("plain", "Plain Text"),
    ("rich", "Rich Text / Markdown"),
    ("voice", "Voice Recording"),
    ("image", "Image Note"),
    ("attachment", "Document Attachment"),
    ("meeting", "Meeting Note"),
    ("idea", "Ideas & Brainstorming"),
    ("research", "Research Note"),
    ("personal", "Personal Note"),
    ("quick", "Quick Note"),
]


@notes_bp.route("/")
def list_notes():
    view_filter = request.args.get("view", "all")
    folder_id = parse_int(request.args.get("folder_id"))
    note_type = request.args.get("type", "")
    tag_name = request.args.get("tag", "").strip()
    q = (request.args.get("q") or "").strip()

    with db_session() as db:
        query = db.query(Note)
        if view_filter == "trash":
            query = query.filter(Note.is_trashed.is_(True))
        elif view_filter == "archived":
            query = query.filter(Note.is_trashed.is_(False), Note.is_archived.is_(True))
        elif view_filter == "favorites":
            query = query.filter(Note.is_trashed.is_(False), Note.is_favorite.is_(True))
        else:
            query = query.filter(Note.is_trashed.is_(False), Note.is_archived.is_(False))

        if folder_id:
            query = query.filter(Note.folder_id == folder_id)
        if note_type:
            query = query.filter(Note.note_type == note_type)
        if tag_name:
            query = query.join(Note.tags).filter(Tag.name == tag_name)
        if q:
            like = f"%{q}%"
            query = query.filter(
                or_(Note.title.ilike(like), Note.content.ilike(like), Note.transcript.ilike(like))
            )

        notes = query.order_by(Note.is_pinned.desc(), Note.updated_at.desc()).all()
        folders = db.query(NoteFolder).order_by(NoteFolder.name.asc()).all()
        tags = db.query(Tag).order_by(Tag.name.asc()).all()
        projects = db.query(Project).order_by(Project.name.asc()).all()
        tasks = db.query(Task).filter(Task.status != "Completed").order_by(Task.title.asc()).all()

        return render_template(
            "notes/index.html",
            notes=notes,
            folders=folders,
            tags=tags,
            projects=projects,
            tasks=tasks,
            note_types=NOTE_TYPES,
            view_filter=view_filter,
            selected_folder_id=folder_id,
            selected_type=note_type,
            selected_tag=tag_name,
            search_query=q,
        )


@notes_bp.route("/create", methods=["POST"])
def create_note():
    title = (request.form.get("title") or "").strip() or "Untitled Note"
    content = request.form.get("content") or ""
    note_type = request.form.get("note_type", "plain")
    color_label = request.form.get("color_label", "default")
    folder_id = parse_int(request.form.get("folder_id"))
    project_id = parse_int(request.form.get("project_id"))
    task_id = parse_int(request.form.get("task_id"))
    tag_str = request.form.get("tags", "")
    image_caption = request.form.get("image_caption") or ""

    with db_session() as db:
        note = Note(
            title=title,
            content=content,
            note_type=note_type,
            color_label=color_label,
            is_markdown=(note_type != "plain"),
            is_pinned=request.form.get("is_pinned") == "1",
            is_favorite=request.form.get("is_favorite") == "1",
            folder_id=folder_id,
            project_id=project_id,
            task_id=task_id,
            image_caption=image_caption,
        )
        note.tags = sync_tags(db, tag_str)
        db.add(note)
        db.flush()

        # Handle optional image or document upload
        uploaded = request.files.get("file")
        if uploaded and uploaded.filename:
            is_img = note_type == "image"
            cat = "images" if is_img else "attachments"
            allowed = (
                current_app.config["ALLOWED_IMAGE_EXTENSIONS"]
                if is_img
                else current_app.config["ALLOWED_ATTACHMENT_EXTENSIONS"]
            )
            meta = save_uploaded_file(uploaded, category=cat, allowed_extensions=allowed)
            att = Attachment(
                original_filename=meta["original_filename"],
                stored_filename=meta["stored_filename"],
                storage_category=meta["storage_category"],
                mime_type=meta["mime_type"],
                file_size=meta["file_size"],
                checksum_sha256=meta["checksum_sha256"],
                description=image_caption or None,
                note_id=note.id,
            )
            db.add(att)

        log_activity(db, "created", "note", f"Created note: {note.title}", note.id)
        note_id = note.id

    flash("Note saved.", "success")
    return redirect(url_for("notes.view_note", note_id=note_id))


@notes_bp.route("/<int:note_id>", methods=["GET", "POST"])
def view_note(note_id: int):
    with db_session() as db:
        note = db.get(Note, note_id)
        if not note:
            flash("Note not found.", "warning")
            return redirect(url_for("notes.list_notes"))

        if request.method == "POST":
            note.title = (request.form.get("title") or "").strip() or note.title
            note.content = request.form.get("content") or ""
            note.note_type = request.form.get("note_type", note.note_type)
            note.color_label = request.form.get("color_label", note.color_label)
            note.folder_id = parse_int(request.form.get("folder_id"))
            note.project_id = parse_int(request.form.get("project_id"))
            note.task_id = parse_int(request.form.get("task_id"))
            note.image_caption = request.form.get("image_caption") or ""
            note.is_pinned = request.form.get("is_pinned") == "1"
            note.is_favorite = request.form.get("is_favorite") == "1"
            note.tags = sync_tags(db, request.form.get("tags", ""))
            log_activity(db, "updated", "note", f"Updated note: {note.title}", note.id)
            flash("Note updated.", "success")
            return redirect(url_for("notes.view_note", note_id=note.id))

        folders = db.query(NoteFolder).order_by(NoteFolder.name.asc()).all()
        projects = db.query(Project).order_by(Project.name.asc()).all()
        tasks = db.query(Task).order_by(Task.title.asc()).all()
        rendered_html = render_markdown_safe(note.content)

        return render_template(
            "notes/detail.html",
            note=note,
            rendered_html=rendered_html,
            folders=folders,
            projects=projects,
            tasks=tasks,
            note_types=NOTE_TYPES,
        )


@notes_bp.route("/<int:note_id>/autosave", methods=["POST"])
def autosave_note(note_id: int):
    """Debounced autosave endpoint for note content and title."""
    data = request.get_json(silent=True) or {}
    with db_session() as db:
        note = db.get(Note, note_id)
        if not note:
            return jsonify({"ok": False, "error": "Note not found"}), 404
        if "title" in data and data["title"].strip():
            note.title = data["title"].strip()[:255]
        if "content" in data:
            note.content = data["content"]
        return jsonify({"ok": True, "updated_at": utcnow().isoformat()})


@notes_bp.route("/<int:note_id>/transcribe", methods=["POST"])
def retry_voice_transcription(note_id: int):
    """Queue transcription again for a saved voice note without a transcript."""
    with db_session() as db:
        note = db.get(Note, note_id)
        if not note or note.note_type != "voice" or not note.audio_filename:
            flash("Voice recording not found.", "warning")
            return redirect(url_for("notes.list_notes"))
        if note.transcript:
            flash("This recording already has a transcript.", "info")
            return redirect(url_for("notes.view_note", note_id=note_id))
        audio_path = resolve_stored_file("voice_notes", note.audio_filename)

    if not audio_path.exists():
        flash("The audio file for this recording could not be found.", "danger")
        return redirect(url_for("notes.view_note", note_id=note_id))

    threading.Thread(
        target=_transcribe_voice_note,
        args=(note_id, audio_path, current_app.config.get("VOICE_TRANSCRIPTION_LANGUAGE", "auto")),
        name=f"voice-transcription-{note_id}",
        daemon=True,
    ).start()
    flash("Transcription started. Refresh this note in a few moments.", "info")
    return redirect(url_for("notes.view_note", note_id=note_id))


@notes_bp.route("/<int:note_id>/attach", methods=["POST"])
def attach_to_note(note_id: int):
    uploaded = request.files.get("file")
    if not uploaded or not uploaded.filename:
        flash("Please choose a file to attach.", "warning")
        return redirect(url_for("notes.view_note", note_id=note_id))

    with db_session() as db:
        note = db.get(Note, note_id)
        if not note:
            flash("Note not found.", "warning")
            return redirect(url_for("notes.list_notes"))

        ext = uploaded.filename.rsplit(".", 1)[-1].lower() if "." in uploaded.filename else ""
        cat = "images" if ext in current_app.config["ALLOWED_IMAGE_EXTENSIONS"] else "attachments"
        try:
            meta = save_uploaded_file(uploaded, category=cat)
        except ValueError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("notes.view_note", note_id=note_id))

        att = Attachment(
            original_filename=meta["original_filename"],
            stored_filename=meta["stored_filename"],
            storage_category=meta["storage_category"],
            mime_type=meta["mime_type"],
            file_size=meta["file_size"],
            checksum_sha256=meta["checksum_sha256"],
            note_id=note.id,
        )
        db.add(att)
        log_activity(db, "attached", "note", f"Attached {meta['original_filename']} to {note.title}", note.id)
    flash("Attachment added to note.", "success")
    return redirect(url_for("notes.view_note", note_id=note_id))


@notes_bp.route("/<int:note_id>/toggle/<flag>", methods=["POST"])
def toggle_note_flag(note_id: int, flag: str):
    with db_session() as db:
        note = db.get(Note, note_id)
        if not note:
            return redirect(url_for("notes.list_notes"))
        if flag == "pin":
            note.is_pinned = not note.is_pinned
        elif flag == "favorite":
            note.is_favorite = not note.is_favorite
        elif flag == "archive":
            note.is_archived = not note.is_archived
        elif flag == "trash":
            note.is_trashed = True
            note.trashed_at = utcnow()
        elif flag == "restore":
            note.is_trashed = False
            note.trashed_at = None
    return redirect(request.referrer or url_for("notes.list_notes"))


@notes_bp.route("/<int:note_id>/delete-permanent", methods=["POST"])
def delete_note_permanent(note_id: int):
    with db_session() as db:
        note = db.get(Note, note_id)
        if note:
            for att in note.attachments:
                delete_stored_file(att.storage_category, att.stored_filename)
            if note.audio_filename:
                delete_stored_file("voice_notes", note.audio_filename)
            log_activity(db, "deleted", "note", f"Permanently deleted note: {note.title}", note.id)
            db.delete(note)
    flash("Note permanently deleted.", "info")
    return redirect(url_for("notes.list_notes", view="trash"))


@notes_bp.route("/folders/create", methods=["POST"])
def create_folder():
    name = (request.form.get("name") or "").strip()
    color = request.form.get("color", "#64748b")
    if name:
        with db_session() as db:
            db.add(NoteFolder(name=name, color=color))
        flash(f"Folder '{name}' created.", "success")
    return redirect(request.referrer or url_for("notes.list_notes"))


# --- Voice Notes ---

@notes_bp.route("/voice")
def voice_notes_view():
    with db_session() as db:
        voice_notes = (
            db.query(Note)
            .filter(Note.note_type == "voice", Note.is_trashed.is_(False))
            .order_by(Note.created_at.desc())
            .all()
        )
        return render_template(
            "notes/voice.html",
            voice_notes=voice_notes,
            transcription_language=current_app.config.get("VOICE_TRANSCRIPTION_LANGUAGE", "auto"),
        )


@notes_bp.route("/voice/upload", methods=["POST"])
def upload_voice_note():
    audio_file = request.files.get("audio")
    title = (request.form.get("title") or "").strip() or f"Voice Note {utcnow().strftime('%Y-%m-%d %H:%M')}"
    duration = float(request.form.get("duration") or 0)

    if not audio_file:
        return jsonify({"ok": False, "error": "No audio file uploaded."}), 400

    try:
        meta = save_uploaded_file(
            audio_file,
            category="voice_notes",
            allowed_extensions=current_app.config["ALLOWED_AUDIO_EXTENSIONS"],
        )
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400

    with db_session() as db:
        note = Note(
            title=title,
            content="",
            note_type="voice",
            audio_filename=meta["stored_filename"],
            audio_duration_seconds=duration,
            transcript=None,
        )
        db.add(note)
        db.flush()
        log_activity(db, "created", "voice_note", f"Recorded voice note: {title}", note.id)
        note_id = note.id

    # Persist the recording before doing optional CPU-heavy transcription.
    threading.Thread(
        target=_transcribe_voice_note,
        args=(note_id, meta["path"], current_app.config.get("VOICE_TRANSCRIPTION_LANGUAGE", "auto")),
        name=f"voice-transcription-{note_id}",
        daemon=True,
    ).start()
    return jsonify({"ok": True, "id": note_id, "transcription": "pending"})


def _transcribe_voice_note(note_id: int, audio_path, language: str = "auto") -> None:
    """Transcribe a saved voice note without delaying its upload response."""
    try:
        transcript = transcribe_audio_offline(audio_path, language=language)
        if not transcript:
            return
        with db_session() as db:
            note = db.query(Note).filter(Note.id == note_id).first()
            if note:
                note.transcript = transcript
                note.content = transcript
    except Exception:
        logger.exception("Background transcription failed for voice note %s", note_id)


@notes_bp.route("/voice/audio/<path:filename>")
def serve_voice_audio(filename: str):
    try:
        target = resolve_stored_file("voice_notes", filename)
        if not target.exists():
            return "Audio file not found", 404
        return send_file(target)
    except ValueError:
        return "Access denied", 403
