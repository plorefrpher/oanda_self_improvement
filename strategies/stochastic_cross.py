"""Auto-generated strategy: stochastic_cross

Stochastic oscillator %K/%D crossover at overbought/oversold extremes
Family: mean_reversion
Generated: 2026-03-26T09:38:05.434896+00:00
"""
from typing import Any
import pandas as pd
import numpy as np
import ta
import structlog

from strategies.base import BaseStrategy, Signal, Direction
from strategies.registry import register

log = structlog.get_logger("stochastic_cross")


@register
class StochasticCrossStrategy(BaseStrategy):
    """
    Stochastic oscillator %K/%D crossover at overbought/oversold extremes

    Indicators: Stochastic(%K,%D), ATR(14)
    Entry Logic: Buy when %K crosses above %D below oversold (20). Sell when %K crosses below %D above overbought (80). ATR for dynamic SL/TP.
    """

    name = "stochastic_cross"
    family = "mean_reversion"
    compatible_regimes: list[str] = ["ranging"]
    version = "1.0.0"

    pairs: list[str] = ['EUR_USD', 'GBP_USD', 'USD_JPY']

    parameters: dict[str, Any] = {'stoch_k': 14, 'stoch_d': 3, 'stoch_smooth': 3, 'overbought': 80, 'oversold': 20, 'atr_period': 14, 'atr_sl_mult': 1.5, 'atr_tp_mult': 2.0}

    parameter_bounds: dict[str, tuple[float, float]] = {'stoch_k': (5, 21), 'stoch_d': (2, 5), 'stoch_smooth': (2, 5), 'overbought': (70, 90), 'oversold': (10, 30), 'atr_period': (10, 21), 'atr_sl_mult': (0.8, 2.5), 'atr_tp_mult': (1.5, 4.0)}

    def required_indicators(self) -> list[str]:
        return ['Stochastic', 'ATR']

    def calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        stoch_k = int(self.param("stoch_k"))
        stoch_d = int(self.param("stoch_d"))
        stoch_smooth = int(self.param("stoch_smooth"))
        atr_p = int(self.param("atr_period"))

        stoch = ta.momentum.StochasticOscillator(
            df["high"], df["low"], df["close"],
            window=stoch_k, smooth_window=stoch_smooth,
        )
        df["stoch_k"] = stoch.stoch()
        df["stoch_d"] = stoch.stoch_signal()
        df["atr"] = ta.volatility.AverageTrueRange(df["high"], df["low"], df["close"], window=atr_p).average_true_range()
        return df

    def generate_signal(self, df: pd.DataFrame, pair: str, regime: str | None = None) -> Signal:
        from strategies.base import HOLD_SIGNAL
        if len(df) < 30:
            return HOLD_SIGNAL

        row = df.iloc[-1]
        prev = df.iloc[-2]

        if pd.isna(row.get("stoch_k")) or pd.isna(row.get("stoch_d")) or pd.isna(row.get("atr")):
            return HOLD_SIGNAL

        if not self.is_session_active(row.name.hour if hasattr(row.name, "hour") else 12):
            return HOLD_SIGNAL

        atr = row["atr"]
        if atr <= 0:
            return HOLD_SIGNAL

        sl_dist = atr * self.param("atr_sl_mult")
        tp_dist = atr * self.param("atr_tp_mult")

        oversold = self.param("oversold")
        overbought = self.param("overbought")

        # Buy: %K crosses above %D below oversold
        if (row["stoch_k"] > row["stoch_d"]
                and prev["stoch_k"] <= prev["stoch_d"]
                and row["stoch_k"] < oversold):
            log.info("signal_buy_stoch", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.BUY,
                entry_price=row["close"],
                stop_loss=row["close"] - sl_dist,
                take_profit=row["close"] + tp_dist,
                confidence=0.7,
                reason=f"Stochastic cross UP in oversold, %K={row['stoch_k']:.0f}",
            )

        # Sell: %K crosses below %D above overbought
        if (row["stoch_k"] < row["stoch_d"]
                and prev["stoch_k"] >= prev["stoch_d"]
                and row["stoch_k"] > overbought):
            log.info("signal_sell_stoch", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.SELL,
                entry_price=row["close"],
                stop_loss=row["close"] + sl_dist,
                take_profit=row["close"] - tp_dist,
                confidence=0.7,
                reason=f"Stochastic cross DOWN in overbought, %K={row['stoch_k']:.0f}",
            )

        return HOLD_SIGNAL
