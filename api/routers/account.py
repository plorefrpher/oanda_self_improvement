"""Account router — proxies OANDA account data for the GUI."""
from __future__ import annotations

import sys
import os

from fastapi import APIRouter, HTTPException

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))
from mcp_servers.oanda_server import get_account_summary, get_positions, get_open_trades
from api.schemas import AccountSummary, Position, OpenTrade

router = APIRouter(prefix="/api/account", tags=["account"])


@router.get("/summary", response_model=AccountSummary)
async def summary():
    """Account balance, NAV, margin, and drawdown percentage."""
    data = await get_account_summary()
    if "error" in data:
        raise HTTPException(status_code=502, detail=data["error"])

    # Calculate drawdown: how far NAV has fallen below balance
    balance = data.get("balance", 0)
    nav = data.get("nav", 0)
    if balance > 0:
        data["drawdown_pct"] = round(((balance - nav) / balance) * 100, 4)
    else:
        data["drawdown_pct"] = 0.0

    return data


@router.get("/positions", response_model=list[Position])
async def list_positions():
    """All open positions with unrealised P&L."""
    data = await get_positions()
    if "error" in data:
        raise HTTPException(status_code=502, detail=data["error"])
    return data.get("positions", [])


@router.get("/trades", response_model=list[OpenTrade])
async def list_trades():
    """All open trades with SL/TP details."""
    data = await get_open_trades()
    if "error" in data:
        raise HTTPException(status_code=502, detail=data["error"])
    return data.get("trades", [])
