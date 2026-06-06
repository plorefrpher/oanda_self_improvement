"""GUI notification MCP server.

Same interface as telegram_server.py — drop-in replacement that writes to the
notifications DB table and broadcasts via WebSocket instead of Telegram.
"""
from __future__ import annotations

import os
import re
import sys
from datetime import datetime, timezone
from typing import Any

import structlog

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from log_setup import get_logger
from db import get_session, init_db
from db.models import Notification

log: structlog.stdlib.BoundLogger = get_logger("gui_server")

init_db()

# ── Helpers ──────────────────────────────────────────────────────────────────

_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _strip_html(text: str) -> str:
    """Strip HTML tags for plain-text title extraction."""
    return _HTML_TAG_RE.sub("", text).strip()


def _extract_title(text: str, max_len: int = 80) -> str:
    """Extract a short title from the message body."""
    plain = _strip_html(text)
    first_line = plain.split("\n")[0].strip()
    if len(first_line) > max_len:
        return first_line[:max_len] + "..."
    return first_line


def _guess_category(text: str) -> str:
    """Guess notification category from message content."""
    lower = text.lower()
    if any(w in lower for w in ("health", "connectivity", "stuck", "margin level")):
        return "health_alert"
    if any(w in lower for w in ("drawdown", "exposure", "risk")):
        return "risk_warning"
    if any(w in lower for w in ("daily", "summary", "report", "portfolio status")):
        return "daily_summary"
    if any(w in lower for w in ("research", "discover", "candidate")):
        return "research_discovery"
    if any(w in lower for w in ("promot",)):
        return "strategy_promoted"
    if any(w in lower for w in ("retir",)):
        return "strategy_retired"
    if any(w in lower for w in ("trade", "signal", "order")):
        return "trade_signal"
    if any(w in lower for w in ("approv",)):
        return "approval_needed"
    return "general"


# ── Tool handlers (same interface as telegram_server) ────────────────────────


async def send_message(
    text: str,
    parse_mode: str = "HTML",
) -> dict[str, Any]:
    """Send a message to the GUI notification system.

    Args:
        text: Message body (HTML or plain text).
        parse_mode: Ignored (kept for API compatibility with telegram_server).

    Returns:
        Dict with notification_id and status.
    """
    title = _extract_title(text)
    category = _guess_category(text)

    session = get_session()
    try:
        notif = Notification(
            title=title,
            body=text,
            priority="normal",
            category=category,
        )
        session.add(notif)
        session.commit()
        notif_id = notif.id
    except Exception as exc:
        session.rollback()
        log.error("gui.send_message.failed", error=str(exc))
        return {"error": str(exc)}
    finally:
        session.close()

    log.info("gui.send_message.ok", notification_id=notif_id, category=category)
    return {"status": "sent", "notification_id": notif_id}


async def send_alert(
    text: str,
    priority: str = "normal",
) -> dict[str, Any]:
    """Send a priority-tagged alert to the GUI.

    Priority levels mirror telegram_server:
        - "high": Critical alert (shown as urgent toast)
        - "normal": Standard notification
        - "silent": Low-priority, no sound

    Args:
        text: Alert message text.
        priority: "high", "normal", or "silent".

    Returns:
        Dict with notification_id and status.
    """
    if priority not in ("high", "normal", "silent"):
        priority = "normal"

    title = _extract_title(text)
    category = _guess_category(text)

    session = get_session()
    try:
        notif = Notification(
            title=title,
            body=text,
            priority=priority,
            category=category,
        )
        session.add(notif)
        session.commit()
        notif_id = notif.id
    except Exception as exc:
        session.rollback()
        log.error("gui.send_alert.failed", error=str(exc))
        return {"error": str(exc)}
    finally:
        session.close()

    log.info("gui.send_alert.ok", notification_id=notif_id, priority=priority, category=category)
    return {"status": "sent", "notification_id": notif_id, "priority": priority}


async def get_updates(
    offset: int | None = None,
) -> dict[str, Any]:
    """Poll for recent notifications (compatibility with telegram_server).

    Args:
        offset: Return notifications with id > offset.

    Returns:
        Dict with list of recent notifications.
    """
    session = get_session()
    try:
        query = session.query(Notification).order_by(Notification.id.desc())
        if offset is not None:
            query = query.filter(Notification.id > offset)
        notifs = query.limit(20).all()

        parsed = [
            {
                "update_id": n.id,
                "message": {
                    "message_id": n.id,
                    "date": n.created_at.isoformat() if n.created_at else "",
                    "text": _strip_html(n.body),
                    "category": n.category,
                    "priority": n.priority,
                },
            }
            for n in notifs
        ]
    finally:
        session.close()

    return {"updates": parsed, "count": len(parsed)}


# ── Tool definitions ─────────────────────────────────────────────────────────

TOOLS: list[dict[str, Any]] = [
    {
        "name": "send_message",
        "description": "Send a message to the GUI notification system.",
        "parameters": {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "Message body text",
                },
                "parse_mode": {
                    "type": "string",
                    "description": "Parse mode (ignored, kept for compatibility)",
                    "default": "HTML",
                },
            },
            "required": ["text"],
        },
        "handler": send_message,
    },
    {
        "name": "send_alert",
        "description": "Send a priority alert to the GUI. high = urgent toast, normal = standard, silent = no sound.",
        "parameters": {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "Alert message text",
                },
                "priority": {
                    "type": "string",
                    "description": "Priority level: high, normal, or silent",
                    "default": "normal",
                    "enum": ["high", "normal", "silent"],
                },
            },
            "required": ["text"],
        },
        "handler": send_alert,
    },
    {
        "name": "get_updates",
        "description": "Poll for recent GUI notifications.",
        "parameters": {
            "type": "object",
            "properties": {
                "offset": {
                    "type": "integer",
                    "description": "Return notifications with id > offset",
                },
            },
        },
        "handler": get_updates,
    },
]


def create_server() -> dict[str, Any]:
    """Return the server configuration dict."""
    return {
        "name": "gui_server",
        "description": "GUI notification tools — drop-in replacement for telegram_server.",
        "tools": TOOLS,
    }
