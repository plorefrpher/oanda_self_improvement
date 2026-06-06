"""Auto-generated strategy: adx_breakout

ADX trend strength breakout using directional indicators
Family: breakout
Generated: 2026-03-26T09:38:05.458686+00:00
"""
from typing import Any
import pandas as pd
import numpy as np
import ta
import structlog

from strategies.base import BaseStrategy, Signal, Direction
from strategies.registry import register

log = structlog.get_logger("adx_breakout")


@register
class AdxBreakoutStrategy(BaseStrategy):
    """
    ADX trend strength breakout using directional indicators

    Indicators: ADX(14), +DI(14), -DI(14), ATR(14)
    Entry Logic: Buy when ADX > 25 AND +DI > -DI AND ADX rising. Sell when ADX > 25 AND -DI > +DI AND ADX rising. ATR for dynamic SL/TP.
    """

    name = "adx_breakout"
    family = "breakout"
    compatible_regimes: list[str] = ["ranging", "high_vol"]
    version = "1.0.0"

    pairs: list[str] = ['EUR_USD', 'GBP_USD', 'USD_JPY', 'USD_CHF']

    parameters: dict[str, Any] = {'adx_period': 14, 'adx_threshold': 25, 'di_period': 14, 'atr_period': 14, 'atr_sl_mult': 1.5, 'atr_tp_mult': 2.5}

    parameter_bounds: dict[str, tuple[float, float]] = {'adx_period': (10, 21), 'adx_threshold': (20, 35), 'di_period': (10, 21), 'atr_period': (10, 21), 'atr_sl_mult': (0.8, 2.5), 'atr_tp_mult': (1.5, 4.0)}

    def required_indicators(self) -> list[str]:
        return ['ADX', '+DI', '-DI', 'ATR']

    def calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        adx_p = int(self.param("adx_period"))
        atr_p = int(self.param("atr_period"))

        adx_ind = ta.trend.ADXIndicator(df["high"], df["low"], df["close"], window=adx_p)
        df["adx"] = adx_ind.adx()
        df["plus_di"] = adx_ind.adx_pos()
        df["minus_di"] = adx_ind.adx_neg()
        df["atr"] = ta.volatility.AverageTrueRange(df["high"], df["low"], df["close"], window=atr_p).average_true_range()
        return df

    def generate_signal(self, df: pd.DataFrame, pair: str, regime: str | None = None) -> Signal:
        from strategies.base import HOLD_SIGNAL
        if len(df) < 40:
            return HOLD_SIGNAL

        row = df.iloc[-1]
        prev = df.iloc[-2]

        if pd.isna(row.get("adx")) or pd.isna(row.get("plus_di")) or pd.isna(row.get("minus_di")) or pd.isna(row.get("atr")):
            return HOLD_SIGNAL

        if not self.is_session_active(row.name.hour if hasattr(row.name, "hour") else 12):
            return HOLD_SIGNAL

        atr = row["atr"]
        if atr <= 0:
            return HOLD_SIGNAL

        sl_dist = atr * self.param("atr_sl_mult")
        tp_dist = atr * self.param("atr_tp_mult")

        threshold = self.param("adx_threshold")
        adx_rising = row["adx"] > prev["adx"]

        # Buy: ADX > threshold AND +DI > -DI AND ADX rising
        if (row["adx"] > threshold
                and row["plus_di"] > row["minus_di"]
                and adx_rising):
            log.info("signal_buy_adx", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.BUY,
                entry_price=row["close"],
                stop_loss=row["close"] - sl_dist,
                take_profit=row["close"] + tp_dist,
                confidence=0.7,
                reason=f"ADX breakout long: ADX={row['adx']:.0f}, +DI={row['plus_di']:.0f}",
            )

        # Sell: ADX > threshold AND -DI > +DI AND ADX rising
        if (row["adx"] > threshold
                and row["minus_di"] > row["plus_di"]
                and adx_rising):
            log.info("signal_sell_adx", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.SELL,
                entry_price=row["close"],
                stop_loss=row["close"] + sl_dist,
                take_profit=row["close"] - tp_dist,
                confidence=0.7,
                reason=f"ADX breakout short: ADX={row['adx']:.0f}, -DI={row['minus_di']:.0f}",
            )

        return HOLD_SIGNAL
