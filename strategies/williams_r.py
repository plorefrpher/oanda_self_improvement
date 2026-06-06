"""Auto-generated strategy: williams_r

Williams %R at extremes with Bollinger Band confirmation
Family: mean_reversion
Generated: 2026-03-26T09:38:05.455221+00:00
"""
from typing import Any
import pandas as pd
import numpy as np
import ta
import structlog

from strategies.base import BaseStrategy, Signal, Direction
from strategies.registry import register

log = structlog.get_logger("williams_r")


@register
class WilliamsRStrategy(BaseStrategy):
    """
    Williams %R at extremes with Bollinger Band confirmation

    Indicators: Williams %R(14), Bollinger Bands(20,2), ATR(14)
    Entry Logic: Buy when Williams %R < -80 AND price at lower BB. Sell when Williams %R > -20 AND price at upper BB. ATR for dynamic SL/TP.
    """

    name = "williams_r"
    family = "mean_reversion"
    compatible_regimes: list[str] = ["ranging"]
    version = "1.0.0"

    pairs: list[str] = ['EUR_USD', 'GBP_USD', 'EUR_GBP']

    parameters: dict[str, Any] = {'williams_period': 14, 'bb_period': 20, 'bb_std': 2.0, 'upper': -20, 'lower': -80, 'atr_period': 14, 'atr_sl_mult': 1.0, 'atr_tp_mult': 2.0}

    parameter_bounds: dict[str, tuple[float, float]] = {'williams_period': (7, 21), 'bb_period': (15, 30), 'bb_std': (1.5, 2.5), 'upper': (-30, -10), 'lower': (-90, -70), 'atr_period': (10, 21), 'atr_sl_mult': (0.5, 2.0), 'atr_tp_mult': (1.5, 4.0)}

    def required_indicators(self) -> list[str]:
        return ['Williams %R', 'Bollinger Bands', 'ATR']

    def calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        wr_p = int(self.param("williams_period"))
        bb_p = int(self.param("bb_period"))
        bb_s = self.param("bb_std")
        atr_p = int(self.param("atr_period"))

        df["williams_r"] = ta.momentum.WilliamsRIndicator(df["high"], df["low"], df["close"], lbp=wr_p).williams_r()
        bb = ta.volatility.BollingerBands(df["close"], window=bb_p, window_dev=bb_s)
        df["bb_upper"] = bb.bollinger_hband()
        df["bb_lower"] = bb.bollinger_lband()
        df["bb_mid"] = bb.bollinger_mavg()
        df["atr"] = ta.volatility.AverageTrueRange(df["high"], df["low"], df["close"], window=atr_p).average_true_range()
        return df

    def generate_signal(self, df: pd.DataFrame, pair: str, regime: str | None = None) -> Signal:
        from strategies.base import HOLD_SIGNAL
        if len(df) < 40:
            return HOLD_SIGNAL

        row = df.iloc[-1]

        for col in ("williams_r", "bb_upper", "bb_lower", "atr"):
            if pd.isna(row.get(col)):
                return HOLD_SIGNAL

        if not self.is_session_active(row.name.hour if hasattr(row.name, "hour") else 12):
            return HOLD_SIGNAL

        atr = row["atr"]
        if atr <= 0:
            return HOLD_SIGNAL

        sl_dist = atr * self.param("atr_sl_mult")
        tp_dist = atr * self.param("atr_tp_mult")

        wr_lower = self.param("lower")
        wr_upper = self.param("upper")

        # Buy: Williams %R below lower AND price at lower BB
        if (row["williams_r"] < wr_lower
                and row["close"] <= row["bb_lower"] + atr * 0.1):
            log.info("signal_buy_wr", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.BUY,
                entry_price=row["close"],
                stop_loss=row["close"] - sl_dist,
                take_profit=row["close"] + tp_dist,
                confidence=0.7,
                reason=f"Williams %R oversold + lower BB, WR={row['williams_r']:.0f}",
            )

        # Sell: Williams %R above upper AND price at upper BB
        if (row["williams_r"] > wr_upper
                and row["close"] >= row["bb_upper"] - atr * 0.1):
            log.info("signal_sell_wr", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.SELL,
                entry_price=row["close"],
                stop_loss=row["close"] + sl_dist,
                take_profit=row["close"] - tp_dist,
                confidence=0.7,
                reason=f"Williams %R overbought + upper BB, WR={row['williams_r']:.0f}",
            )

        return HOLD_SIGNAL
