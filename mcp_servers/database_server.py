"""Database query MCP server.

Provides tools for trade journaling, querying trade history,
performance metrics aggregation, and daily reporting via SQLAlchemy.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, date, timezone, timedelta
from typing import Any

import structlog
from sqlalchemy import func, and_, cast, Date

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from log_setup import get_logger
from db import get_session, init_db
from db.models import Trade, Strategy, Performance

log: structlog.stdlib.BoundLogger = get_logger("database_server")

# Ensure tables exist
init_db()

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _trade_to_dict(t: Trade) -> dict[str, Any]:
    """Serialise a Trade ORM object to a plain dict."""
    return {
        "id": t.id,
        "timestamp": str(t.timestamp) if t.timestamp else None,
        "pair": t.pair,
        "direction": t.direction,
        "entry_price": t.entry_price,
        "exit_price": t.exit_price,
        "stop_loss": t.stop_loss,
        "take_profit": t.take_profit,
        "units": t.units,
        "pnl": t.pnl,
        "spread_at_entry": t.spread_at_entry,
        "strategy_id": t.strategy_id,
        "regime": t.regime,
        "mfe": t.mfe,
        "mae": t.mae,
        "status": t.status,
        "oanda_trade_id": t.oanda_trade_id,
        "closed_at": str(t.closed_at) if t.closed_at else None,
    }


def _performance_to_dict(p: Performance) -> dict[str, Any]:
    """Serialise a Performance ORM object to a plain dict."""
    return {
        "id": p.id,
        "date": str(p.date) if p.date else None,
        "strategy_id": p.strategy_id,
        "pair": p.pair,
        "trades_count": p.trades_count,
        "wins": p.wins,
        "losses": p.losses,
        "gross_pnl": p.gross_pnl,
        "net_pnl": p.net_pnl,
        "sharpe_ratio": p.sharpe_ratio,
        "profit_factor": p.profit_factor,
        "max_drawdown": p.max_drawdown,
        "win_rate": p.win_rate,
        "avg_win": p.avg_win,
        "avg_loss": p.avg_loss,
        "expectancy": p.expectancy,
    }


# ---------------------------------------------------------------------------
# Tool handlers
# ---------------------------------------------------------------------------


async def log_trade(trade_data: dict[str, Any]) -> dict[str, Any]:
    """Insert a trade journal entry into the database.

    Args:
        trade_data: Dict with trade fields. Required: pair, direction, entry_price.
            Optional: exit_price, stop_loss, take_profit, units, pnl,
            spread_at_entry, strategy_id, regime, mfe, mae, status,
            oanda_trade_id, timestamp, closed_at.

    Returns:
        Dict with the new trade ID and status.
    """
    required = ["pair", "direction", "entry_price"]
    missing = [f for f in required if f not in trade_data]
    if missing:
        return {"error": f"Missing required fields: {missing}"}

    session = get_session()
    try:
        trade = Trade(
            pair=trade_data["pair"],
            direction=trade_data["direction"],
            entry_price=float(trade_data["entry_price"]),
            exit_price=float(trade_data["exit_price"]) if trade_data.get("exit_price") else None,
            stop_loss=float(trade_data["stop_loss"]) if trade_data.get("stop_loss") else None,
            take_profit=float(trade_data["take_profit"]) if trade_data.get("take_profit") else None,
            units=float(trade_data["units"]) if trade_data.get("units") else None,
            pnl=float(trade_data["pnl"]) if trade_data.get("pnl") else None,
            spread_at_entry=float(trade_data["spread_at_entry"]) if trade_data.get("spread_at_entry") else None,
            strategy_id=int(trade_data["strategy_id"]) if trade_data.get("strategy_id") else None,
            regime=trade_data.get("regime"),
            mfe=float(trade_data["mfe"]) if trade_data.get("mfe") else None,
            mae=float(trade_data["mae"]) if trade_data.get("mae") else None,
            status=trade_data.get("status", "open"),
            oanda_trade_id=trade_data.get("oanda_trade_id"),
        )

        if trade_data.get("timestamp"):
            dt = datetime.fromisoformat(trade_data["timestamp"])
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            trade.timestamp = dt
        if trade_data.get("closed_at"):
            dt = datetime.fromisoformat(trade_data["closed_at"])
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            trade.closed_at = dt

        session.add(trade)
        session.commit()
        trade_id = trade.id
    except Exception as exc:
        session.rollback()
        log.error("database.log_trade.failed", error=str(exc))
        return {"error": str(exc)}
    finally:
        session.close()

    log.info("database.log_trade.ok", trade_id=trade_id, pair=trade_data["pair"])
    return {"status": "created", "trade_id": trade_id}


async def query_trades(filters: dict[str, Any] | None = None) -> dict[str, Any]:
    """Query trade history with optional filters.

    Args:
        filters: Optional dict with filter keys:
            - pair (str): Filter by currency pair.
            - strategy_id (int): Filter by strategy.
            - status (str): "open", "closed", or "cancelled".
            - start_date (str): ISO date, trades on or after.
            - end_date (str): ISO date, trades on or before.
            - direction (str): "long" or "short".
            - limit (int): Max rows (default 100).

    Returns:
        Dict with trades list and count.
    """
    filters = filters or {}
    session = get_session()

    try:
        query = session.query(Trade)

        if filters.get("pair"):
            query = query.filter(Trade.pair == filters["pair"])
        if filters.get("strategy_id"):
            query = query.filter(Trade.strategy_id == int(filters["strategy_id"]))
        if filters.get("status"):
            query = query.filter(Trade.status == filters["status"])
        if filters.get("direction"):
            query = query.filter(Trade.direction == filters["direction"])
        if filters.get("start_date"):
            start = datetime.fromisoformat(filters["start_date"])
            if start.tzinfo is None:
                start = start.replace(tzinfo=timezone.utc)
            query = query.filter(Trade.timestamp >= start)
        if filters.get("end_date"):
            end = datetime.fromisoformat(filters["end_date"])
            if end.tzinfo is None:
                end = end.replace(tzinfo=timezone.utc)
            # If parsed as midnight (start of day), set to end of day so same-day queries are inclusive
            if end.hour == 0 and end.minute == 0 and end.second == 0:
                end = end.replace(hour=23, minute=59, second=59)
            query = query.filter(Trade.timestamp <= end)

        limit = int(filters.get("limit", 100))
        query = query.order_by(Trade.timestamp.desc()).limit(limit)

        trades = query.all()
        result = [_trade_to_dict(t) for t in trades]
    finally:
        session.close()

    log.info("database.query_trades.ok", count=len(result), filters=filters)
    return {"trades": result, "count": len(result)}


async def get_performance_metrics(
    period: str = "all",
    pair: str | None = None,
    strategy_id: int | None = None,
) -> dict[str, Any]:
    """Get aggregated performance metrics.

    Args:
        period: "day", "week", "month", "all" (default).
        pair: Optional pair filter.
        strategy_id: Optional strategy filter.

    Returns:
        Dict with aggregated stats computed from closed trades.
    """
    session = get_session()

    try:
        query = session.query(Trade).filter(Trade.status == "closed")

        if pair:
            query = query.filter(Trade.pair == pair)
        if strategy_id:
            query = query.filter(Trade.strategy_id == strategy_id)

        # Date filtering
        now = datetime.now(timezone.utc)
        if period == "day":
            cutoff = now - timedelta(days=1)
            query = query.filter(Trade.closed_at >= cutoff)
        elif period == "week":
            cutoff = now - timedelta(weeks=1)
            query = query.filter(Trade.closed_at >= cutoff)
        elif period == "month":
            cutoff = now - timedelta(days=30)
            query = query.filter(Trade.closed_at >= cutoff)

        trades = query.order_by(Trade.timestamp).all()

        if not trades:
            return {
                "period": period,
                "pair": pair,
                "strategy_id": strategy_id,
                "total_trades": 0,
                "message": "No closed trades found for the given filters",
            }

        pnls = [t.pnl for t in trades if t.pnl is not None]
        wins = [p for p in pnls if p > 0]
        losses = [p for p in pnls if p < 0]

        gross_profit = sum(wins) if wins else 0.0
        gross_loss = abs(sum(losses)) if losses else 0.0
        profit_factor = gross_profit / gross_loss if gross_loss > 0 else 9999.99
        win_rate = len(wins) / (len(wins) + len(losses)) if (len(wins) + len(losses)) > 0 else 0.0
        avg_win = sum(wins) / len(wins) if wins else 0.0
        avg_loss = sum(losses) / len(losses) if losses else 0.0
        expectancy = win_rate * avg_win + (1 - win_rate) * avg_loss

        # Max drawdown from sequential P&L
        import numpy as np

        cumulative = np.cumsum(pnls)
        running_max = np.maximum.accumulate(cumulative)
        drawdowns = running_max - cumulative
        max_dd = float(np.max(drawdowns)) if len(drawdowns) > 0 else 0.0

        metrics = {
            "period": period,
            "pair": pair,
            "strategy_id": strategy_id,
            "total_trades": len(pnls),
            "wins": len(wins),
            "losses": len(losses),
            "win_rate": round(win_rate, 4),
            "gross_pnl": round(sum(pnls), 5),
            "profit_factor": round(profit_factor, 4),
            "max_drawdown": round(max_dd, 5),
            "avg_win": round(avg_win, 5),
            "avg_loss": round(avg_loss, 5),
            "expectancy": round(expectancy, 5),
        }

    finally:
        session.close()

    log.info("database.get_performance_metrics.ok", period=period, trades=len(pnls))
    return metrics


async def get_daily_report(report_date: str | None = None) -> dict[str, Any]:
    """Generate a full daily report for a given date.

    Args:
        report_date: ISO date string (default: today UTC).

    Returns:
        Dict with trade summary, P&L, and per-strategy breakdown.
    """
    if report_date:
        dt = datetime.fromisoformat(report_date)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        target_date = dt.date()
    else:
        target_date = datetime.now(timezone.utc).date()

    day_start = datetime.combine(target_date, datetime.min.time(), tzinfo=timezone.utc)
    day_end = datetime.combine(target_date, datetime.max.time(), tzinfo=timezone.utc)

    session = get_session()
    try:
        # All trades opened or closed today
        opened = (
            session.query(Trade)
            .filter(Trade.timestamp >= day_start, Trade.timestamp <= day_end)
            .all()
        )
        closed = (
            session.query(Trade)
            .filter(Trade.closed_at >= day_start, Trade.closed_at <= day_end)
            .all()
        )

        # Still open
        still_open = (
            session.query(Trade).filter(Trade.status == "open").all()
        )

        # Per-strategy breakdown
        strategy_ids = set()
        for t in opened + closed:
            if t.strategy_id:
                strategy_ids.add(t.strategy_id)

        strategy_breakdown: list[dict[str, Any]] = []
        for sid in strategy_ids:
            strat = session.query(Strategy).filter(Strategy.id == sid).first()
            strat_closed = [t for t in closed if t.strategy_id == sid]
            strat_pnl = sum(t.pnl for t in strat_closed if t.pnl is not None)
            strategy_breakdown.append(
                {
                    "strategy_id": sid,
                    "strategy_name": strat.name if strat else "Unknown",
                    "trades_closed": len(strat_closed),
                    "pnl": round(strat_pnl, 5),
                }
            )

        total_pnl = sum(t.pnl for t in closed if t.pnl is not None)
        wins = [t for t in closed if t.pnl is not None and t.pnl > 0]
        losses = [t for t in closed if t.pnl is not None and t.pnl < 0]

        report = {
            "date": str(target_date),
            "trades_opened": len(opened),
            "trades_closed": len(closed),
            "trades_still_open": len(still_open),
            "total_pnl": round(total_pnl, 5),
            "wins": len(wins),
            "losses": len(losses),
            "win_rate": round(len(wins) / (len(wins) + len(losses)), 4) if (len(wins) + len(losses)) > 0 else 0.0,
            "strategy_breakdown": strategy_breakdown,
            "open_positions": [
                {
                    "id": t.id,
                    "pair": t.pair,
                    "direction": t.direction,
                    "entry_price": t.entry_price,
                    "oanda_trade_id": t.oanda_trade_id,
                }
                for t in still_open
            ],
        }

    finally:
        session.close()

    log.info("database.get_daily_report.ok", date=str(target_date), pnl=report["total_pnl"])
    return report


async def update_trade(
    trade_id: int,
    updates: dict[str, Any],
) -> dict[str, Any]:
    """Update an existing trade record.

    Args:
        trade_id: Database trade ID.
        updates: Dict of fields to update. Allowed fields:
            exit_price, stop_loss, take_profit, pnl, status,
            mfe, mae, regime, closed_at, oanda_trade_id.

    Returns:
        Dict with updated trade data or error.
    """
    ALLOWED_FIELDS = {
        "exit_price", "stop_loss", "take_profit", "pnl", "status",
        "mfe", "mae", "regime", "closed_at", "oanda_trade_id",
        "spread_at_entry", "units",
    }

    invalid_fields = set(updates.keys()) - ALLOWED_FIELDS
    if invalid_fields:
        return {"error": f"Cannot update fields: {invalid_fields}. Allowed: {ALLOWED_FIELDS}"}

    session = get_session()
    try:
        trade = session.query(Trade).filter(Trade.id == trade_id).first()
        if not trade:
            return {"error": f"Trade {trade_id} not found"}

        for field, value in updates.items():
            if field == "closed_at" and isinstance(value, str):
                value = datetime.fromisoformat(value)
                if value.tzinfo is None:
                    value = value.replace(tzinfo=timezone.utc)
            if field in ("exit_price", "stop_loss", "take_profit", "pnl", "mfe", "mae", "spread_at_entry", "units"):
                value = float(value) if value is not None else None
            setattr(trade, field, value)

        session.commit()
        result = _trade_to_dict(trade)
    except Exception as exc:
        session.rollback()
        log.error("database.update_trade.failed", trade_id=trade_id, error=str(exc))
        return {"error": str(exc)}
    finally:
        session.close()

    log.info("database.update_trade.ok", trade_id=trade_id, fields=list(updates.keys()))
    return {"status": "updated", "trade": result}


# ---------------------------------------------------------------------------
# Tool definitions
# ---------------------------------------------------------------------------

TOOLS: list[dict[str, Any]] = [
    {
        "name": "log_trade",
        "description": "Insert a trade journal entry. Requires pair, direction, and entry_price.",
        "parameters": {
            "type": "object",
            "properties": {
                "trade_data": {
                    "type": "object",
                    "description": (
                        "Trade fields: pair, direction, entry_price (required); "
                        "exit_price, stop_loss, take_profit, units, pnl, "
                        "strategy_id, regime, status, oanda_trade_id (optional)"
                    ),
                },
            },
            "required": ["trade_data"],
        },
        "handler": log_trade,
    },
    {
        "name": "query_trades",
        "description": (
            "Query trade history with filters: pair, strategy_id, status, "
            "start_date, end_date, direction, limit."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "filters": {
                    "type": "object",
                    "description": "Filter criteria dict",
                },
            },
        },
        "handler": query_trades,
    },
    {
        "name": "get_performance_metrics",
        "description": (
            "Aggregated performance: win rate, PF, Sharpe, drawdown. "
            "Filter by period (day/week/month/all), pair, strategy_id."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "period": {
                    "type": "string",
                    "description": "Time period: day, week, month, or all",
                    "default": "all",
                    "enum": ["day", "week", "month", "all"],
                },
                "pair": {
                    "type": "string",
                    "description": "Currency pair filter",
                },
                "strategy_id": {
                    "type": "integer",
                    "description": "Strategy ID filter",
                },
            },
        },
        "handler": get_performance_metrics,
    },
    {
        "name": "get_daily_report",
        "description": "Generate a full daily report: trades opened/closed, P&L, per-strategy breakdown.",
        "parameters": {
            "type": "object",
            "properties": {
                "report_date": {
                    "type": "string",
                    "description": "ISO date string (default: today UTC)",
                },
            },
        },
        "handler": get_daily_report,
    },
    {
        "name": "update_trade",
        "description": (
            "Update fields on an existing trade record: exit_price, pnl, "
            "stop_loss, take_profit, status, mfe, mae, closed_at, etc."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "trade_id": {
                    "type": "integer",
                    "description": "Database trade ID",
                },
                "updates": {
                    "type": "object",
                    "description": "Dict of field: value pairs to update",
                },
            },
            "required": ["trade_id", "updates"],
        },
        "handler": update_trade,
    },
]


def create_server() -> dict[str, Any]:
    """Return the server configuration dict."""
    return {
        "name": "database_server",
        "description": "SQLAlchemy-backed trade journaling, querying, and performance reporting.",
        "tools": TOOLS,
    }
