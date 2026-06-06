"""Auto-generated strategy: cci_trend

CCI (Commodity Channel Index) trend strategy with EMA filter
Family: trend_following
Generated: 2026-03-26T09:38:05.451273+00:00
"""
from typing import Any
import pandas as pd
import numpy as np
import ta
import structlog

from strategies.base import BaseStrategy, Signal, Direction
from strategies.registry import register

log = structlog.get_logger("cci_trend")


@register
class CciTrendStrategy(BaseStrategy):
    """
    CCI (Commodity Channel Index) trend strategy with EMA filter

    Indicators: CCI(20), EMA(50), ATR(14)
    Entry Logic: Buy when CCI crosses above +100 with price > EMA50. Sell when CCI crosses below -100 with price < EMA50. ATR for dynamic SL/TP.
    """

    name = "cci_trend"
    family = "trend_following"
    compatible_regimes: list[str] = ["trending_up", "trending_down"]
    version = "1.0.0"

    pairs: list[str] = ['EUR_USD', 'GBP_USD', 'USD_JPY', 'AUD_USD']

    parameters: dict[str, Any] = {'cci_period': 20, 'cci_upper': 100, 'cci_lower': -100, 'ema_period': 50, 'atr_period': 14, 'atr_sl_mult': 1.5, 'atr_tp_mult': 2.5}

    parameter_bounds: dict[str, tuple[float, float]] = {'cci_period': (10, 30), 'cci_upper': (80, 150), 'cci_lower': (-150, -80), 'ema_period': (30, 80), 'atr_period': (10, 21), 'atr_sl_mult': (0.8, 2.5), 'atr_tp_mult': (1.5, 4.0)}

    def required_indicators(self) -> list[str]:
        return ['CCI', 'EMA', 'ATR']

    def calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        cci_p = int(self.param("cci_period"))
        ema_p = int(self.param("ema_period"))
        atr_p = int(self.param("atr_period"))

        df["cci"] = ta.trend.CCIIndicator(df["high"], df["low"], df["close"], window=cci_p).cci()
        df["ema"] = ta.trend.EMAIndicator(df["close"], window=ema_p).ema_indicator()
        df["atr"] = ta.volatility.AverageTrueRange(df["high"], df["low"], df["close"], window=atr_p).average_true_range()
        return df

    def generate_signal(self, df: pd.DataFrame, pair: str, regime: str | None = None) -> Signal:
        from strategies.base import HOLD_SIGNAL
        if len(df) < 60:
            return HOLD_SIGNAL

        row = df.iloc[-1]
        prev = df.iloc[-2]

        if pd.isna(row.get("cci")) or pd.isna(row.get("ema")) or pd.isna(row.get("atr")):
            return HOLD_SIGNAL

        if not self.is_session_active(row.name.hour if hasattr(row.name, "hour") else 12):
            return HOLD_SIGNAL

        atr = row["atr"]
        if atr <= 0:
            return HOLD_SIGNAL

        sl_dist = atr * self.param("atr_sl_mult")
        tp_dist = atr * self.param("atr_tp_mult")

        cci_upper = self.param("cci_upper")
        cci_lower = self.param("cci_lower")

        # Buy: CCI crosses above upper with price > EMA
        if (row["cci"] > cci_upper
                and prev["cci"] <= cci_upper
                and row["close"] > row["ema"]):
            log.info("signal_buy_cci", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.BUY,
                entry_price=row["close"],
                stop_loss=row["close"] - sl_dist,
                take_profit=row["close"] + tp_dist,
                confidence=0.7,
                reason=f"CCI trend long: CCI={row['cci']:.0f} crossed above {cci_upper}",
            )

        # Sell: CCI crosses below lower with price < EMA
        if (row["cci"] < cci_lower
                and prev["cci"] >= cci_lower
                and row["close"] < row["ema"]):
            log.info("signal_sell_cci", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.SELL,
                entry_price=row["close"],
                stop_loss=row["close"] + sl_dist,
                take_profit=row["close"] - tp_dist,
                confidence=0.7,
                reason=f"CCI trend short: CCI={row['cci']:.0f} crossed below {cci_lower}",
            )

        return HOLD_SIGNAL
