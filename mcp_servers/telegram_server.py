"""Telegram messaging MCP server.

Provides tools for sending messages, alerts, and polling for updates.
Uses python-telegram-bot's Bot class directly (no Application framework).
"""
from __future__ import annotations

import os
import sys
from typing import Any

import structlog
from telegram import Bot, constants

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from log_setup import get_logger

log: structlog.stdlib.BoundLogger = get_logger("telegram_server")

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

_PRIORITY_MAP = {
    "high": {"disable_notification": False, "prefix": "\U0001f6a8 "},     # siren
    "normal": {"disable_notification": False, "prefix": ""},
    "silent": {"disable_notification": True, "prefix": "\U0001f514 "},     # bell
}


def _get_bot() -> Bot:
    """Return an authenticated Telegram Bot instance."""
    token = os.environ.get("BOT_API", "")
    if not token:
        raise RuntimeError("BOT_API environment variable must be set")
    return Bot(token=token)


def _get_chat_id() -> str | None:
    """Return the target chat ID from the environment, or None if not set."""
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "")
    if not chat_id:
        log.warning("telegram_no_chat_id",
                    msg="TELEGRAM_CHAT_ID not set. Send /start to the bot to get your chat ID.")
        return None
    return chat_id


# ---------------------------------------------------------------------------
# Tool handlers
# ---------------------------------------------------------------------------


async def send_message(
    text: str,
    parse_mode: str = "HTML",
) -> dict[str, Any]:
    """Send a message to the configured Telegram chat.

    Args:
        text: Message body. Supports HTML or Markdown based on parse_mode.
        parse_mode: "HTML" (default) or "Markdown".

    Returns:
        Dict with message_id and status, or error.
    """
    bot = _get_bot()
    chat_id = _get_chat_id()

    if not chat_id:
        log.warning("telegram.send_message.skipped", reason="no_chat_id")
        return {"status": "skipped", "reason": "TELEGRAM_CHAT_ID not set"}

    # Validate parse_mode
    if parse_mode not in ("HTML", "Markdown", "MarkdownV2"):
        parse_mode = "HTML"

    try:
        message = await bot.send_message(
            chat_id=chat_id,
            text=text,
            parse_mode=parse_mode,
        )
    except Exception as exc:
        log.error("telegram.send_message.failed", error=str(exc))
        return {"error": str(exc)}

    log.info(
        "telegram.send_message.ok",
        message_id=message.message_id,
        chat_id=chat_id,
    )
    return {
        "status": "sent",
        "message_id": message.message_id,
        "chat_id": chat_id,
    }


async def send_alert(
    text: str,
    priority: str = "normal",
) -> dict[str, Any]:
    """Send a priority-tagged alert to the Telegram chat.

    Priority levels:
        - "high": Sends with notification and siren prefix.
        - "normal": Standard notification.
        - "silent": Sends silently (no notification sound).

    Args:
        text: Alert message text.
        priority: "high", "normal", or "silent".

    Returns:
        Dict with message_id and status, or error.
    """
    bot = _get_bot()
    chat_id = _get_chat_id()

    if not chat_id:
        log.warning("telegram.send_alert.skipped", reason="no_chat_id")
        return {"status": "skipped", "reason": "TELEGRAM_CHAT_ID not set"}

    config = _PRIORITY_MAP.get(priority, _PRIORITY_MAP["normal"])
    prefixed_text = f"{config['prefix']}{text}"

    try:
        message = await bot.send_message(
            chat_id=chat_id,
            text=prefixed_text,
            parse_mode="HTML",
            disable_notification=config["disable_notification"],
        )
    except Exception as exc:
        log.error("telegram.send_alert.failed", priority=priority, error=str(exc))
        return {"error": str(exc)}

    log.info(
        "telegram.send_alert.ok",
        message_id=message.message_id,
        priority=priority,
        chat_id=chat_id,
    )
    return {
        "status": "sent",
        "message_id": message.message_id,
        "chat_id": chat_id,
        "priority": priority,
    }


async def get_updates(
    offset: int | None = None,
) -> dict[str, Any]:
    """Poll Telegram for incoming messages/updates.

    Useful for discovering the chat_id when first configuring the bot.

    Args:
        offset: Update offset to fetch only newer updates. Pass the
                last update_id + 1 to acknowledge previous updates.

    Returns:
        Dict with list of updates including chat_id, text, and sender info.
    """
    bot = _get_bot()

    kwargs: dict[str, Any] = {"timeout": 10}
    if offset is not None:
        kwargs["offset"] = offset

    try:
        updates = await bot.get_updates(**kwargs)
    except Exception as exc:
        log.error("telegram.get_updates.failed", error=str(exc))
        return {"error": str(exc)}

    parsed: list[dict[str, Any]] = []
    for update in updates:
        entry: dict[str, Any] = {"update_id": update.update_id}

        if update.message:
            msg = update.message
            entry["message"] = {
                "message_id": msg.message_id,
                "date": str(msg.date),
                "text": msg.text or "",
                "chat_id": msg.chat.id,
                "chat_type": msg.chat.type,
                "from_user": msg.from_user.username if msg.from_user else None,
                "from_id": msg.from_user.id if msg.from_user else None,
            }

        parsed.append(entry)

    log.info("telegram.get_updates.ok", count=len(parsed), offset=offset)
    return {"updates": parsed, "count": len(parsed)}


# ---------------------------------------------------------------------------
# Tool definitions
# ---------------------------------------------------------------------------

TOOLS: list[dict[str, Any]] = [
    {
        "name": "send_message",
        "description": "Send a message to the configured Telegram chat (supports HTML/Markdown).",
        "parameters": {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "Message body text",
                },
                "parse_mode": {
                    "type": "string",
                    "description": "Parse mode: HTML (default) or Markdown",
                    "default": "HTML",
                },
            },
            "required": ["text"],
        },
        "handler": send_message,
    },
    {
        "name": "send_alert",
        "description": (
            "Send a priority alert to Telegram. "
            "high = siren + notification, normal = standard, silent = no sound."
        ),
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
        "description": (
            "Poll Telegram for incoming messages/updates. "
            "Useful for finding the chat_id during initial setup."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "offset": {
                    "type": "integer",
                    "description": "Update offset (last update_id + 1 to skip old updates)",
                },
            },
        },
        "handler": get_updates,
    },
]


def create_server() -> dict[str, Any]:
    """Return the server configuration dict."""
    return {
        "name": "telegram_server",
        "description": "Telegram messaging tools for alerts, notifications, and polling.",
        "tools": TOOLS,
    }
