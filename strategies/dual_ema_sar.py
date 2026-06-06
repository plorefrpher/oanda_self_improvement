"""Auto-generated strategy: dual_ema_sar

Dual EMA (5/55) with Parabolic SAR confirmation — the Auslanco strategy adapted for M15
Family: trend_following
Generated: 2026-03-26T07:26:58.380228+00:00
"""
from typing import Any
import pandas as pd
import numpy as np
import ta
import structlog

from strategies.base import BaseStrategy, Signal, Direction, HOLD_SIGNAL
from strategies.registry import register

log = structlog.get_logger("dual_ema_sar")


@register
class DualEmaSarStrategy(BaseStrategy):
    """
    Dual EMA (5/55) with Parabolic SAR confirmation — the Auslanco strategy adapted for M15

    Indicators: EMA(5), EMA(55), Parabolic SAR, ATR(14)
    Entry Logic: Long when EMA5 > EMA55 and SAR is below price. Short when EMA5 < EMA55 and SAR is above price. No trade zone when EMA55 is inside high/low channel.
    """

    name = "dual_ema_sar"
    family = "trend_following"
    compatible_regimes: list[str] = ["trending_up", "trending_down"]
    version = "1.0.0"

    pairs: list[str] = ['EUR_USD', 'GBP_USD']

    parameters: dict[str, Any] = {'fast_ema': 5, 'slow_ema': 55, 'sar_step': 0.02, 'sar_max': 0.2, 'atr_period': 14, 'atr_sl_mult': 1.5, 'atr_tp_mult': 2.5}

    parameter_bounds: dict[str, tuple[float, float]] = {'fast_ema': (3, 10), 'slow_ema': (40, 80), 'sar_step': (0.01, 0.04), 'sar_max': (0.1, 0.3), 'atr_period': (10, 21), 'atr_sl_mult': (0.8, 2.5), 'atr_tp_mult': (1.5, 4.0)}

    def required_indicators(self) -> list[str]:
        return ['EMA', 'Parabolic SAR', 'ATR']

    def calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        fast = int(self.param("fast_ema"))
        slow = int(self.param("slow_ema"))
        sar_s = self.param("sar_step")
        sar_m = self.param("sar_max")
        atr_p = int(self.param("atr_period"))

        df["ema_fast"] = ta.trend.EMAIndicator(df["close"], window=fast).ema_indicator()
        df["ema_slow"] = ta.trend.EMAIndicator(df["close"], window=slow).ema_indicator()
        df["sar"] = ta.trend.PSARIndicator(df["high"], df["low"], df["close"], step=sar_s, max_step=sar_m).psar()
        df["atr"] = ta.volatility.AverageTrueRange(df["high"], df["low"], df["close"], window=atr_p).average_true_range()
        # No-trade zone: slow EMA inside high/low channel for 3 consecutive bars
        _in_ch = (df["ema_slow"] >= df["low"]) & (df["ema_slow"] <= df["high"])
        df["ema_in_channel"] = _in_ch.rolling(3, min_periods=3).min().fillna(0).astype(bool)
        return df

    def generate_signal(self, df: pd.DataFrame, pair: str, regime: str | None = None) -> Signal:
        if len(df) < 60:
            return HOLD_SIGNAL

        row = df.iloc[-1]
        for col in ("ema_fast", "ema_slow", "sar", "atr"):
            if pd.isna(row.get(col)):
                return HOLD_SIGNAL

        utc_hour = row.name.hour if hasattr(row.name, "hour") else (pd.Timestamp(row["timestamp"]).hour if "timestamp" in df.columns else 12)
        if not self.is_session_active(utc_hour):
            return HOLD_SIGNAL

        # No-trade zone
        if row.get("ema_in_channel", False):
            return HOLD_SIGNAL

        atr = row["atr"]
        if atr <= 0:
            return HOLD_SIGNAL
        sl_dist = atr * self.param("atr_sl_mult")
        tp_dist = atr * self.param("atr_tp_mult")

        prev = df.iloc[-2]

        # Long: fast > slow, SAR flips below price (crossover)
        sar_below = row["sar"] < row["close"]
        prev_sar_below = prev["sar"] < prev["close"]
        if (row["ema_fast"] > row["ema_slow"]
                and sar_below
                and not prev_sar_below):
            log.info("signal_buy", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.BUY, entry_price=row["close"],
                stop_loss=row["close"] - sl_dist, take_profit=row["close"] + tp_dist,
                confidence=0.7, reason="Dual EMA+SAR long (SAR flip)",
            )

        # Short: fast < slow, SAR flips above price (crossover)
        sar_above = row["sar"] > row["close"]
        prev_sar_above = prev["sar"] > prev["close"]
        if (row["ema_fast"] < row["ema_slow"]
                and sar_above
                and not prev_sar_above):
            log.info("signal_sell", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.SELL, entry_price=row["close"],
                stop_loss=row["close"] + sl_dist, take_profit=row["close"] - tp_dist,
                confidence=0.7, reason="Dual EMA+SAR short (SAR flip)",
            )

        return HOLD_SIGNAL
