"""Auto-generated strategy: oil_breakout

Oil breakout strategy using Bollinger Bands + ATR. Oil is volatile with strong breakouts.
Family: breakout
Generated: 2026-03-26T16:12:14.932275+00:00
"""
from typing import Any
import pandas as pd
import numpy as np
import ta
import structlog

from strategies.base import BaseStrategy, Signal, Direction
from strategies.registry import register

log = structlog.get_logger("oil_breakout")


@register
class OilBreakoutStrategy(BaseStrategy):
    """
    Oil breakout strategy using Bollinger Bands + ATR. Oil is volatile with strong breakouts.

    Indicators: Bollinger Bands(20,2), ATR(14), RSI(14)
    Entry Logic: Long when close breaks above upper BB with RSI > 55. Short when close breaks below lower BB with RSI < 45. ATR-based stops.
    """

    name = "oil_breakout"
    family = "breakout"
    compatible_regimes: list[str] = ["ranging", "high_vol"]
    version = "1.0.0"

    pairs: list[str] = ['BCO_USD', 'WTICO_USD']

    parameters: dict[str, Any] = {'bb_period': 20, 'bb_std': 2.0, 'rsi_period': 14, 'atr_period': 14, 'atr_sl_mult': 1.5, 'atr_tp_mult': 2.5}

    parameter_bounds: dict[str, tuple[float, float]] = {'bb_period': (15, 30), 'bb_std': (1.5, 2.5), 'rsi_period': (10, 21), 'atr_period': (10, 21), 'atr_sl_mult': (1.0, 2.5), 'atr_tp_mult': (1.5, 4.0)}

    def required_indicators(self) -> list[str]:
        return ['Bollinger Bands', 'RSI', 'ATR']

    def calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        bb_p = int(self.param("bb_period"))
        bb_s = self.param("bb_std")
        rsi_p = int(self.param("rsi_period"))
        atr_p = int(self.param("atr_period"))

        bb = ta.volatility.BollingerBands(df["close"], window=bb_p, window_dev=bb_s)
        df["bb_upper"] = bb.bollinger_hband()
        df["bb_lower"] = bb.bollinger_lband()
        df["bb_mid"] = bb.bollinger_mavg()
        df["rsi"] = ta.momentum.RSIIndicator(df["close"], window=rsi_p).rsi()
        df["atr"] = ta.volatility.AverageTrueRange(df["high"], df["low"], df["close"], window=atr_p).average_true_range()
        return df

    def generate_signal(self, df: pd.DataFrame, pair: str, regime: str | None = None) -> Signal:
        from strategies.base import HOLD_SIGNAL
        if len(df) < 40:
            return HOLD_SIGNAL

        row = df.iloc[-1]
        prev = df.iloc[-2]

        for col in ("bb_upper", "bb_lower", "rsi", "atr"):
            if pd.isna(row.get(col)):
                return HOLD_SIGNAL

        utc_hour = row.name.hour if hasattr(row.name, "hour") else 12
        if not self.is_session_active(utc_hour):
            return HOLD_SIGNAL

        atr = row["atr"]
        if atr <= 0:
            return HOLD_SIGNAL
        sl_dist = atr * self.param("atr_sl_mult")
        tp_dist = atr * self.param("atr_tp_mult")

        # Long: close breaks above upper BB with RSI > 55
        if (row["close"] > row["bb_upper"]
                and prev["close"] <= prev["bb_upper"]
                and row["rsi"] > 55):
            log.info("signal_buy", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.BUY, entry_price=row["close"],
                stop_loss=row["close"] - sl_dist, take_profit=row["close"] + tp_dist,
                confidence=0.7, reason=f"Oil BB breakout UP, RSI={row['rsi']:.0f}",
            )

        # Short: close breaks below lower BB with RSI < 45
        if (row["close"] < row["bb_lower"]
                and prev["close"] >= prev["bb_lower"]
                and row["rsi"] < 45):
            log.info("signal_sell", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.SELL, entry_price=row["close"],
                stop_loss=row["close"] + sl_dist, take_profit=row["close"] - tp_dist,
                confidence=0.7, reason=f"Oil BB breakout DOWN, RSI={row['rsi']:.0f}",
            )

        return HOLD_SIGNAL
