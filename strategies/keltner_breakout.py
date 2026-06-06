"""Auto-generated strategy: keltner_breakout

Keltner Channel breakout strategy with RSI confirmation
Family: breakout
Generated: 2026-03-26T09:38:05.461539+00:00
"""
from typing import Any
import pandas as pd
import numpy as np
import ta
import structlog

from strategies.base import BaseStrategy, Signal, Direction
from strategies.registry import register

log = structlog.get_logger("keltner_breakout")


@register
class KeltnerBreakoutStrategy(BaseStrategy):
    """
    Keltner Channel breakout strategy with RSI confirmation

    Indicators: Keltner Channel(20,2), RSI(14), ATR(14)
    Entry Logic: Buy when close breaks above upper KC with RSI > 55. Sell when close breaks below lower KC with RSI < 45. ATR for dynamic SL/TP.
    """

    name = "keltner_breakout"
    family = "breakout"
    compatible_regimes: list[str] = ["ranging", "high_vol"]
    version = "1.0.0"

    pairs: list[str] = ['EUR_USD', 'GBP_USD', 'USD_JPY']

    parameters: dict[str, Any] = {'kc_period': 20, 'kc_mult': 2.0, 'ema_period': 20, 'atr_period': 14, 'atr_sl_mult': 1.5, 'atr_tp_mult': 2.5, 'rsi_period': 14}

    parameter_bounds: dict[str, tuple[float, float]] = {'kc_period': (10, 30), 'kc_mult': (1.0, 3.0), 'ema_period': (10, 30), 'atr_period': (10, 21), 'atr_sl_mult': (0.8, 2.5), 'atr_tp_mult': (1.5, 4.0), 'rsi_period': (10, 21)}

    def required_indicators(self) -> list[str]:
        return ['Keltner Channel', 'RSI', 'ATR']

    def calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        kc_p = int(self.param("kc_period"))
        kc_m = self.param("kc_mult")
        rsi_p = int(self.param("rsi_period"))
        atr_p = int(self.param("atr_period"))

        kc = ta.volatility.KeltnerChannel(df["high"], df["low"], df["close"], window=kc_p, window_atr=kc_p, multiplier=kc_m)
        df["kc_upper"] = kc.keltner_channel_hband()
        df["kc_lower"] = kc.keltner_channel_lband()
        df["kc_mid"] = kc.keltner_channel_mband()
        df["rsi"] = ta.momentum.RSIIndicator(df["close"], window=rsi_p).rsi()
        df["atr"] = ta.volatility.AverageTrueRange(df["high"], df["low"], df["close"], window=atr_p).average_true_range()
        return df

    def generate_signal(self, df: pd.DataFrame, pair: str, regime: str | None = None) -> Signal:
        from strategies.base import HOLD_SIGNAL
        if len(df) < 40:
            return HOLD_SIGNAL

        row = df.iloc[-1]
        prev = df.iloc[-2]

        if pd.isna(row.get("kc_upper")) or pd.isna(row.get("kc_lower")) or pd.isna(row.get("rsi")) or pd.isna(row.get("atr")):
            return HOLD_SIGNAL

        if not self.is_session_active(row.name.hour if hasattr(row.name, "hour") else 12):
            return HOLD_SIGNAL

        atr = row["atr"]
        if atr <= 0:
            return HOLD_SIGNAL

        sl_dist = atr * self.param("atr_sl_mult")
        tp_dist = atr * self.param("atr_tp_mult")

        # Buy: close breaks above upper KC with RSI > 55
        if (row["close"] > row["kc_upper"]
                and prev["close"] <= prev["kc_upper"]
                and row["rsi"] > 55):
            log.info("signal_buy_kc", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.BUY,
                entry_price=row["close"],
                stop_loss=row["close"] - sl_dist,
                take_profit=row["close"] + tp_dist,
                confidence=0.7,
                reason=f"Keltner breakout UP, RSI={row['rsi']:.0f}",
            )

        # Sell: close breaks below lower KC with RSI < 45
        if (row["close"] < row["kc_lower"]
                and prev["close"] >= prev["kc_lower"]
                and row["rsi"] < 45):
            log.info("signal_sell_kc", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.SELL,
                entry_price=row["close"],
                stop_loss=row["close"] + sl_dist,
                take_profit=row["close"] - tp_dist,
                confidence=0.7,
                reason=f"Keltner breakout DOWN, RSI={row['rsi']:.0f}",
            )

        return HOLD_SIGNAL
