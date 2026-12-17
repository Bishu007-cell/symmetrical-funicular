"""Shared utilities for Flask blueprints (CSRF, tag syncing, markdown rendering, parsing)."""

from __future__ import annotations

import secrets
from datetime import date, datetime, time
from typing import Iterable

import bleach
import markdown as md_lib
from flask import abort, request, session as flask_session
from sqlalchemy.orm import Session

from database.models import Tag

ALLOWED_HTML_TAGS = list(bleach.sanitizer.ALLOWED_TAGS) + [
    "p", "pre", "code", "h1", "h2", "h3", "h4", "h5", "h6",
    "br", "hr", "table", "thead", "tbody", "tr", "th", "td",
    "blockquote", "ul", "ol", "li", "del", "input",
]
ALLOWED_HTML_ATTRS = {
    **bleach.sanitizer.ALLOWED_ATTRIBUTES,
    "input": ["type", "checked", "disabled"],
    "a": ["href", "title", "target", "rel"],
}


def get_csrf_token() -> str:
    """Return or generate a per-session CSRF token."""
    token = flask_session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        flask_session["_csrf_token"] = token
    return token


def validate_csrf() -> None:
    """Validate CSRF token on state-changing requests (skipped only in unit tests if disabled)."""
    if request.method in ("GET", "HEAD", "OPTIONS", "TRACE"):
        return
    from flask import current_app

    if current_app.config.get("WTF_CSRF_ENABLED") is False or current_app.config.get("TESTING"):
        return
    expected = flask_session.get("_csrf_token")
    provided = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token")
    if not expected or not provided or not secrets.compare_digest(expected, provided):
        abort(403, description="Invalid or missing CSRF token.")


def render_markdown_safe(text: str | None) -> str:
    """Render Markdown to sanitized HTML."""
    if not text:
        return ""
    raw_html = md_lib.markdown(
        text,
        extensions=["fenced_code", "tables", "nl2br", "sane_lists"],
    )
    return bleach.clean(
        raw_html,
        tags=ALLOWED_HTML_TAGS,
        attributes=ALLOWED_HTML_ATTRS,
        strip=True,
    )


def sync_tags(db: Session, tag_string: str | Iterable[str] | None) -> list[Tag]:
    """Parse comma-separated tags and return existing or newly created Tag objects."""
    if not tag_string:
        return []
    if isinstance(tag_string, str):
        names = [t.strip().lower() for t in tag_string.split(",") if t.strip()]
    else:
        names = [str(t).strip().lower() for t in tag_string if str(t).strip()]

    unique_names = list(dict.fromkeys(names))
    result: list[Tag] = []
    for name in unique_names:
        tag = db.query(Tag).filter(Tag.name == name).first()
        if tag is None:
            tag = Tag(name=name)
            db.add(tag)
            db.flush()
        result.append(tag)
    return result


def parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d").date()
    except ValueError:
        return None


def parse_time(value: str | None) -> time | None:
    if not value:
        return None
    for fmt in ("%H:%M", "%H:%M:%S"):
        try:
            return datetime.strptime(value.strip(), fmt).time()
        except ValueError:
            continue
    return None


def parse_int(value: str | int | None, default: int | None = None) -> int | None:
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (ValueError, TypeError):
        return default
