"""Auto-generated strategy: session_momentum

London session momentum — trade the first strong directional move at London open
Family: breakout
Generated: 2026-03-26T07:24:45.154477+00:00
"""
from typing import Any
import pandas as pd
import numpy as np
import ta
import structlog

from strategies.base import BaseStrategy, Signal, Direction, HOLD_SIGNAL
from strategies.registry import register

log = structlog.get_logger("session_momentum")


@register
class SessionMomentumStrategy(BaseStrategy):
    """
    London session momentum — trade the first strong directional move at London open

    Indicators: ATR(14), EMA(20), RSI(14)
    Entry Logic: At London open (07:00 UTC), measure pre-London range (last 4 hours). If first 15min candle breaks range with RSI confirmation (>55 for long, <45 for short), enter in breakout direction. TP at 2x range, SL at opposite range boundary.
    """

    name = "session_momentum"
    family = "breakout"
    compatible_regimes: list[str] = ["ranging", "high_vol"]
    version = "1.0.0"

    pairs: list[str] = ['EUR_USD', 'GBP_USD', 'EUR_GBP']

    # Only active during London open
    session_hours: list[tuple[int, int]] = [(7, 8)]

    parameters: dict[str, Any] = {'pre_london_hours': 4, 'atr_period': 14, 'atr_sl_mult': 1.5, 'atr_tp_mult': 2.5, 'rsi_period': 14, 'rsi_long_thresh': 55, 'rsi_short_thresh': 45}

    parameter_bounds: dict[str, tuple[float, float]] = {'pre_london_hours': (3, 6), 'atr_period': (10, 21), 'atr_sl_mult': (1.0, 2.5), 'atr_tp_mult': (1.5, 4.0), 'rsi_period': (10, 21), 'rsi_long_thresh': (50, 65), 'rsi_short_thresh': (35, 50)}

    def required_indicators(self) -> list[str]:
        return ['ATR', 'EMA', 'RSI']

    def calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        atr_p = int(self.param("atr_period"))
        rsi_p = int(self.param("rsi_period"))

        df["atr"] = ta.volatility.AverageTrueRange(df["high"], df["low"], df["close"], window=atr_p).average_true_range()
        df["rsi"] = ta.momentum.RSIIndicator(df["close"], window=rsi_p).rsi()
        df["ema20"] = ta.trend.EMAIndicator(df["close"], window=20).ema_indicator()

        # Calculate pre-London range (Asian session high/low)
        pre_hours = int(self.param("pre_london_hours"))
        pre_bars = pre_hours * 4  # M15 bars
        df["range_high"] = df["high"].rolling(window=pre_bars).max().shift(1)
        df["range_low"] = df["low"].rolling(window=pre_bars).min().shift(1)
        df["range_size"] = df["range_high"] - df["range_low"]
        return df

    def generate_signal(self, df: pd.DataFrame, pair: str, regime: str | None = None) -> Signal:
        if len(df) < 30:
            return HOLD_SIGNAL

        row = df.iloc[-1]

        for col in ("atr", "rsi", "range_high", "range_low"):
            if pd.isna(row.get(col)):
                return HOLD_SIGNAL

        # Session gate (07:00-08:00 UTC)
        utc_hour = row.name.hour if hasattr(row.name, "hour") else (pd.Timestamp(row["timestamp"]).hour if "timestamp" in df.columns else 12)
        if not self.is_session_active(utc_hour):
            return HOLD_SIGNAL

        atr = row["atr"]
        if atr <= 0:
            return HOLD_SIGNAL
        sl_dist = atr * self.param("atr_sl_mult")
        tp_dist = atr * self.param("atr_tp_mult")

        # Breakout above pre-London range with RSI confirmation
        if (row["close"] > row["range_high"]
                and row["rsi"] > self.param("rsi_long_thresh")):
            log.info("signal_buy_momentum", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.BUY,
                entry_price=row["close"],
                stop_loss=row["close"] - sl_dist,
                take_profit=row["close"] + tp_dist,
                confidence=0.7,
                reason=f"London momentum breakout UP, RSI={row['rsi']:.0f}",
            )

        # Breakout below pre-London range
        if (row["close"] < row["range_low"]
                and row["rsi"] < self.param("rsi_short_thresh")):
            log.info("signal_sell_momentum", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.SELL,
                entry_price=row["close"],
                stop_loss=row["close"] + sl_dist,
                take_profit=row["close"] - tp_dist,
                confidence=0.7,
                reason=f"London momentum breakout DOWN, RSI={row['rsi']:.0f}",
            )

        return HOLD_SIGNAL
