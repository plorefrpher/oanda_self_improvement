"""London session breakout strategy.

Identifies the Asian session range (22:00 -- 07:00 UTC) then looks for a
breakout on the London open (07:00 -- 08:00 UTC) confirmed by a full candle
close beyond the range, with RSI momentum filtering and ATR-based stops.
"""
from __future__ import annotations

from typing import Any

import pandas as pd
import structlog
import ta

from strategies.base import BaseStrategy, Direction, Signal, HOLD_SIGNAL
from strategies.registry import register

log = structlog.get_logger(__name__)


@register
class LondonBreakoutStrategy(BaseStrategy):
    name = "london_breakout"
    family = "breakout"
    compatible_regimes: list[str] = ["ranging", "high_vol"]
    version = "1.0.0"

    parameters: dict[str, Any] = {
        "atr_period": 14,
        "atr_sl_mult": 1.0,
        "atr_tp_mult": 2.0,
        "rsi_period": 14,
        "rsi_threshold": 50,  # long needs RSI > threshold, short needs RSI < threshold
        "range_buffer_pips": 3.0,  # buffer added to range high/low in pips
    }

    parameter_bounds: dict[str, tuple[float, float]] = {
        "atr_period": (7, 21),
        "atr_sl_mult": (0.5, 2.5),
        "atr_tp_mult": (1.0, 4.0),
        "rsi_period": (7, 21),
        "rsi_threshold": (40, 60),
        "range_buffer_pips": (0, 10),
    }

    pairs: list[str] = [
        "EUR_USD", "GBP_USD", "USD_JPY", "USD_CHF",
        "AUD_USD", "USD_CAD", "NZD_USD",
    ]

    # Only active during London open
    session_hours: list[tuple[int, int]] = [(7, 8)]

    # ------------------------------------------------------------------
    # Interface
    # ------------------------------------------------------------------
    def required_indicators(self) -> list[str]:
        return ["rsi", "atr", "asian_high", "asian_low"]

    def calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        rsi_p = int(self.param("rsi_period"))
        atr_p = int(self.param("atr_period"))

        df["rsi"] = ta.momentum.RSIIndicator(df["close"], window=rsi_p).rsi()
        df["atr"] = ta.volatility.AverageTrueRange(
            df["high"], df["low"], df["close"], window=atr_p
        ).average_true_range()

        # Mark Asian session range per calendar day.
        # Asian session: 22:00 previous day through 07:00 current day (UTC).
        df["asian_high"] = float("nan")
        df["asian_low"] = float("nan")

        if not hasattr(df.index, "hour"):
            return df  # can't compute without datetime index

        df["_is_asian"] = df.index.map(self._is_asian_hour)
        # Group by trading date (the date at 07:00 = London open)
        df["_trade_date"] = df.index.map(self._trading_date)

        for td, grp in df.groupby("_trade_date"):
            asian_bars = grp[grp["_is_asian"]]
            if asian_bars.empty:
                continue
            ah = asian_bars["high"].max()
            al = asian_bars["low"].min()
            mask = df["_trade_date"] == td
            df.loc[mask, "asian_high"] = ah
            df.loc[mask, "asian_low"] = al

        df.drop(columns=["_is_asian", "_trade_date"], inplace=True, errors="ignore")
        return df

    # ------------------------------------------------------------------
    # Signal generation
    # ------------------------------------------------------------------
    def generate_signal(
        self,
        df: pd.DataFrame,
        pair: str,
        regime: str | None = None,
        *,
        htf_bias: str = "neutral",
    ) -> Signal:
        if len(df) < 2:
            return HOLD_SIGNAL

        cur = df.iloc[-1]

        # Session gate (07:00-08:00 UTC only)
        if hasattr(cur.name, "hour"):
            utc_hour = cur.name.hour
        elif "timestamp" in df.columns:
            utc_hour = pd.Timestamp(cur["timestamp"]).hour
        else:
            return HOLD_SIGNAL

        if not self.is_session_active(utc_hour):
            return HOLD_SIGNAL

        for col in ("rsi", "atr", "asian_high", "asian_low"):
            if pd.isna(cur.get(col)):
                return HOLD_SIGNAL

        asian_high = cur["asian_high"]
        asian_low = cur["asian_low"]
        atr = cur["atr"]
        if atr <= 0:
            return HOLD_SIGNAL
        close = cur["close"]
        rsi = cur["rsi"]
        rsi_thresh = self.param("rsi_threshold")

        # Pip buffer (1 pip = 0.0001 for most, 0.01 for JPY pairs)
        pip_size = 0.01 if "JPY" in pair else 0.0001
        buffer = self.param("range_buffer_pips") * pip_size

        sl_mult = self.param("atr_sl_mult")
        tp_mult = self.param("atr_tp_mult")

        # BUY breakout: candle closed above asian high + buffer, RSI confirms
        if close > asian_high + buffer and rsi > rsi_thresh:
            sl = close - sl_mult * atr
            tp = close + tp_mult * atr
            self._log.info(
                "signal_buy_breakout", pair=pair, close=close,
                asian_high=asian_high, sl=sl, tp=tp,
            )
            return Signal(
                direction=Direction.BUY,
                entry_price=close,
                stop_loss=round(sl, 5),
                take_profit=round(tp, 5),
                confidence=min(1.0, (rsi - rsi_thresh) / 30),
                reason=f"London breakout UP | close {close} > asian_high {asian_high:.5f} | RSI {rsi:.1f}",
            )

        # SELL breakout: candle closed below asian low - buffer, RSI confirms
        if close < asian_low - buffer and rsi < rsi_thresh:
            sl = close + sl_mult * atr
            tp = close - tp_mult * atr
            self._log.info(
                "signal_sell_breakout", pair=pair, close=close,
                asian_low=asian_low, sl=sl, tp=tp,
            )
            return Signal(
                direction=Direction.SELL,
                entry_price=close,
                stop_loss=round(sl, 5),
                take_profit=round(tp, 5),
                confidence=min(1.0, (rsi_thresh - rsi) / 30),
                reason=f"London breakout DOWN | close {close} < asian_low {asian_low:.5f} | RSI {rsi:.1f}",
            )

        return HOLD_SIGNAL

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _is_asian_hour(ts: pd.Timestamp) -> bool:
        """Return True when *ts* falls inside the Asian session window
        (22:00 previous day -- 07:00 current day UTC)."""
        return ts.hour >= 22 or ts.hour < 7

    @staticmethod
    def _trading_date(ts: pd.Timestamp) -> str:
        """Map every timestamp to its 'London open' trading date.

        Bars from 22:00 onwards belong to the *next* calendar day's
        London session; bars before 22:00 belong to the current day.
        """
        if ts.hour >= 22:
            return (ts + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        return ts.strftime("%Y-%m-%d")
