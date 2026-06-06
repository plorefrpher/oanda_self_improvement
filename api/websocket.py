"""WebSocket manager with background polling tasks."""
from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import datetime, timezone
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect
from starlette.websockets import WebSocketState

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


class ConnectionManager:
    """Manages active WebSocket connections and broadcasts."""

    def __init__(self):
        self.active: list[WebSocket] = []
        self._log_subscribers: dict[WebSocket, str] = {}

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self.active.append(ws)

    def disconnect(self, ws: WebSocket):
        if ws in self.active:
            self.active.remove(ws)
        self._log_subscribers.pop(ws, None)

    async def broadcast(self, event_type: str, data: Any):
        """Send typed JSON event to all connected clients."""
        message = json.dumps({"type": event_type, "data": data, "ts": datetime.now(timezone.utc).isoformat()})
        dead: list[WebSocket] = []
        for ws in self.active:
            try:
                if ws.client_state == WebSocketState.CONNECTED:
                    await ws.send_text(message)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)

    def subscribe_logs(self, ws: WebSocket, logfile: str):
        self._log_subscribers[ws] = logfile

    def unsubscribe_logs(self, ws: WebSocket):
        self._log_subscribers.pop(ws, None)

    @property
    def log_subscribers(self) -> dict[WebSocket, str]:
        return self._log_subscribers


manager = ConnectionManager()


async def handle_ws(ws: WebSocket):
    """Handle a single WebSocket connection lifecycle."""
    await manager.connect(ws)
    try:
        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            msg_type = msg.get("type", "")
            if msg_type == "subscribe_logs":
                logfile = msg.get("data", {}).get("file", "engine")
                manager.subscribe_logs(ws, logfile)
            elif msg_type == "unsubscribe_logs":
                manager.unsubscribe_logs(ws)
    except WebSocketDisconnect:
        manager.disconnect(ws)
    except Exception:
        manager.disconnect(ws)


async def poll_account_loop():
    """Background task: poll OANDA account/positions every 15 seconds."""
    from mcp_servers.oanda_server import get_account_summary, get_positions, get_open_trades

    while True:
        try:
            if manager.active:
                summary = await get_account_summary()
                if "error" not in summary:
                    balance = summary.get("balance", 0)
                    nav = summary.get("nav", 0)
                    summary["drawdown_pct"] = round(((balance - nav) / balance) * 100, 2) if balance > 0 else 0.0
                    await manager.broadcast("account_update", summary)

                positions = await get_positions()
                if "error" not in positions:
                    await manager.broadcast("positions_update", positions)

                trades = await get_open_trades()
                if "error" not in trades:
                    await manager.broadcast("trades_update", trades)
        except Exception:
            pass  # Don't crash the polling loop
        await asyncio.sleep(15)


async def poll_notifications_loop():
    """Background task: check for new notifications every 5 seconds."""
    from db import get_session
    from db.models import Notification

    last_id = 0
    # Initialize to current max
    try:
        session = get_session()
        from sqlalchemy import func
        result = session.query(func.max(Notification.id)).scalar()
        if result:
            last_id = result
        session.close()
    except Exception:
        pass

    while True:
        try:
            if manager.active:
                session = get_session()
                try:
                    new_notifs = (
                        session.query(Notification)
                        .filter(Notification.id > last_id)
                        .order_by(Notification.id)
                        .all()
                    )
                    for n in new_notifs:
                        await manager.broadcast("notification", {
                            "id": n.id,
                            "title": n.title,
                            "body": n.body,
                            "priority": n.priority,
                            "category": n.category,
                            "created_at": n.created_at.isoformat() if n.created_at else None,
                        })
                        last_id = n.id
                finally:
                    session.close()
        except Exception:
            pass
        await asyncio.sleep(5)


async def poll_approvals_loop():
    """Background task: check for new approval requests every 10 seconds."""
    from db import get_session
    from db.models import ApprovalRequest

    last_id = 0
    try:
        session = get_session()
        from sqlalchemy import func
        result = session.query(func.max(ApprovalRequest.id)).scalar()
        if result:
            last_id = result
        session.close()
    except Exception:
        pass

    while True:
        try:
            if manager.active:
                session = get_session()
                try:
                    new_approvals = (
                        session.query(ApprovalRequest)
                        .filter(ApprovalRequest.id > last_id)
                        .order_by(ApprovalRequest.id)
                        .all()
                    )
                    for a in new_approvals:
                        await manager.broadcast("approval_request", {
                            "id": a.id,
                            "action_type": a.action_type,
                            "strategy_id": a.strategy_id,
                            "from_stage": a.from_stage,
                            "to_stage": a.to_stage,
                            "status": a.status,
                            "created_at": a.created_at.isoformat() if a.created_at else None,
                        })
                        last_id = a.id
                finally:
                    session.close()
        except Exception:
            pass
        await asyncio.sleep(10)
