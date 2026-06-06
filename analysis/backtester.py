"""Backtest engine for historical strategy evaluation.

Simulates trading on M15 candles with realistic spread accounting,
MFE/MAE tracking, and position sizing based on risk percentage.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd
import structlog

try:
    import numba
    HAS_NUMBA = True
except ImportError:
    HAS_NUMBA = False

from analysis.regime_detector import RegimeDetector
from strategies.base import BaseStrategy, Direction, Signal

log = structlog.get_logger(service="backtester")

# ---------------------------------------------------------------------------
# Numba-accelerated trade scanning
# ---------------------------------------------------------------------------

def _scan_trade_to_exit_py(
    start_idx: int,
    n_bars: int,
    is_long: bool,
    entry_price: float,
    stop_loss: float,
    take_profit: float,
    bid_o: np.ndarray,
    bid_h: np.ndarray,
    bid_l: np.ndarray,
    bid_c: np.ndarray,
    ask_o: np.ndarray,
    ask_h: np.ndarray,
    ask_l: np.ndarray,
    ask_c: np.ndarray,
    pip: float,
) -> tuple[int, float, float, float, float, int]:
    """Scan forward from start_idx until SL/TP hit.

    Returns (exit_idx, exit_price, pnl_pips, final_mfe, final_mae, bars_held).
    exit_idx == -1 means no SL/TP hit before n_bars.
    """
    mfe = 0.0
    mae = 0.0
    inv_pip = 1.0 / pip

    for i in range(start_idx, n_bars):
        bars_held = i - start_idx + 1

        # MFE / MAE
        if is_long:
            adverse = (bid_l[i] - entry_price) * inv_pip
            favourable = (bid_h[i] - entry_price) * inv_pip
        else:
            adverse = (entry_price - ask_h[i]) * inv_pip
            favourable = (entry_price - ask_l[i]) * inv_pip

        if adverse < mae:
            mae = adverse
        if favourable > mfe:
            mfe = favourable

        # SL / TP detection
        if is_long:
            sl_touched = bid_l[i] <= stop_loss
            tp_touched = bid_h[i] >= take_profit
        else:
            sl_touched = ask_h[i] >= stop_loss
            tp_touched = ask_l[i] <= take_profit

        if sl_touched or tp_touched:
            if sl_touched and tp_touched:
                # Intra-bar heuristic: closer to open triggers first
                open_price = bid_o[i] if is_long else ask_o[i]
                dist_sl = abs(open_price - stop_loss)
                dist_tp = abs(open_price - take_profit)
                if dist_sl <= dist_tp:
                    exit_price = stop_loss
                else:
                    exit_price = take_profit
            elif sl_touched:
                exit_price = stop_loss
            else:
                exit_price = take_profit

            if is_long:
                pnl_pips = (exit_price - entry_price) * inv_pip
            else:
                pnl_pips = (entry_price - exit_price) * inv_pip

            return i, exit_price, pnl_pips, mfe, mae, bars_held

    return -1, 0.0, 0.0, mfe, mae, n_bars - start_idx


if HAS_NUMBA:
    _scan_trade_to_exit = numba.njit(cache=True)(_scan_trade_to_exit_py)
else:
    _scan_trade_to_exit = _scan_trade_to_exit_py


# ---------------------------------------------------------------------------
# Result containers
# ---------------------------------------------------------------------------

@dataclass
class SimulatedTrade:
    """A single trade produced during backtesting."""

    pair: str
    direction: str  # "long" | "short"
    entry_time: datetime
    exit_time: datetime | None = None
    entry_price: float = 0.0
    exit_price: float = 0.0
    stop_loss: float = 0.0
    take_profit: float = 0.0
    units: float = 0.0
    pnl: float = 0.0
    pnl_pips: float = 0.0
    spread_cost: float = 0.0
    mfe: float = 0.0  # max favourable excursion (pips)
    mae: float = 0.0  # max adverse excursion (pips)
    regime: str = ""
    reason: str = ""
    confidence: float = 0.0
    bars_held: int = 0
    status: str = "closed"


@dataclass
class BacktestResult:
    """Aggregate statistics from a backtest run."""

    trades: list[SimulatedTrade] = field(default_factory=list)
    total_pnl: float = 0.0
    sharpe_ratio: float = 0.0
    profit_factor: float = 0.0
    max_drawdown: float = 0.0
    max_drawdown_pct: float = 0.0
    win_rate: float = 0.0
    expectancy: float = 0.0
    trade_count: int = 0
    avg_win: float = 0.0
    avg_loss: float = 0.0
    avg_bars_held: float = 0.0
    avg_mfe: float = 0.0
    avg_mae: float = 0.0
    equity_curve: pd.Series = field(default_factory=lambda: pd.Series(dtype=float))
    params_used: dict[str, Any] = field(default_factory=dict)

    def summary(self) -> dict[str, Any]:
        return {
            "trade_count": self.trade_count,
            "total_pnl": round(self.total_pnl, 2),
            "sharpe_ratio": round(self.sharpe_ratio, 4),
            "profit_factor": round(self.profit_factor, 4),
            "max_drawdown": round(self.max_drawdown, 2),
            "max_drawdown_pct": round(self.max_drawdown_pct, 4),
            "win_rate": round(self.win_rate, 4),
            "expectancy": round(self.expectancy, 4),
            "avg_win": round(self.avg_win, 2),
            "avg_loss": round(self.avg_loss, 2),
            "avg_bars_held": round(self.avg_bars_held, 1),
            "avg_mfe": round(self.avg_mfe, 2),
            "avg_mae": round(self.avg_mae, 2),
        }


# ---------------------------------------------------------------------------
# Pip helpers
# ---------------------------------------------------------------------------

def _pip_value(pair: str) -> float:
    """Return the pip size for a pair (0.0001 for most, 0.01 for JPY)."""
    return 0.01 if "JPY" in pair else 0.0001


def _price_to_pips(price_diff: float, pair: str) -> float:
    return price_diff / _pip_value(pair)


# ---------------------------------------------------------------------------
# Backtester
# ---------------------------------------------------------------------------

class Backtester:
    """Event-driven backtester that walks bar-by-bar through candle data.

    Usage::

        bt = Backtester(account_balance=10_000, risk_pct=2.0)
        result = bt.run(strategy, pairs_data, start, end)
    """

    def __init__(
        self,
        account_balance: float = 10_000.0,
        risk_pct: float = 2.0,
        max_open_trades: int = 3,
    ) -> None:
        self.initial_balance = account_balance
        self.account_balance = account_balance
        self.risk_pct = risk_pct
        self.max_open_trades = max_open_trades  # reserved for future multi-position support
        self._log = log.bind(component="backtester")

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    def run(
        self,
        strategy: BaseStrategy,
        pairs_data: dict[str, pd.DataFrame],
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        params: dict[str, Any] | None = None,
        meta_labeler: Any | None = None,
        meta_threshold: float = 0.55,
        enforce_regime_filter: bool = False,
        enable_htf_bias: bool = False,
    ) -> BacktestResult:
        """Run a full backtest across one or more pairs.

        Parameters
        ----------
        strategy:
            Strategy instance (or class – will be instantiated).
        pairs_data:
            ``{pair: DataFrame}`` where each DF has columns from the
            Candle model: ``timestamp, bid_open, bid_high, bid_low,
            bid_close, ask_open, ask_high, ask_low, ask_close, volume``.
        start_date / end_date:
            Optional date bounds.
        params:
            Override strategy parameters for this run.
        meta_labeler:
            Optional MetaLabeler instance.  When provided, signals are
            filtered through ``meta_labeler.filter_signals()`` -- only
            signals with meta-label confidence > *meta_threshold* are
            executed.
        meta_threshold:
            Minimum predicted probability to keep a signal (default 0.55).

        Returns
        -------
        BacktestResult
        """
        original_params = dict(strategy.parameters)
        try:
            if params:
                strategy.parameters = {**original_params, **params}

            self.account_balance = self.initial_balance
            all_trades: list[SimulatedTrade] = []

            # Pre-compute cross-asset features (optional enrichment)
            cross_engine = None
            try:
                from analysis.cross_asset import CrossAssetFeatureEngine
                cross_engine = CrossAssetFeatureEngine()
            except Exception:
                self._log.debug("cross_asset_engine_unavailable")

            for pair, raw_df in pairs_data.items():
                self.account_balance = self.initial_balance

                # Apply per-pair parameter overrides if available
                strategy.apply_pair_params(pair)

                df = self._prepare_df(raw_df, pair, start_date, end_date)
                if df.empty or len(df) < 50:
                    self._log.warning("insufficient_data", pair=pair, rows=len(df))
                    strategy.reset_params()
                    continue

                # Enrich with cross-asset features when available
                if cross_engine is not None:
                    try:
                        df = cross_engine.enrich_dataframe(df, pair, pairs_data)
                    except Exception:
                        self._log.debug("cross_asset_enrich_failed", pair=pair, exc_info=True)

                # Compute regime series (fit on last 5000 bars for speed/stability)
                regime_series: pd.Series | None = None
                try:
                    rd = RegimeDetector()
                    fit_df = df.tail(5000) if len(df) > 5000 else df
                    rd.fit(fit_df)
                    regime_series = rd.predict_series(df)
                except Exception:
                    self._log.debug("regime_detection_failed", pair=pair, exc_info=True)

                # Compute higher-TF bias series if enabled (vectorized)
                htf_bias_series: pd.Series | None = None
                if enable_htf_bias and len(df) >= 200:
                    try:
                        h4_df = df.set_index("timestamp").resample("4h").agg({
                            "open": "first", "high": "max", "low": "min", "close": "last",
                        }).dropna().reset_index()
                        if len(h4_df) >= 55:
                            # Vectorized: compute EMA50 slope on H4, then map to M15
                            h4_close = h4_df["close"].values
                            ema50 = pd.Series(h4_close).ewm(span=50, adjust=False).mean().values
                            slope = np.diff(ema50, prepend=ema50[0])
                            h4_bias = np.where(slope > 0, "bullish", np.where(slope < 0, "bearish", "neutral"))
                            # First 54 bars neutral (insufficient data)
                            h4_bias[:54] = "neutral"
                            h4_df["_bias"] = h4_bias
                            # Forward-fill H4 bias to M15 bars via merge_asof
                            htf_bias_series = pd.merge_asof(
                                df[["timestamp"]],
                                h4_df[["timestamp", "_bias"]],
                                on="timestamp",
                                direction="backward",
                            )["_bias"].fillna("neutral")
                            htf_bias_series.index = df.index
                    except Exception:
                        self._log.debug("htf_bias_compute_failed", pair=pair, exc_info=True)

                pair_trades = self._simulate_pair(
                    strategy, pair, df,
                    regime_series=regime_series,
                    meta_labeler=meta_labeler,
                    meta_threshold=meta_threshold,
                    enforce_regime_filter=enforce_regime_filter,
                    htf_bias_series=htf_bias_series,
                )
                all_trades.extend(pair_trades)
                self._log.info(
                    "pair_complete",
                    pair=pair,
                    trades=len(pair_trades),
                    pnl=round(sum(t.pnl for t in pair_trades), 2),
                )

                # Restore global params before next pair
                strategy.reset_params()

            # Sort trades chronologically
            all_trades.sort(key=lambda t: t.entry_time)
            result = self._compute_result(all_trades, strategy.parameters)
            self._log.info("backtest_complete", **result.summary())
            return result
        finally:
            strategy.parameters = original_params

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _prepare_df(
        self,
        df: pd.DataFrame,
        pair: str,
        start_date: datetime | None,
        end_date: datetime | None,
    ) -> pd.DataFrame:
        """Filter by date range and ensure expected columns."""
        required = {"bid_open", "bid_high", "bid_low", "bid_close",
                     "ask_open", "ask_high", "ask_low", "ask_close"}
        missing = required - set(df.columns)
        if missing:
            self._log.warning("missing_columns", pair=pair, missing=list(missing))
            return pd.DataFrame()

        df = df.copy()
        if "timestamp" in df.columns:
            df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
            df = df.sort_values("timestamp").reset_index(drop=True)
        if start_date:
            ts = pd.Timestamp(start_date)
            if ts.tzinfo is None:
                ts = ts.tz_localize("UTC")
            df = df[df["timestamp"] >= ts]
        if end_date:
            ts = pd.Timestamp(end_date)
            if ts.tzinfo is None:
                ts = ts.tz_localize("UTC")
            df = df[df["timestamp"] <= ts]

        # Build mid-price columns for indicator calculation
        df["open"] = (df["bid_open"] + df["ask_open"]) / 2
        df["high"] = (df["bid_high"] + df["ask_high"]) / 2
        df["low"] = (df["bid_low"] + df["ask_low"]) / 2
        df["close"] = (df["bid_close"] + df["ask_close"]) / 2

        return df.reset_index(drop=True)

    def _simulate_pair(
        self,
        strategy: BaseStrategy,
        pair: str,
        df: pd.DataFrame,
        regime_series: pd.Series | None = None,
        meta_labeler: Any | None = None,
        meta_threshold: float = 0.55,
        enforce_regime_filter: bool = False,
        htf_bias_series: pd.Series | None = None,
    ) -> list[SimulatedTrade]:
        """Walk bar-by-bar for a single pair.

        Parameters
        ----------
        enforce_regime_filter:
            When True, skip signals where the current regime is not in
            ``strategy.compatible_regimes``.
        htf_bias_series:
            Optional series of "bullish"/"bearish"/"neutral" bias per bar.
            When provided, BUY signals are blocked during bearish bias and
            SELL signals are blocked during bullish bias.
        """
        # Pre-compute indicators on the full dataframe
        df = strategy.calculate_indicators(df)
        n_bars = len(df)

        # Pre-extract numpy arrays to avoid pandas overhead in the hot loop
        bid_o = df["bid_open"].values.astype(np.float64)
        bid_h = df["bid_high"].values.astype(np.float64)
        bid_l = df["bid_low"].values.astype(np.float64)
        bid_c = df["bid_close"].values.astype(np.float64)
        ask_o = df["ask_open"].values.astype(np.float64)
        ask_h = df["ask_high"].values.astype(np.float64)
        ask_l = df["ask_low"].values.astype(np.float64)
        ask_c = df["ask_close"].values.astype(np.float64)
        timestamps = df["timestamp"].values

        # Pre-extract regime and HTF bias as arrays for fast indexing
        regime_arr: np.ndarray | None = None
        if regime_series is not None:
            regime_arr = regime_series.values

        htf_bias_arr: np.ndarray | None = None
        if htf_bias_series is not None:
            htf_bias_arr = htf_bias_series.values

        trades: list[SimulatedTrade] = []
        pip = _pip_value(pair)
        inv_pip = 1.0 / pip

        # We start at bar 50 to ensure indicators have warmed up
        warmup = 50
        i = warmup
        while i < n_bars:
            ts = timestamps[i]

            # --- Determine current regime ---
            current_regime: str | None = None
            if regime_arr is not None and i < len(regime_arr):
                current_regime = regime_arr[i]

            # --- Session filter ---
            utc_hour = pd.Timestamp(ts).hour
            if not strategy.is_session_active(utc_hour):
                i += 1
                continue

            # --- Regime filter ---
            if enforce_regime_filter and current_regime is not None:
                if current_regime not in strategy.compatible_regimes:
                    i += 1
                    continue

            # --- Generate signal with fixed-window slice (200 bars max) ---
            # Must be >= largest strategy min_bars requirement (currently 60)
            window_start = max(0, i - 199)
            signal = strategy.generate_signal(df.iloc[window_start: i + 1], pair, regime=current_regime)
            if signal is None or not signal.is_actionable:
                i += 1
                continue

            # --- HTF bias filter ---
            if htf_bias_arr is not None and i < len(htf_bias_arr):
                bias = htf_bias_arr[i]
                if signal.direction == Direction.BUY and bias == "bearish":
                    i += 1
                    continue
                if signal.direction == Direction.SELL and bias == "bullish":
                    i += 1
                    continue

            # --- Meta-labeler filter ---
            if meta_labeler is not None:
                try:
                    from analysis.feature_builder import build_features
                    feat = build_features(df, [i])
                    probs = meta_labeler.predict_proba(feat)
                    if probs[0] < meta_threshold:
                        i += 1
                        continue
                except Exception:
                    self._log.debug("meta_filter_error", bar=i, exc_info=True)

            # --- Open trade ---
            direction = "long" if signal.direction == Direction.BUY else "short"
            is_long = direction == "long"
            entry_price = ask_c[i] if is_long else bid_c[i]
            spread = ask_c[i] - bid_c[i]

            risk_per_unit = abs(entry_price - signal.stop_loss)
            if risk_per_unit < pip:
                risk_per_unit = pip
            risk_amount = self.account_balance * (self.risk_pct / 100.0)
            units = round(risk_amount / risk_per_unit)
            if units <= 0:
                i += 1
                continue

            # Use numba-accelerated scan to find trade exit
            exit_idx, exit_price, pnl_pips, mfe, mae, bars_held = _scan_trade_to_exit(
                i + 1, n_bars, is_long,
                entry_price, signal.stop_loss, signal.take_profit,
                bid_o, bid_h, bid_l, bid_c,
                ask_o, ask_h, ask_l, ask_c, pip,
            )

            if exit_idx == -1:
                # No SL/TP hit — force-close at last bar
                last_exit = bid_c[n_bars - 1] if is_long else ask_c[n_bars - 1]
                diff = (last_exit - entry_price) if is_long else (entry_price - last_exit)
                trade = SimulatedTrade(
                    pair=pair,
                    direction=direction,
                    entry_time=pd.Timestamp(ts).to_pydatetime(),
                    exit_time=pd.Timestamp(timestamps[n_bars - 1]).to_pydatetime(),
                    entry_price=entry_price,
                    exit_price=last_exit,
                    stop_loss=signal.stop_loss,
                    take_profit=signal.take_profit,
                    units=units,
                    pnl=diff * units,
                    pnl_pips=diff * inv_pip,
                    spread_cost=spread * units,
                    mfe=mfe,
                    mae=mae,
                    regime=current_regime or "",
                    reason=signal.reason,
                    confidence=signal.confidence,
                    bars_held=bars_held,
                    status="closed",
                )
                trades.append(trade)
                self.account_balance += trade.pnl
                break  # End of data
            else:
                diff = (exit_price - entry_price) if is_long else (entry_price - exit_price)
                trade = SimulatedTrade(
                    pair=pair,
                    direction=direction,
                    entry_time=pd.Timestamp(ts).to_pydatetime(),
                    exit_time=pd.Timestamp(timestamps[exit_idx]).to_pydatetime(),
                    entry_price=entry_price,
                    exit_price=exit_price,
                    stop_loss=signal.stop_loss,
                    take_profit=signal.take_profit,
                    units=units,
                    pnl=diff * units,
                    pnl_pips=pnl_pips,
                    spread_cost=spread * units,
                    mfe=mfe,
                    mae=mae,
                    regime=current_regime or "",
                    reason=signal.reason,
                    confidence=signal.confidence,
                    bars_held=bars_held,
                    status="closed",
                )
                trades.append(trade)
                self.account_balance += trade.pnl
                i = exit_idx + 1
                continue

        return trades

    # ------------------------------------------------------------------
    # Result aggregation
    # ------------------------------------------------------------------

    def _compute_result(
        self,
        trades: list[SimulatedTrade],
        params: dict[str, Any],
    ) -> BacktestResult:
        result = BacktestResult(trades=trades, params_used=dict(params))
        if not trades:
            return result

        pnls = np.array([t.pnl for t in trades])
        result.trade_count = len(trades)
        result.total_pnl = float(pnls.sum())

        wins = pnls[pnls > 0]
        losses = pnls[pnls < 0]

        result.win_rate = len(wins) / len(pnls) if len(pnls) else 0.0
        result.avg_win = float(wins.mean()) if len(wins) else 0.0
        result.avg_loss = float(losses.mean()) if len(losses) else 0.0

        gross_profit = float(wins.sum()) if len(wins) else 0.0
        gross_loss = abs(float(losses.sum())) if len(losses) else 0.0
        result.profit_factor = (
            gross_profit / gross_loss if gross_loss > 0 else float("inf")
        )

        result.expectancy = float(pnls.mean()) if len(pnls) else 0.0
        result.avg_bars_held = float(np.mean([t.bars_held for t in trades]))
        result.avg_mfe = float(np.mean([t.mfe for t in trades]))
        result.avg_mae = float(np.mean([t.mae for t in trades]))

        # Equity curve & drawdown
        equity = pd.concat([pd.Series([self.initial_balance]), pd.Series(pnls).cumsum() + self.initial_balance]).reset_index(drop=True)
        result.equity_curve = equity
        peak = equity.cummax()
        drawdown = equity - peak
        result.max_drawdown = float(drawdown.min())
        result.max_drawdown_pct = float(
            (drawdown / peak).min() if (peak > 0).all() else 0.0
        )

        # Sharpe on per-trade returns (PnL / equity at entry), ddof=1
        equities_at_entry = np.concatenate([[self.initial_balance], self.initial_balance + np.cumsum(pnls)[:-1]])
        equities_at_entry = np.where(equities_at_entry > 0, equities_at_entry, 1.0)
        returns = pnls / equities_at_entry
        if len(returns) > 1 and returns.std(ddof=1) > 0:
            trades_per_year = 252 * 4  # conservative estimate
            result.sharpe_ratio = float(
                (returns.mean() / returns.std(ddof=1)) * np.sqrt(trades_per_year)
            )
        else:
            result.sharpe_ratio = 0.0

        return result
