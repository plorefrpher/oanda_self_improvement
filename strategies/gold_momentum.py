"""Auto-generated strategy: gold_momentum

Gold-specific momentum strategy using EMA(20) + RSI(14) + ATR(14). Gold trends strongly — wider stops (2x ATR SL, 3x ATR TP). London+NY session.
Family: trend_following
Generated: 2026-03-26T16:12:14.894383+00:00
"""
from typing import Any
import pandas as pd
import numpy as np
import ta
import structlog

from strategies.base import BaseStrategy, Signal, Direction
from strategies.registry import register

log = structlog.get_logger("gold_momentum")


@register
class GoldMomentumStrategy(BaseStrategy):
    """
    Gold-specific momentum strategy using EMA(20) + RSI(14) + ATR(14). Gold trends strongly — wider stops (2x ATR SL, 3x ATR TP). London+NY session.

    Indicators: EMA(20), RSI(14), ATR(14)
    Entry Logic: Long when price > EMA20, RSI > 50 and < 75, and close > prev close. Short when price < EMA20, RSI < 50 and > 25. Wide stops: 2x ATR SL, 3x ATR TP.
    """

    name = "gold_momentum"
    family = "trend_following"
    compatible_regimes: list[str] = ["trending_up", "trending_down"]
    version = "1.0.0"
    session_hours: list[tuple[int, int]] = [(7, 21)]

    pairs: list[str] = ['XAU_USD']

    parameters: dict[str, Any] = {'ema_period': 20, 'rsi_period': 14, 'atr_period': 14, 'atr_sl_mult': 2.0, 'atr_tp_mult': 3.0}

    parameter_bounds: dict[str, tuple[float, float]] = {'ema_period': (10, 30), 'rsi_period': (10, 21), 'atr_period': (10, 21), 'atr_sl_mult': (1.5, 3.0), 'atr_tp_mult': (2.0, 5.0)}

    def required_indicators(self) -> list[str]:
        return ['EMA', 'RSI', 'ATR']

    def calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        ema_p = int(self.param("ema_period"))
        rsi_p = int(self.param("rsi_period"))
        atr_p = int(self.param("atr_period"))

        df["ema"] = ta.trend.EMAIndicator(df["close"], window=ema_p).ema_indicator()
        df["rsi"] = ta.momentum.RSIIndicator(df["close"], window=rsi_p).rsi()
        df["atr"] = ta.volatility.AverageTrueRange(df["high"], df["low"], df["close"], window=atr_p).average_true_range()
        return df

    def generate_signal(self, df: pd.DataFrame, pair: str, regime: str | None = None) -> Signal:
        from strategies.base import HOLD_SIGNAL
        if len(df) < 30:
            return HOLD_SIGNAL

        row = df.iloc[-1]
        prev = df.iloc[-2]

        if pd.isna(row.get("ema")) or pd.isna(row.get("rsi")) or pd.isna(row.get("atr")):
            return HOLD_SIGNAL

        # Session filter
        hour = row.name.hour if hasattr(row.name, "hour") else 12
        if not self.is_session_active(hour):
            return HOLD_SIGNAL

        atr = row["atr"]
        if atr <= 0:
            return HOLD_SIGNAL
        sl_dist = atr * self.param("atr_sl_mult")
        tp_dist = atr * self.param("atr_tp_mult")

        # Long: price > EMA, RSI 50-75, momentum up
        if (row["close"] > row["ema"]
                and 50 < row["rsi"] < 75
                and row["close"] > prev["close"]):
            log.info("signal_buy", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.BUY, entry_price=row["close"],
                stop_loss=row["close"] - sl_dist, take_profit=row["close"] + tp_dist,
                confidence=0.7, reason=f"Gold momentum long, RSI={row['rsi']:.0f}",
            )

        # Short: price < EMA, RSI 25-50, momentum down
        if (row["close"] < row["ema"]
                and 25 < row["rsi"] < 50
                and row["close"] < prev["close"]):
            log.info("signal_sell", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.SELL, entry_price=row["close"],
                stop_loss=row["close"] + sl_dist, take_profit=row["close"] - tp_dist,
                confidence=0.7, reason=f"Gold momentum short, RSI={row['rsi']:.0f}",
            )

        return HOLD_SIGNAL
