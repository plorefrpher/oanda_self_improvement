"""Order lifecycle management via oandapyV20."""
from __future__ import annotations

import time
from typing import Any

import structlog
from oandapyV20 import API
from oandapyV20.exceptions import V20Error
import oandapyV20.endpoints.orders as orders
import oandapyV20.endpoints.trades as trades
from oandapyV20.contrib.requests import (
    MarketOrderRequest,
    LimitOrderRequest,
    TakeProfitDetails,
    StopLossDetails,
)

log = structlog.get_logger(__name__)

MAX_RETRIES = 3
RETRY_BACKOFF_BASE = 2.0

from engine.risk_checker import _instrument_info


class OrderManager:
    """Manages order creation, modification, and closure via OANDA REST API."""

    def __init__(self, client: API, account_id: str) -> None:
        self.client = client
        self.account_id = account_id
        self._log = log.bind(component="order_manager", account_id=account_id)

    @staticmethod
    def _format_price(price: float, pair: str) -> str:
        """Format a price with the correct decimal places for the instrument."""
        _, precision = _instrument_info(pair)
        return f"{price:.{precision}f}"

    # ------------------------------------------------------------------
    # Order placement
    # ------------------------------------------------------------------

    def place_market_order(
        self,
        pair: str,
        units: int,
        sl: float,
        tp: float,
    ) -> dict[str, Any]:
        """Place a market order with stop-loss and take-profit attached.

        Parameters
        ----------
        pair : instrument name, e.g. "EUR_USD"
        units : signed integer (positive = long, negative = short)
        sl : stop-loss price
        tp : take-profit price

        Returns
        -------
        dict : OANDA order response
        """
        if units == 0:
            raise ValueError("units cannot be zero")
        if sl <= 0:
            raise ValueError("stop_loss must be positive")
        if tp <= 0:
            raise ValueError("take_profit must be positive")

        sl_details = StopLossDetails(price=self._format_price(sl, pair))
        tp_details = TakeProfitDetails(price=self._format_price(tp, pair))

        mo = MarketOrderRequest(
            instrument=pair,
            units=units,
            stopLossOnFill=sl_details.data,
            takeProfitOnFill=tp_details.data,
        )

        self._log.info(
            "placing_market_order",
            pair=pair,
            units=units,
            sl=sl,
            tp=tp,
        )

        resp = self._execute_with_retry(
            orders.OrderCreate(self.account_id, data=mo.data)
        )

        fill = resp.get("orderFillTransaction", {})
        trade_id = fill.get("tradeOpened", {}).get("tradeID")

        self._log.info(
            "market_order_filled",
            pair=pair,
            units=units,
            trade_id=trade_id,
            fill_price=fill.get("price"),
            order_id=fill.get("orderID"),
        )
        return resp

    def place_limit_order(
        self,
        pair: str,
        units: int,
        price: float,
        sl: float,
        tp: float,
    ) -> dict[str, Any]:
        """Place a limit order with stop-loss and take-profit attached.

        Parameters
        ----------
        pair : instrument name
        units : signed integer
        price : limit price
        sl : stop-loss price
        tp : take-profit price

        Returns
        -------
        dict : OANDA order response
        """
        if units == 0:
            raise ValueError("units cannot be zero")
        if sl <= 0:
            raise ValueError("stop_loss must be positive")
        if tp <= 0:
            raise ValueError("take_profit must be positive")

        sl_details = StopLossDetails(price=self._format_price(sl, pair))
        tp_details = TakeProfitDetails(price=self._format_price(tp, pair))

        lo = LimitOrderRequest(
            instrument=pair,
            units=units,
            price=price,
            stopLossOnFill=sl_details.data,
            takeProfitOnFill=tp_details.data,
        )

        self._log.info(
            "placing_limit_order",
            pair=pair,
            units=units,
            price=price,
            sl=sl,
            tp=tp,
        )

        resp = self._execute_with_retry(
            orders.OrderCreate(self.account_id, data=lo.data)
        )

        create_txn = resp.get("orderCreateTransaction", {})
        self._log.info(
            "limit_order_created",
            pair=pair,
            order_id=create_txn.get("id"),
        )
        return resp

    # ------------------------------------------------------------------
    # Trade modification
    # ------------------------------------------------------------------

    def modify_trade(
        self,
        trade_id: str,
        sl: float | None = None,
        tp: float | None = None,
        pair: str = "",
    ) -> dict[str, Any]:
        """Modify the SL and/or TP of an existing open trade.

        Uses the TradeCRCDO endpoint to create/replace/cancel dependent orders.
        """
        data: dict[str, Any] = {}
        if sl is not None:
            data["stopLoss"] = {"price": self._format_price(sl, pair), "timeInForce": "GTC"}
        if tp is not None:
            data["takeProfit"] = {"price": self._format_price(tp, pair), "timeInForce": "GTC"}

        if not data:
            self._log.warning("modify_trade_no_changes", trade_id=trade_id)
            return {}

        self._log.info("modifying_trade", trade_id=trade_id, sl=sl, tp=tp)

        resp = self._execute_with_retry(
            trades.TradeCRCDO(self.account_id, tradeID=trade_id, data=data)
        )

        self._log.info("trade_modified", trade_id=trade_id)
        return resp

    # ------------------------------------------------------------------
    # Trade closure
    # ------------------------------------------------------------------

    def close_trade(self, trade_id: str) -> dict[str, Any]:
        """Fully close an open trade by its ID."""
        self._log.info("closing_trade", trade_id=trade_id)

        resp = self._execute_with_retry(
            trades.TradeClose(self.account_id, tradeID=trade_id)
        )

        fill = resp.get("orderFillTransaction", {})
        self._log.info(
            "trade_closed",
            trade_id=trade_id,
            pnl=fill.get("pl"),
            close_price=fill.get("price"),
        )
        return resp

    # ------------------------------------------------------------------
    # Retry wrapper
    # ------------------------------------------------------------------

    def _execute_with_retry(self, request: Any) -> dict[str, Any]:
        """Execute an oandapyV20 request with retry logic."""
        last_exc: Exception | None = None
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                return self.client.request(request)
            except V20Error as exc:
                last_exc = exc
                # Don't retry client errors except 429
                if exc.code < 500 and exc.code != 429:
                    self._log.error("order_client_error", code=exc.code,
                                    msg=str(exc.msg)[:300])
                    raise
                wait = RETRY_BACKOFF_BASE ** attempt
                self._log.warning("order_api_error", code=exc.code,
                                  attempt=attempt, wait=wait)
                time.sleep(wait)
            except (ConnectionError, TimeoutError, OSError) as exc:
                last_exc = exc
                wait = RETRY_BACKOFF_BASE ** attempt
                self._log.warning("order_connection_error", attempt=attempt,
                                  wait=wait, error=str(exc)[:200])
                time.sleep(wait)

        raise last_exc  # type: ignore[misc]
