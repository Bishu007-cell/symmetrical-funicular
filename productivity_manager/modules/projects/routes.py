"""Project Management and Milestones routes."""

from __future__ import annotations

from flask import Blueprint, flash, redirect, render_template, request, url_for

from database.database import db_session, utcnow
from database.models import (
    ActivityLog,
    Contact,
    Note,
    Project,
    ProjectMilestone,
    Task,
)
from modules import parse_date, parse_int
from services.productivity_service import log_activity, recalculate_project_progress

projects_bp = Blueprint("projects", __name__, url_prefix="/projects")

PROJECT_STATUSES = ["Planning", "Active", "On Hold", "Completed", "Archived"]
PROJECT_PRIORITIES = ["Critical", "High", "Medium", "Low"]


@projects_bp.route("/")
def list_projects():
    status_filter = request.args.get("status", "")
    with db_session() as db:
        q = db.query(Project)
        if status_filter:
            q = q.filter(Project.status == status_filter)
        projects = q.order_by(Project.deadline.asc().nullslast(), Project.created_at.desc()).all()
        return render_template(
            "projects/index.html",
            projects=projects,
            statuses=PROJECT_STATUSES,
            priorities=PROJECT_PRIORITIES,
            selected_status=status_filter,
        )


@projects_bp.route("/create", methods=["POST"])
def create_project():
    name = (request.form.get("name") or "").strip()
    if not name:
        flash("Project name is required.", "danger")
        return redirect(url_for("projects.list_projects"))

    with db_session() as db:
        proj = Project(
            name=name,
            description=request.form.get("description") or "",
            start_date=parse_date(request.form.get("start_date")),
            deadline=parse_date(request.form.get("deadline")),
            priority=request.form.get("priority", "Medium"),
            status=request.form.get("status", "Active"),
            color=request.form.get("color", "#4f46e5"),
        )
        db.add(proj)
        db.flush()
        log_activity(db, "created", "project", f"Created project: {name}", proj.id)
        pid = proj.id

    flash("Project created.", "success")
    return redirect(url_for("projects.detail_project", project_id=pid))


@projects_bp.route("/<int:project_id>", methods=["GET", "POST"])
def detail_project(project_id: int):
    with db_session() as db:
        project = db.get(Project, project_id)
        if not project:
            flash("Project not found.", "warning")
            return redirect(url_for("projects.list_projects"))

        if request.method == "POST":
            project.name = (request.form.get("name") or "").strip() or project.name
            project.description = request.form.get("description") or ""
            project.start_date = parse_date(request.form.get("start_date"))
            project.deadline = parse_date(request.form.get("deadline"))
            project.priority = request.form.get("priority", project.priority)
            project.status = request.form.get("status", project.status)
            project.color = request.form.get("color", project.color)
            contact_ids = [parse_int(cid) for cid in request.form.getlist("contact_ids")]
            valid_ids = [cid for cid in contact_ids if cid]
            project.contacts = db.query(Contact).filter(Contact.id.in_(valid_ids)).all() if valid_ids else []
            recalculate_project_progress(db, project.id)
            log_activity(db, "updated", "project", f"Updated project: {project.name}", project.id)
            flash("Project updated.", "success")
            return redirect(url_for("projects.detail_project", project_id=project.id))

        tasks = db.query(Task).filter(Task.project_id == project.id).order_by(Task.due_date.asc().nullslast()).all()
        notes = db.query(Note).filter(Note.project_id == project.id, Note.is_trashed.is_(False)).all()
        all_contacts = db.query(Contact).order_by(Contact.name.asc()).all()
        activities = (
            db.query(ActivityLog)
            .filter(ActivityLog.entity_type == "project", ActivityLog.entity_id == project.id)
            .order_by(ActivityLog.created_at.desc())
            .limit(15)
            .all()
        )
        return render_template(
            "projects/detail.html",
            project=project,
            tasks=tasks,
            notes=notes,
            all_contacts=all_contacts,
            activities=activities,
            statuses=PROJECT_STATUSES,
            priorities=PROJECT_PRIORITIES,
        )


@projects_bp.route("/<int:project_id>/milestones/add", methods=["POST"])
def add_milestone(project_id: int):
    title = (request.form.get("title") or "").strip()
    if title:
        with db_session() as db:
            project = db.get(Project, project_id)
            if project:
                db.add(
                    ProjectMilestone(
                        project_id=project.id,
                        title=title,
                        description=request.form.get("description") or "",
                        due_date=parse_date(request.form.get("due_date")),
                    )
                )
                db.flush()
                recalculate_project_progress(db, project.id)
    return redirect(url_for("projects.detail_project", project_id=project_id))


@projects_bp.route("/milestones/<int:milestone_id>/toggle", methods=["POST"])
def toggle_milestone(milestone_id: int):
    with db_session() as db:
        m = db.get(ProjectMilestone, milestone_id)
        if not m:
            return redirect(url_for("projects.list_projects"))
        m.is_completed = not m.is_completed
        m.completed_at = utcnow() if m.is_completed else None
        pid = m.project_id
        recalculate_project_progress(db, pid)
    return redirect(url_for("projects.detail_project", project_id=pid))


@projects_bp.route("/<int:project_id>/delete", methods=["POST"])
def delete_project(project_id: int):
    with db_session() as db:
        project = db.get(Project, project_id)
        if project:
            log_activity(db, "deleted", "project", f"Deleted project: {project.name}", project.id)
            db.delete(project)
    flash("Project deleted.", "info")
    return redirect(url_for("projects.list_projects"))
