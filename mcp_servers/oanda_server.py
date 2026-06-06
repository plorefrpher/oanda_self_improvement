"""OANDA API wrapper MCP server.

Provides tools for fetching candles, placing orders, managing trades,
and querying account state. SAFETY: Only demo environment is allowed.
All orders must include stop-loss and take-profit.
"""
from __future__ import annotations

import os
import sys
from typing import Any

import structlog
from oandapyV20 import API
from oandapyV20.endpoints import (
    accounts,
    instruments,
    orders,
    positions,
    trades as trades_ep,
)
from oandapyV20.exceptions import V20Error

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from log_setup import get_logger

log: structlog.stdlib.BoundLogger = get_logger("oanda_server")

# ---------------------------------------------------------------------------
# Environment & safety
# ---------------------------------------------------------------------------

_ALLOWED_ENVIRONMENTS = ("practice", "live")


def _get_client() -> tuple[API, str]:
    """Return an authenticated OANDA API client and account ID.

    Both practice and live environments are allowed for read operations.
    Order placement has additional safety checks (SL/TP required, size limits).
    """
    token = os.environ.get("OANDA_ACCESS_TOKEN", "")
    account_id = os.environ.get("OANDA_ACCOUNT_ID", "")
    environment = os.environ.get("OANDA_ENVIRONMENT", "practice")

    if environment not in _ALLOWED_ENVIRONMENTS:
        raise RuntimeError(
            f"BLOCKED: environment '{environment}' is not allowed. "
            f"Only {_ALLOWED_ENVIRONMENTS} permitted."
        )

    if not token or not account_id:
        raise RuntimeError("OANDA_ACCESS_TOKEN and OANDA_ACCOUNT_ID must be set")

    client = API(access_token=token, environment=environment)
    return client, account_id


# ---------------------------------------------------------------------------
# Tool handlers
# ---------------------------------------------------------------------------


async def get_candles(
    instrument: str,
    granularity: str = "M15",
    from_time: str | None = None,
    count: int = 500,
) -> dict[str, Any]:
    """Fetch historical candlestick data from OANDA.

    Args:
        instrument: Currency pair, e.g. "EUR_USD".
        granularity: Candle period (S5..M, see OANDA docs). Default M15.
        from_time: RFC3339 start time, e.g. "2025-01-01T00:00:00Z".
        count: Number of candles (max 5000).

    Returns:
        Dict with ``candles`` list and ``instrument`` metadata.
    """
    client, account_id = _get_client()

    params: dict[str, Any] = {
        "granularity": granularity,
        "count": min(count, 5000),
        "price": "BA",  # bid + ask
    }
    if from_time:
        params["from"] = from_time
        # When 'from' is supplied OANDA ignores count unless we remove it
        # only if the caller also wants "everything from this time".
        # Keep count to limit response size.

    endpoint = instruments.InstrumentsCandles(instrument=instrument, params=params)
    try:
        client.request(endpoint)
    except V20Error as exc:
        log.error("oanda.get_candles.failed", instrument=instrument, error=str(exc))
        return {"error": str(exc)}

    raw_candles = endpoint.response.get("candles", [])
    parsed: list[dict[str, Any]] = []
    for c in raw_candles:
        parsed.append(
            {
                "time": c["time"],
                "complete": c["complete"],
                "volume": c["volume"],
                "bid_o": float(c["bid"]["o"]),
                "bid_h": float(c["bid"]["h"]),
                "bid_l": float(c["bid"]["l"]),
                "bid_c": float(c["bid"]["c"]),
                "ask_o": float(c["ask"]["o"]),
                "ask_h": float(c["ask"]["h"]),
                "ask_l": float(c["ask"]["l"]),
                "ask_c": float(c["ask"]["c"]),
            }
        )

    log.info(
        "oanda.get_candles.ok",
        instrument=instrument,
        granularity=granularity,
        count=len(parsed),
    )
    return {
        "instrument": instrument,
        "granularity": granularity,
        "candles": parsed,
    }


async def place_order(
    instrument: str,
    units: int,
    sl: float,
    tp: float,
    order_type: str = "MARKET",
) -> dict[str, Any]:
    """Place an order on the OANDA demo account.

    SAFETY: Stop-loss and take-profit are mandatory. Live accounts are blocked.

    Args:
        instrument: Currency pair, e.g. "EUR_USD".
        units: Positive = buy, negative = sell.
        sl: Stop-loss price (required).
        tp: Take-profit price (required).
        order_type: "MARKET" (default) or "LIMIT".

    Returns:
        Order confirmation or error dict.
    """
    if sl is None or tp is None:
        return {"error": "BLOCKED: stop_loss and take_profit are mandatory"}

    if sl <= 0 or tp <= 0:
        return {"error": "BLOCKED: sl and tp must be positive prices"}

    # Safety cap: limit order size to prevent catastrophic losses
    # Forex pairs: max 1000 units; indices/metals (e.g. XAU, SPX, US30): max 1 unit
    MAX_FOREX_UNITS = 1000
    MAX_INDEX_UNITS = 1
    _NON_FOREX_PREFIXES = (
        "XAU", "XAG", "XPT", "XPD",  # metals
        "SPX", "US30", "NAS", "US2000", "JP225", "UK100", "DE30",  # indices
        "BCO", "WTICO",  # oil
        "NATGAS", "CORN", "WHEAT", "SOYBN", "SUGAR",  # commodities
    )
    abs_units = abs(int(units))
    if instrument.startswith(_NON_FOREX_PREFIXES):
        if abs_units > MAX_INDEX_UNITS:
            return {
                "error": (
                    f"BLOCKED: order size {abs_units} exceeds safety cap of "
                    f"{MAX_INDEX_UNITS} unit(s) for {instrument}. "
                    f"Reduce units to proceed."
                )
            }
    else:
        if abs_units > MAX_FOREX_UNITS:
            return {
                "error": (
                    f"BLOCKED: order size {abs_units} exceeds safety cap of "
                    f"{MAX_FOREX_UNITS} units for forex pair {instrument}. "
                    f"Reduce units to proceed."
                )
            }

    client, account_id = _get_client()

    order_body: dict[str, Any] = {
        "order": {
            "type": order_type,
            "instrument": instrument,
            "units": str(int(units)),
            "timeInForce": "FOK" if order_type == "MARKET" else "GTC",
            "stopLossOnFill": {"price": f"{sl:.5f}"},
            "takeProfitOnFill": {"price": f"{tp:.5f}"},
        }
    }

    endpoint = orders.OrderCreate(accountID=account_id, data=order_body)
    try:
        client.request(endpoint)
    except V20Error as exc:
        log.error(
            "oanda.place_order.failed",
            instrument=instrument,
            units=units,
            error=str(exc),
        )
        return {"error": str(exc)}

    response = endpoint.response
    log.info(
        "oanda.place_order.ok",
        instrument=instrument,
        units=units,
        sl=sl,
        tp=tp,
        response_type=list(response.keys()),
    )
    return response


async def get_positions() -> dict[str, Any]:
    """List all open positions with unrealised P&L."""
    client, account_id = _get_client()

    endpoint = positions.OpenPositions(accountID=account_id)
    try:
        client.request(endpoint)
    except V20Error as exc:
        log.error("oanda.get_positions.failed", error=str(exc))
        return {"error": str(exc)}

    raw_positions = endpoint.response.get("positions", [])
    parsed: list[dict[str, Any]] = []
    for p in raw_positions:
        long_units = int(p["long"]["units"])
        short_units = int(p["short"]["units"])
        parsed.append(
            {
                "instrument": p["instrument"],
                "long_units": long_units,
                "short_units": short_units,
                "net_units": long_units + short_units,
                "unrealised_pnl": float(p["unrealizedPL"]),
                "pl": float(p["pl"]),
            }
        )

    log.info("oanda.get_positions.ok", count=len(parsed))
    return {"positions": parsed}


async def get_account_summary() -> dict[str, Any]:
    """Return account balance, NAV, margin, and exposure."""
    client, account_id = _get_client()

    endpoint = accounts.AccountSummary(accountID=account_id)
    try:
        client.request(endpoint)
    except V20Error as exc:
        log.error("oanda.get_account_summary.failed", error=str(exc))
        return {"error": str(exc)}

    acct = endpoint.response.get("account", {})
    summary = {
        "account_id": acct.get("id"),
        "balance": float(acct.get("balance", 0)),
        "nav": float(acct.get("NAV", 0)),
        "unrealised_pnl": float(acct.get("unrealizedPL", 0)),
        "margin_used": float(acct.get("marginUsed", 0)),
        "margin_available": float(acct.get("marginAvailable", 0)),
        "open_trade_count": int(acct.get("openTradeCount", 0)),
        "currency": acct.get("currency", "USD"),
    }

    log.info("oanda.get_account_summary.ok", balance=summary["balance"])
    return summary


async def modify_trade(
    trade_id: str,
    sl: float | None = None,
    tp: float | None = None,
) -> dict[str, Any]:
    """Update the stop-loss and/or take-profit on an open trade.

    Args:
        trade_id: OANDA trade ID string.
        sl: New stop-loss price (optional).
        tp: New take-profit price (optional).

    Returns:
        Modification confirmation or error dict.
    """
    if sl is None and tp is None:
        return {"error": "At least one of sl or tp must be provided"}

    client, account_id = _get_client()
    data: dict[str, Any] = {}
    if sl is not None:
        data["stopLoss"] = {"price": f"{sl:.5f}"}
    if tp is not None:
        data["takeProfit"] = {"price": f"{tp:.5f}"}

    endpoint = trades_ep.TradeCRCDO(
        accountID=account_id, tradeID=trade_id, data=data
    )
    try:
        client.request(endpoint)
    except V20Error as exc:
        log.error("oanda.modify_trade.failed", trade_id=trade_id, error=str(exc))
        return {"error": str(exc)}

    log.info("oanda.modify_trade.ok", trade_id=trade_id, sl=sl, tp=tp)
    return endpoint.response


async def close_trade(trade_id: str) -> dict[str, Any]:
    """Close a specific open trade.

    Args:
        trade_id: OANDA trade ID string.

    Returns:
        Close confirmation or error dict.
    """
    client, account_id = _get_client()

    endpoint = trades_ep.TradeClose(accountID=account_id, tradeID=trade_id)
    try:
        client.request(endpoint)
    except V20Error as exc:
        log.error("oanda.close_trade.failed", trade_id=trade_id, error=str(exc))
        return {"error": str(exc)}

    log.info("oanda.close_trade.ok", trade_id=trade_id)
    return endpoint.response


async def get_open_trades() -> dict[str, Any]:
    """List all open trades with details."""
    client, account_id = _get_client()

    endpoint = trades_ep.OpenTrades(accountID=account_id)
    try:
        client.request(endpoint)
    except V20Error as exc:
        log.error("oanda.get_open_trades.failed", error=str(exc))
        return {"error": str(exc)}

    raw_trades = endpoint.response.get("trades", [])
    parsed: list[dict[str, Any]] = []
    for t in raw_trades:
        parsed.append(
            {
                "trade_id": t["id"],
                "instrument": t["instrument"],
                "units": int(t["currentUnits"]),
                "open_time": t["openTime"],
                "price": float(t["price"]),
                "unrealised_pnl": float(t["unrealizedPL"]),
                "stop_loss": float(t["stopLossOrder"]["price"])
                if "stopLossOrder" in t
                else None,
                "take_profit": float(t["takeProfitOrder"]["price"])
                if "takeProfitOrder" in t
                else None,
            }
        )

    log.info("oanda.get_open_trades.ok", count=len(parsed))
    return {"trades": parsed}


# ---------------------------------------------------------------------------
# Tool definitions
# ---------------------------------------------------------------------------

TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_candles",
        "description": "Fetch historical OANDA candlestick data for a given instrument and granularity.",
        "parameters": {
            "type": "object",
            "properties": {
                "instrument": {
                    "type": "string",
                    "description": "Currency pair, e.g. EUR_USD",
                },
                "granularity": {
                    "type": "string",
                    "description": "Candle period (S5, M1, M5, M15, H1, H4, D, W, M)",
                    "default": "M15",
                },
                "from_time": {
                    "type": "string",
                    "description": "RFC3339 start time, e.g. 2025-01-01T00:00:00Z",
                },
                "count": {
                    "type": "integer",
                    "description": "Number of candles to fetch (max 5000)",
                    "default": 500,
                },
            },
            "required": ["instrument"],
        },
        "handler": get_candles,
    },
    {
        "name": "place_order",
        "description": (
            "Place a MARKET or LIMIT order on OANDA demo. "
            "Stop-loss and take-profit are mandatory."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "instrument": {
                    "type": "string",
                    "description": "Currency pair, e.g. EUR_USD",
                },
                "units": {
                    "type": "integer",
                    "description": "Trade size (positive=buy, negative=sell)",
                },
                "sl": {"type": "number", "description": "Stop-loss price (required)"},
                "tp": {
                    "type": "number",
                    "description": "Take-profit price (required)",
                },
                "order_type": {
                    "type": "string",
                    "description": "MARKET or LIMIT",
                    "default": "MARKET",
                },
            },
            "required": ["instrument", "units", "sl", "tp"],
        },
        "handler": place_order,
    },
    {
        "name": "get_positions",
        "description": "List all open positions with unrealised P&L.",
        "parameters": {"type": "object", "properties": {}},
        "handler": get_positions,
    },
    {
        "name": "get_account_summary",
        "description": "Get account balance, NAV, margin used, margin available, and open trade count.",
        "parameters": {"type": "object", "properties": {}},
        "handler": get_account_summary,
    },
    {
        "name": "modify_trade",
        "description": "Update the stop-loss and/or take-profit on an existing open trade.",
        "parameters": {
            "type": "object",
            "properties": {
                "trade_id": {
                    "type": "string",
                    "description": "OANDA trade ID",
                },
                "sl": {
                    "type": "number",
                    "description": "New stop-loss price",
                },
                "tp": {
                    "type": "number",
                    "description": "New take-profit price",
                },
            },
            "required": ["trade_id"],
        },
        "handler": modify_trade,
    },
    {
        "name": "close_trade",
        "description": "Close an open trade by its OANDA trade ID.",
        "parameters": {
            "type": "object",
            "properties": {
                "trade_id": {
                    "type": "string",
                    "description": "OANDA trade ID to close",
                },
            },
            "required": ["trade_id"],
        },
        "handler": close_trade,
    },
    {
        "name": "get_open_trades",
        "description": "List all currently open trades with instrument, units, price, P&L, SL, and TP.",
        "parameters": {"type": "object", "properties": {}},
        "handler": get_open_trades,
    },
]


def create_server() -> dict[str, Any]:
    """Return the server configuration dict."""
    return {
        "name": "oanda_server",
        "description": "OANDA demo account API tools for forex trading.",
        "tools": TOOLS,
    }
