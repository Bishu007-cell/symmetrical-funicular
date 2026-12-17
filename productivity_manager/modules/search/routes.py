"""Global Search and Activity History Timeline routes."""

from __future__ import annotations

from flask import Blueprint, flash, redirect, render_template, request, url_for

from database.database import db_session
from database.models import ActivityLog, Tag
from modules import parse_date
from services.productivity_service import log_activity
from services.search_service import global_search

search_bp = Blueprint("search", __name__)


@search_bp.route("/search")
def search_view():
    q = (request.args.get("q") or "").strip()
    category = request.args.get("category", "all")
    tag_name = request.args.get("tag", "").strip()
    status = request.args.get("status", "").strip()
    date_from = parse_date(request.args.get("date_from"))
    date_to = parse_date(request.args.get("date_to"))

    with db_session() as db:
        results = global_search(
            db,
            query=q,
            category=category,
            tag_name=tag_name,
            status=status,
            date_from=date_from,
            date_to=date_to,
        )
        tags = db.query(Tag).order_by(Tag.name.asc()).all()
        total_hits = sum(len(v) for v in results.values())

        return render_template(
            "search/index.html",
            results=results,
            total_hits=total_hits,
            tags=tags,
            q=q,
            category=category,
            selected_tag=tag_name,
            selected_status=status,
            date_from=date_from,
            date_to=date_to,
        )


@search_bp.route("/activity")
def activity_history():
    entity_filter = request.args.get("entity", "")
    with db_session() as db:
        q = db.query(ActivityLog)
        if entity_filter:
            q = q.filter(ActivityLog.entity_type == entity_filter)
        activities = q.order_by(ActivityLog.created_at.desc()).limit(100).all()
        entity_types = [
            row[0]
            for row in db.query(ActivityLog.entity_type)
            .distinct()
            .order_by(ActivityLog.entity_type.asc())
            .all()
        ]
        return render_template(
            "search/activity.html",
            activities=activities,
            entity_filter=entity_filter,
            entity_types=entity_types,
        )


@search_bp.route("/activity/manual", methods=["POST"])
def add_manual_activity():
    summary = (request.form.get("summary") or "").strip()
    details = (request.form.get("details") or "").strip()
    if summary:
        with db_session() as db:
            log_activity(db, "manual", "activity", summary, details=details or None)
        flash("Activity recorded.", "success")
    return redirect(url_for("search.activity_history"))
