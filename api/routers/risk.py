"""Risk metrics API routes."""
from __future__ import annotations

import os
import sys

from fastapi import APIRouter

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

from mcp_servers.oanda_server import get_account_summary, get_positions

PAUSE_FLAG = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
    ".trading_paused",
)

router = APIRouter(prefix="/api/risk", tags=["risk"])


@router.get("/metrics")
async def risk_metrics():
    """Compute current risk metrics from account and positions."""
    acct = await get_account_summary()
    pos = await get_positions()

    balance = float(acct.get("balance", 0))
    nav = float(acct.get("nav", 0))
    margin_used = float(acct.get("margin_used", 0))
    margin_available = float(acct.get("margin_available", 0))
    open_trade_count = int(acct.get("open_trade_count", 0))

    drawdown_pct = (1 - nav / balance) * 100 if balance > 0 else 0.0

    margin_total = margin_used + margin_available
    margin_utilization_pct = (
        (margin_used / margin_total) * 100 if margin_total > 0 else 0.0
    )

    positions_list = pos.get("positions", [])
    pair_exposures = []
    total_unrealised_pnl = 0.0
    for p in positions_list:
        unrealised = abs(float(p.get("unrealised_pnl", 0)))
        total_unrealised_pnl += float(p.get("unrealised_pnl", 0))
        pair_exposures.append(
            {
                "pair": p.get("instrument", ""),
                "exposure": unrealised,
                "long_units": p.get("long_units", 0),
                "short_units": p.get("short_units", 0),
            }
        )

    is_paused = os.path.exists(PAUSE_FLAG)

    return {
        "balance": balance,
        "nav": nav,
        "drawdown_pct": round(drawdown_pct, 4),
        "margin_used": margin_used,
        "margin_available": margin_available,
        "margin_utilization_pct": round(margin_utilization_pct, 4),
        "open_trade_count": open_trade_count,
        "pair_exposures": pair_exposures,
        "total_unrealised_pnl": total_unrealised_pnl,
        "is_paused": is_paused,
    }
