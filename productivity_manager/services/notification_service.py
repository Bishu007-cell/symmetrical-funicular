"""In-app notification history and deduplication service."""

from __future__ import annotations

import logging
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database.models import NotificationHistory

logger = logging.getLogger(__name__)


def create_notification(
    session: Session,
    title: str,
    message: str = "",
    level: str = "info",
    reminder_id: int | None = None,
    triggered_key: str | None = None,
) -> NotificationHistory | None:
    """Create a notification record, returning None if deduplicated by triggered_key."""
    if triggered_key:
        existing = (
            session.query(NotificationHistory)
            .filter(NotificationHistory.triggered_key == triggered_key)
            .first()
        )
        if existing:
            return None

    notif = NotificationHistory(
        reminder_id=reminder_id,
        title=title[:255],
        message=message,
        level=level,
        triggered_key=triggered_key,
    )
    session.add(notif)
    try:
        session.flush()
        return notif
    except IntegrityError:
        session.rollback()
        return None


def get_unread_notifications(session: Session, limit: int = 20) -> list[NotificationHistory]:
    """Return latest unread notifications."""
    return (
        session.query(NotificationHistory)
        .filter(NotificationHistory.is_read.is_(False))
        .order_by(NotificationHistory.created_at.desc())
        .limit(limit)
        .all()
    )


def mark_notification_read(session: Session, notification_id: int) -> bool:
    notif = session.get(NotificationHistory, notification_id)
    if not notif:
        return False
    notif.is_read = True
    return True


def mark_all_notifications_read(session: Session) -> int:
    count = (
        session.query(NotificationHistory)
        .filter(NotificationHistory.is_read.is_(False))
        .update({"is_read": True})
    )
    return int(count)
