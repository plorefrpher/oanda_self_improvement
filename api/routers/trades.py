"""Trade and performance API routes."""
from __future__ import annotations

import os
import sys
from datetime import datetime, timezone, timedelta
from typing import Optional

from fastapi import APIRouter, Query

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

from db import get_session
from db.models import Trade, Strategy, Performance
from mcp_servers.database_server import get_performance_metrics

router = APIRouter(prefix="/api", tags=["trades"])


@router.get("/trades")
async def list_trades(
    pair: Optional[str] = None,
    strategy_id: Optional[int] = None,
    status: Optional[str] = None,
    direction: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    limit: int = Query(default=100, le=1000),
):
    """List trades with optional filters."""
    session = get_session()
    try:
        q = session.query(Trade, Strategy.name.label("strategy_name")).outerjoin(
            Strategy, Trade.strategy_id == Strategy.id
        )

        if pair:
            q = q.filter(Trade.pair == pair)
        if strategy_id is not None:
            q = q.filter(Trade.strategy_id == strategy_id)
        if status:
            q = q.filter(Trade.status == status)
        if direction:
            q = q.filter(Trade.direction == direction)
        if start_date:
            q = q.filter(Trade.timestamp >= datetime.fromisoformat(start_date))
        if end_date:
            q = q.filter(Trade.timestamp <= datetime.fromisoformat(end_date))

        rows = q.order_by(Trade.timestamp.desc()).limit(limit).all()

        return [
            {
                "id": t.id,
                "timestamp": t.timestamp.isoformat() if t.timestamp else None,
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
                "strategy_name": sname,
                "regime": t.regime,
                "mfe": t.mfe,
                "mae": t.mae,
                "status": t.status,
                "oanda_trade_id": t.oanda_trade_id,
                "closed_at": t.closed_at.isoformat() if t.closed_at else None,
            }
            for t, sname in rows
        ]
    finally:
        session.close()


@router.get("/trades/today")
async def trades_today():
    """Shortcut: return today's trades."""
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    session = get_session()
    try:
        rows = (
            session.query(Trade, Strategy.name.label("strategy_name"))
            .outerjoin(Strategy, Trade.strategy_id == Strategy.id)
            .filter(Trade.timestamp >= today)
            .order_by(Trade.timestamp.desc())
            .all()
        )

        return [
            {
                "id": t.id,
                "timestamp": t.timestamp.isoformat() if t.timestamp else None,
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
                "strategy_name": sname,
                "regime": t.regime,
                "mfe": t.mfe,
                "mae": t.mae,
                "status": t.status,
                "oanda_trade_id": t.oanda_trade_id,
                "closed_at": t.closed_at.isoformat() if t.closed_at else None,
            }
            for t, sname in rows
        ]
    finally:
        session.close()


@router.get("/performance/daily")
async def performance_daily(
    strategy_id: Optional[int] = None,
    days: int = Query(default=30, le=365),
):
    """Return daily performance records."""
    session = get_session()
    try:
        q = session.query(Performance)
        if strategy_id is not None:
            q = q.filter(Performance.strategy_id == strategy_id)

        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        q = q.filter(Performance.date >= cutoff)

        rows = q.order_by(Performance.date.desc()).all()

        return [
            {
                "id": r.id,
                "date": r.date.isoformat() if r.date else None,
                "strategy_id": r.strategy_id,
                "pair": r.pair,
                "trades_count": r.trades_count,
                "wins": r.wins,
                "losses": r.losses,
                "gross_pnl": r.gross_pnl,
                "net_pnl": r.net_pnl,
                "sharpe_ratio": r.sharpe_ratio,
                "profit_factor": r.profit_factor,
                "max_drawdown": r.max_drawdown,
                "win_rate": r.win_rate,
                "avg_win": r.avg_win,
                "avg_loss": r.avg_loss,
                "expectancy": r.expectancy,
            }
            for r in rows
        ]
    finally:
        session.close()


@router.get("/performance/summary")
async def performance_summary(
    period: str = "all",
    pair: Optional[str] = None,
    strategy_id: Optional[int] = None,
):
    """Return aggregated performance metrics."""
    result = await get_performance_metrics(
        period=period, pair=pair, strategy_id=strategy_id
    )
    return result
