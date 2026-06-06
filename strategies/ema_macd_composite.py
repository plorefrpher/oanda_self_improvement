"""Auto-generated strategy: ema_macd_composite

EMA(50) defines trend, MACD provides momentum, RSI(14) filters overbought/oversold, ATR sets dynamic stops
Family: trend_following
Generated: 2026-03-26T07:24:45.134265+00:00
"""
from typing import Any
import pandas as pd
import numpy as np
import ta
import structlog

from strategies.base import BaseStrategy, Signal, Direction, HOLD_SIGNAL
from strategies.registry import register

log = structlog.get_logger("ema_macd_composite")


@register
class EmaMacdCompositeStrategy(BaseStrategy):
    """
    EMA(50) defines trend, MACD provides momentum, RSI(14) filters overbought/oversold, ATR sets dynamic stops

    Indicators: EMA(50), MACD(12,26,9), RSI(14), ATR(14)
    Entry Logic: Long when price > EMA50, MACD crosses above signal, RSI > 40 and < 70. Short when price < EMA50, MACD crosses below signal, RSI > 30 and < 60.
    """

    name = "ema_macd_composite"
    family = "trend_following"
    compatible_regimes: list[str] = ["trending_up", "trending_down"]
    version = "1.0.0"

    pairs: list[str] = ['EUR_USD', 'GBP_USD', 'USD_JPY']

    parameters: dict[str, Any] = {'ema_period': 50, 'macd_fast': 12, 'macd_slow': 26, 'macd_signal': 9, 'rsi_period': 14, 'atr_period': 14, 'atr_sl_mult': 1.5, 'atr_tp_mult': 2.5}

    parameter_bounds: dict[str, tuple[float, float]] = {'ema_period': (30, 80), 'macd_fast': (8, 16), 'macd_slow': (20, 35), 'macd_signal': (5, 12), 'rsi_period': (10, 21), 'atr_period': (10, 21), 'atr_sl_mult': (0.8, 2.5), 'atr_tp_mult': (1.5, 4.0)}

    def required_indicators(self) -> list[str]:
        return ['EMA', 'MACD', 'RSI', 'ATR']

    def calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        ema_p = int(self.param("ema_period"))
        macd_f = int(self.param("macd_fast"))
        macd_s = int(self.param("macd_slow"))
        macd_sig = int(self.param("macd_signal"))
        rsi_p = int(self.param("rsi_period"))
        atr_p = int(self.param("atr_period"))

        df["ema"] = ta.trend.EMAIndicator(df["close"], window=ema_p).ema_indicator()
        macd = ta.trend.MACD(df["close"], window_slow=macd_s, window_fast=macd_f, window_sign=macd_sig)
        df["macd"] = macd.macd()
        df["macd_signal"] = macd.macd_signal()
        df["macd_hist"] = macd.macd_diff()
        df["rsi"] = ta.momentum.RSIIndicator(df["close"], window=rsi_p).rsi()
        df["atr"] = ta.volatility.AverageTrueRange(df["high"], df["low"], df["close"], window=atr_p).average_true_range()
        return df

    def generate_signal(self, df: pd.DataFrame, pair: str, regime: str | None = None) -> Signal:
        if len(df) < 60:
            return HOLD_SIGNAL

        row = df.iloc[-1]
        prev = df.iloc[-2]

        for col in ("ema", "macd", "macd_signal", "rsi", "atr"):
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

        # Long: price > EMA, MACD crosses above signal, RSI in range
        if (row["close"] > row["ema"]
                and row["macd"] > row["macd_signal"]
                and prev["macd"] <= prev["macd_signal"]
                and 40 < row["rsi"] < 70):
            log.info("signal_buy", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.BUY,
                entry_price=row["close"],
                stop_loss=row["close"] - sl_dist,
                take_profit=row["close"] + tp_dist,
                confidence=0.7,
                reason=f"EMA+MACD long: MACD cross up, RSI={row['rsi']:.0f}",
            )

        # Short: price < EMA, MACD crosses below signal, RSI in range
        if (row["close"] < row["ema"]
                and row["macd"] < row["macd_signal"]
                and prev["macd"] >= prev["macd_signal"]
                and 30 < row["rsi"] < 60):
            log.info("signal_sell", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.SELL,
                entry_price=row["close"],
                stop_loss=row["close"] + sl_dist,
                take_profit=row["close"] - tp_dist,
                confidence=0.7,
                reason=f"EMA+MACD short: MACD cross down, RSI={row['rsi']:.0f}",
            )

        return HOLD_SIGNAL
