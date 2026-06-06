"""Auto-generated strategy: multi_tf_pullback

Multi-timeframe pullback — use H4 trend, H1 structure, M15 for entry on pullback to EMA
Family: trend_following
Generated: 2026-03-26T07:26:58.399217+00:00
"""
from typing import Any
import pandas as pd
import numpy as np
import ta
import structlog

from strategies.base import BaseStrategy, Signal, Direction, HOLD_SIGNAL
from strategies.registry import register

log = structlog.get_logger("multi_tf_pullback")


@register
class MultiTfPullbackStrategy(BaseStrategy):
    """
    Multi-timeframe pullback — use H4 trend, H1 structure, M15 for entry on pullback to EMA

    Indicators: EMA(50) on M15, EMA(20) on M15, RSI(14), ATR(14)
    Entry Logic: Determine H4 trend from last 16 M15 bars (proxy). Enter on M15 pullback to EMA20 in direction of EMA50 trend. RSI between 40-60 on pullback. ATR for SL/TP.
    """

    name = "multi_tf_pullback"
    family = "trend_following"
    compatible_regimes: list[str] = ["trending_up", "trending_down"]
    version = "1.0.0"

    pairs: list[str] = ['EUR_USD', 'GBP_USD', 'USD_JPY']

    parameters: dict[str, Any] = {'ema_trend': 50, 'ema_entry': 20, 'rsi_period': 14, 'atr_period': 14, 'atr_sl_mult': 1.5, 'atr_tp_mult': 2.5, 'rsi_pullback_low': 40, 'rsi_pullback_high': 60}

    parameter_bounds: dict[str, tuple[float, float]] = {'ema_trend': (30, 80), 'ema_entry': (10, 30), 'rsi_period': (10, 21), 'atr_period': (10, 21), 'atr_sl_mult': (0.8, 2.5), 'atr_tp_mult': (1.5, 4.0), 'rsi_pullback_low': (35, 50), 'rsi_pullback_high': (50, 65)}

    def required_indicators(self) -> list[str]:
        return ['EMA', 'RSI', 'ATR']

    def calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        ema_t = int(self.param("ema_trend"))
        ema_e = int(self.param("ema_entry"))
        rsi_p = int(self.param("rsi_period"))
        atr_p = int(self.param("atr_period"))

        df["ema_trend"] = ta.trend.EMAIndicator(df["close"], window=ema_t).ema_indicator()
        df["ema_entry"] = ta.trend.EMAIndicator(df["close"], window=ema_e).ema_indicator()
        df["rsi"] = ta.momentum.RSIIndicator(df["close"], window=rsi_p).rsi()
        df["atr"] = ta.volatility.AverageTrueRange(df["high"], df["low"], df["close"], window=atr_p).average_true_range()

        # Proxy H4 trend from EMA slope over 16 bars (4 hours of M15)
        df["ema_trend_slope"] = df["ema_trend"].diff(16)
        # Pullback detection: price touches EMA entry while trend EMA is directional
        df["at_ema_entry"] = (abs(df["close"] - df["ema_entry"]) < df["atr"] * 0.3).fillna(False)
        return df

    def generate_signal(self, df: pd.DataFrame, pair: str, regime: str | None = None) -> Signal:
        if len(df) < 60:
            return HOLD_SIGNAL

        row = df.iloc[-1]
        for col in ("ema_trend", "ema_entry", "rsi", "atr", "ema_trend_slope"):
            if pd.isna(row.get(col)):
                return HOLD_SIGNAL

        utc_hour = row.name.hour if hasattr(row.name, "hour") else (pd.Timestamp(row["timestamp"]).hour if "timestamp" in df.columns else 12)
        if not self.is_session_active(utc_hour):
            return HOLD_SIGNAL

        atr = row["atr"]
        if atr <= 0:
            return HOLD_SIGNAL
        sl_dist = atr * self.param("atr_sl_mult")
        tp_dist = atr * self.param("atr_tp_mult")

        rsi_low = self.param("rsi_pullback_low")
        rsi_high = self.param("rsi_pullback_high")

        # Long: uptrend (EMA slope positive) + pullback to EMA entry + RSI in pullback zone
        if (row.get("ema_trend_slope", 0) > 0
                and row.get("at_ema_entry", False)
                and row["close"] > row["ema_trend"]
                and rsi_low < row["rsi"] < rsi_high):
            log.info("signal_buy_pullback", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.BUY, entry_price=row["close"],
                stop_loss=row["close"] - sl_dist, take_profit=row["close"] + tp_dist,
                confidence=0.7, reason=f"Multi-TF pullback long, RSI={row['rsi']:.0f}",
            )

        # Short: downtrend + pullback to EMA entry + RSI in pullback zone
        if (row.get("ema_trend_slope", 0) < 0
                and row.get("at_ema_entry", False)
                and row["close"] < row["ema_trend"]
                and rsi_low < row["rsi"] < rsi_high):
            log.info("signal_sell_pullback", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.SELL, entry_price=row["close"],
                stop_loss=row["close"] + sl_dist, take_profit=row["close"] - tp_dist,
                confidence=0.7, reason=f"Multi-TF pullback short, RSI={row['rsi']:.0f}",
            )

        return HOLD_SIGNAL
