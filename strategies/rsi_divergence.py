"""Auto-generated strategy: rsi_divergence

RSI divergence strategy — price makes lower low while RSI makes higher low (bullish) or vice versa
Family: mean_reversion
Generated: 2026-03-26T07:26:58.395651+00:00
"""
from typing import Any
import pandas as pd
import numpy as np
import ta
import structlog

from strategies.base import BaseStrategy, Signal, Direction, HOLD_SIGNAL
from strategies.registry import register

log = structlog.get_logger("rsi_divergence")


@register
class RsiDivergenceStrategy(BaseStrategy):
    """
    RSI divergence strategy — price makes lower low while RSI makes higher low (bullish) or vice versa

    Indicators: RSI(14), ATR(14), EMA(50)
    Entry Logic: Detect RSI divergence over last 20 bars. Bullish divergence + price at support = long. Bearish divergence + price at resistance = short. Confirm with EMA50 direction.
    """

    name = "rsi_divergence"
    family = "mean_reversion"
    compatible_regimes: list[str] = ["ranging"]
    version = "1.0.0"

    pairs: list[str] = ['EUR_USD', 'GBP_USD', 'EUR_GBP']

    parameters: dict[str, Any] = {'rsi_period': 14, 'lookback': 20, 'ema_period': 50, 'atr_period': 14, 'atr_sl_mult': 1.5, 'atr_tp_mult': 2.5}

    parameter_bounds: dict[str, tuple[float, float]] = {'rsi_period': (10, 21), 'lookback': (15, 30), 'ema_period': (30, 80), 'atr_period': (10, 21), 'atr_sl_mult': (0.8, 2.5), 'atr_tp_mult': (1.5, 4.0)}

    def required_indicators(self) -> list[str]:
        return ['RSI', 'EMA', 'ATR']

    def calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        rsi_p = int(self.param("rsi_period"))
        ema_p = int(self.param("ema_period"))
        atr_p = int(self.param("atr_period"))

        df["rsi"] = ta.momentum.RSIIndicator(df["close"], window=rsi_p).rsi()
        df["ema"] = ta.trend.EMAIndicator(df["close"], window=ema_p).ema_indicator()
        df["atr"] = ta.volatility.AverageTrueRange(df["high"], df["low"], df["close"], window=atr_p).average_true_range()

        # Detect divergence: compare price lows/highs with RSI lows/highs
        lb = int(self.param("lookback"))
        df["price_low_roll"] = df["low"].rolling(lb).min()
        df["price_high_roll"] = df["high"].rolling(lb).max()
        df["rsi_low_roll"] = df["rsi"].rolling(lb).min()
        df["rsi_high_roll"] = df["rsi"].rolling(lb).max()

        # Bullish divergence: price makes new low but RSI doesn't
        df["bull_div"] = ((df["low"] <= df["price_low_roll"].shift(1)) & (df["rsi"] > df["rsi_low_roll"].shift(1))).fillna(False)
        # Bearish divergence: price makes new high but RSI doesn't
        df["bear_div"] = ((df["high"] >= df["price_high_roll"].shift(1)) & (df["rsi"] < df["rsi_high_roll"].shift(1))).fillna(False)
        return df

    def generate_signal(self, df: pd.DataFrame, pair: str, regime: str | None = None) -> Signal:
        if len(df) < 60:
            return HOLD_SIGNAL

        row = df.iloc[-1]
        for col in ("rsi", "atr", "ema"):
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

        # Bullish divergence + EMA support
        lookback = int(self.param("lookback"))
        rsi_at_recent_low = df["rsi"].iloc[-lookback:].min() if len(df) >= lookback else row["rsi"]
        if row.get("bull_div", False) and row["rsi"] < 35 and row["rsi"] > rsi_at_recent_low and row["close"] > row["ema"] * 0.998:
            log.info("signal_buy_div", strategy=self.name, pair=pair, close=row["close"], rsi=row["rsi"])
            return Signal(
                direction=Direction.BUY, entry_price=row["close"],
                stop_loss=row["close"] - sl_dist, take_profit=row["close"] + tp_dist,
                confidence=0.75, reason=f"RSI bullish divergence, RSI={row['rsi']:.0f}",
            )

        # Bearish divergence + EMA resistance
        rsi_at_recent_high = df["rsi"].iloc[-lookback:].max() if len(df) >= lookback else row["rsi"]
        if row.get("bear_div", False) and row["rsi"] > 65 and row["rsi"] < rsi_at_recent_high and row["close"] < row["ema"] * 1.002:
            log.info("signal_sell_div", strategy=self.name, pair=pair, close=row["close"], rsi=row["rsi"])
            return Signal(
                direction=Direction.SELL, entry_price=row["close"],
                stop_loss=row["close"] + sl_dist, take_profit=row["close"] - tp_dist,
                confidence=0.75, reason=f"RSI bearish divergence, RSI={row['rsi']:.0f}",
            )

        return HOLD_SIGNAL
