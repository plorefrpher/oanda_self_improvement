"""Multi-strategy execution manager."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import structlog

from db import get_session
from db.models import Trade, Strategy as StrategyModel
from strategies.base import Direction
from engine.signal_generator import AnnotatedSignal
from engine.risk_checker import RiskChecker
from engine.order_manager import OrderManager

log = structlog.get_logger(__name__)


class PortfolioExecutor:
    """Executes signals from multiple strategies, preventing duplicates and
    logging every trade to the database with its originating strategy."""

    def __init__(
        self,
        order_manager: OrderManager,
        risk_checker: RiskChecker,
    ) -> None:
        self.order_manager = order_manager
        self.risk_checker = risk_checker
        self._log = log.bind(component="portfolio_executor")
        # Track active trades: (strategy_name, pair) -> oanda_trade_id
        self._active_entries: dict[tuple[str, str], str] = {}

    # ------------------------------------------------------------------
    # Initialization: load active trades from DB
    # ------------------------------------------------------------------

    def load_active_trades(self) -> None:
        """Load open trades from DB to populate the duplicate-prevention map."""
        session = get_session()
        try:
            open_trades = (
                session.query(Trade)
                .filter(Trade.status == "open")
                .join(StrategyModel, Trade.strategy_id == StrategyModel.id, isouter=True)
                .all()
            )
            for trade in open_trades:
                strategy_name = trade.strategy.name if trade.strategy else "unknown"
                key = (strategy_name, trade.pair)
                if trade.oanda_trade_id:
                    self._active_entries[key] = trade.oanda_trade_id
            self._log.info("active_trades_loaded", count=len(self._active_entries))
        finally:
            session.close()

    # ------------------------------------------------------------------
    # Main execution
    # ------------------------------------------------------------------

    def execute_signals(
        self,
        signals: list[AnnotatedSignal],
        account_summary: dict[str, Any],
        open_trades: list[dict[str, Any]],
        open_positions: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Validate and execute a batch of signals.

        Returns list of execution results (dicts with trade details or errors).
        """
        results: list[dict[str, Any]] = []

        for annotated in signals:
            pair = annotated.pair
            strategy_name = annotated.strategy_name
            signal = annotated.signal

            # 1. Duplicate prevention
            entry_key = (strategy_name, pair)
            if entry_key in self._active_entries:
                self._log.info("duplicate_entry_skipped",
                               strategy=strategy_name, pair=pair,
                               existing_trade=self._active_entries[entry_key])
                results.append({
                    "status": "skipped",
                    "reason": "duplicate_entry",
                    "strategy": strategy_name,
                    "pair": pair,
                })
                continue

            # 2. Risk check
            approved, reason = self.risk_checker.check_trade(
                annotated, account_summary, open_trades, open_positions,
            )
            if not approved:
                self._log.info("trade_rejected_by_risk", strategy=strategy_name,
                               pair=pair, reason=reason)
                results.append({
                    "status": "rejected",
                    "reason": reason,
                    "strategy": strategy_name,
                    "pair": pair,
                })
                continue

            # 3. Calculate position size
            balance = float(account_summary.get("balance", 0))
            sl_distance = abs(signal.entry_price - signal.stop_loss)
            units = self.risk_checker.calculate_position_size(
                balance, self.risk_checker.max_risk_per_trade_pct,
                sl_distance, pair,
                current_price=signal.entry_price,
            )
            if units == 0:
                self._log.warning("zero_position_size", strategy=strategy_name,
                                  pair=pair)
                results.append({
                    "status": "rejected",
                    "reason": "zero_position_size",
                    "strategy": strategy_name,
                    "pair": pair,
                })
                continue

            # Apply direction sign
            if signal.direction == Direction.SELL:
                units = -units

            # 4. Execute order
            try:
                resp = self.order_manager.place_market_order(
                    pair=pair,
                    units=units,
                    sl=signal.stop_loss,
                    tp=signal.take_profit,
                )
            except Exception:
                self._log.exception("order_execution_failed",
                                    strategy=strategy_name, pair=pair)
                results.append({
                    "status": "error",
                    "reason": "execution_failed",
                    "strategy": strategy_name,
                    "pair": pair,
                })
                continue

            # 5. Extract trade details and log to DB
            fill = resp.get("orderFillTransaction", {})
            if not fill:
                # Order was accepted but not filled (e.g., market halted).
                # Log and skip DB recording to avoid phantom open trades.
                self._log.warning("order_not_filled",
                                  strategy=strategy_name, pair=pair, resp=resp)
                results.append({
                    "status": "error",
                    "reason": "order_not_filled",
                    "strategy": strategy_name,
                    "pair": pair,
                })
                continue

            oanda_trade_id = fill.get("tradeOpened", {}).get("tradeID", "")
            fill_price = float(fill.get("price", signal.entry_price))
            spread = abs(
                float(fill.get("fullPrice", {}).get("asks", [{}])[0].get("price", 0))
                - float(fill.get("fullPrice", {}).get("bids", [{}])[0].get("price", 0))
            ) if fill.get("fullPrice") else 0.0

            self._record_trade(
                pair=pair,
                direction=signal.direction,
                entry_price=fill_price,
                stop_loss=signal.stop_loss,
                take_profit=signal.take_profit,
                units=abs(units),
                spread=spread,
                strategy_name=strategy_name,
                oanda_trade_id=oanda_trade_id,
            )

            # Track as active entry to prevent duplicates
            # Even if oanda_trade_id is empty (rare), track it to avoid re-entry
            self._active_entries[entry_key] = oanda_trade_id or "pending"

            results.append({
                "status": "executed",
                "strategy": strategy_name,
                "pair": pair,
                "direction": signal.direction.value,
                "units": abs(units),
                "fill_price": fill_price,
                "oanda_trade_id": oanda_trade_id,
            })

            self._log.info(
                "trade_executed",
                strategy=strategy_name,
                pair=pair,
                direction=signal.direction.value,
                units=abs(units),
                fill_price=fill_price,
                oanda_trade_id=oanda_trade_id,
            )

        return results

    # ------------------------------------------------------------------
    # Trade management: sync closed trades
    # ------------------------------------------------------------------

    def sync_closed_trades(
        self, oanda_open_trade_ids: set[str]
    ) -> None:
        """Reconcile DB open trades against OANDA's actual open trades.

        Any DB trade marked 'open' whose oanda_trade_id is no longer in
        the OANDA open trades set gets marked 'closed'.
        """
        session = get_session()
        try:
            db_open_trades = (
                session.query(Trade)
                .filter(Trade.status == "open")
                .filter(Trade.oanda_trade_id.isnot(None))
                .all()
            )
            closed_count = 0
            for trade in db_open_trades:
                if trade.oanda_trade_id not in oanda_open_trade_ids:
                    trade.status = "closed"
                    trade.closed_at = datetime.now(timezone.utc)
                    closed_count += 1

                    # Remove from active entries
                    for key, tid in list(self._active_entries.items()):
                        if tid == trade.oanda_trade_id:
                            del self._active_entries[key]
                            break

            # Clean up pending entries that have no matching open trade
            for key, tid in list(self._active_entries.items()):
                if tid == "pending":
                    del self._active_entries[key]

            if closed_count > 0:
                session.commit()
                self._log.info("trades_synced_closed", count=closed_count)
        except Exception:
            session.rollback()
            self._log.exception("trade_sync_failed")
        finally:
            session.close()

    # ------------------------------------------------------------------
    # Database recording
    # ------------------------------------------------------------------

    @staticmethod
    def _record_trade(
        pair: str,
        direction: Direction,
        entry_price: float,
        stop_loss: float,
        take_profit: float,
        units: float,
        spread: float,
        strategy_name: str,
        oanda_trade_id: str,
    ) -> None:
        """Insert a new trade record into the database."""
        session = get_session()
        try:
            # Look up strategy ID
            strategy_row = (
                session.query(StrategyModel)
                .filter_by(name=strategy_name)
                .first()
            )
            strategy_id = strategy_row.id if strategy_row else None

            trade = Trade(
                timestamp=datetime.now(timezone.utc),
                pair=pair,
                direction="long" if direction == Direction.BUY else "short",
                entry_price=entry_price,
                stop_loss=stop_loss,
                take_profit=take_profit,
                units=units,
                spread_at_entry=spread,
                strategy_id=strategy_id,
                status="open",
                oanda_trade_id=oanda_trade_id,
            )
            session.add(trade)
            session.commit()
        except Exception:
            session.rollback()
            log.exception("trade_record_failed", pair=pair,
                          strategy=strategy_name)
        finally:
            session.close()
