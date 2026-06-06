"""Notifications router — GUI notification management."""
from __future__ import annotations

import sys
import os

from fastapi import APIRouter, HTTPException

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))
from db import get_session
from db.models import Notification
from api.schemas import NotificationOut

router = APIRouter(prefix="/api/notifications", tags=["notifications"])


@router.get("", response_model=list[NotificationOut])
async def list_notifications(limit: int = 50, unread_only: bool = False):
    """Return notifications ordered by created_at desc."""
    session = get_session()
    try:
        query = session.query(Notification)
        if unread_only:
            query = query.filter(Notification.read == False)
        rows = query.order_by(Notification.created_at.desc()).limit(limit).all()
        return [
            NotificationOut(
                id=n.id,
                title=n.title,
                body=n.body,
                priority=n.priority or "normal",
                category=n.category,
                read=bool(n.read),
                created_at=n.created_at.isoformat() if n.created_at else None,
            )
            for n in rows
        ]
    finally:
        session.close()


@router.get("/unread/count")
async def unread_count():
    """Return count of unread notifications."""
    session = get_session()
    try:
        count = session.query(Notification).filter(Notification.read == False).count()
        return {"count": count}
    finally:
        session.close()


@router.post("/{notification_id}/read", response_model=NotificationOut)
async def mark_read(notification_id: int):
    """Mark a single notification as read."""
    session = get_session()
    try:
        notif = session.query(Notification).filter(Notification.id == notification_id).first()
        if not notif:
            raise HTTPException(status_code=404, detail="Notification not found")
        notif.read = True
        session.commit()
        session.refresh(notif)
        return NotificationOut(
            id=notif.id,
            title=notif.title,
            body=notif.body,
            priority=notif.priority or "normal",
            category=notif.category,
            read=bool(notif.read),
            created_at=notif.created_at.isoformat() if notif.created_at else None,
        )
    finally:
        session.close()


@router.post("/read-all")
async def mark_all_read():
    """Mark all unread notifications as read."""
    session = get_session()
    try:
        updated = (
            session.query(Notification)
            .filter(Notification.read == False)
            .update({Notification.read: True})
        )
        session.commit()
        return {"marked_read": updated}
    finally:
        session.close()
