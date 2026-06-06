"""Auto-generated strategy: bollinger_squeeze

Bollinger Band squeeze breakout — low volatility squeeze followed by expansion
Family: breakout
Generated: 2026-03-26T07:24:45.150612+00:00
"""
from typing import Any
import pandas as pd
import numpy as np
import ta
import structlog

from strategies.base import BaseStrategy, Signal, Direction, HOLD_SIGNAL
from strategies.registry import register

log = structlog.get_logger("bollinger_squeeze")


@register
class BollingerSqueezeStrategy(BaseStrategy):
    """
    Bollinger Band squeeze breakout — low volatility squeeze followed by expansion

    Indicators: Bollinger Bands(20,2), Keltner Channels(20,1.5), RSI(14), ATR(14)
    Entry Logic: Squeeze detected when BB is inside KC. Trade breakout direction when squeeze releases. Use RSI to confirm momentum direction. ATR for stops.
    """

    name = "bollinger_squeeze"
    family = "breakout"
    compatible_regimes: list[str] = ["ranging", "high_vol"]
    version = "1.0.0"

    pairs: list[str] = ['EUR_USD', 'GBP_USD', 'USD_JPY']

    parameters: dict[str, Any] = {'bb_period': 20, 'bb_std': 2.0, 'kc_period': 20, 'kc_mult': 1.5, 'rsi_period': 14, 'atr_period': 14, 'atr_sl_mult': 1.5, 'atr_tp_mult': 2.0}

    parameter_bounds: dict[str, tuple[float, float]] = {'bb_period': (15, 30), 'bb_std': (1.5, 2.5), 'kc_period': (15, 30), 'kc_mult': (1.0, 2.0), 'rsi_period': (10, 21), 'atr_period': (10, 21), 'atr_sl_mult': (0.8, 2.5), 'atr_tp_mult': (1.5, 4.0)}

    def required_indicators(self) -> list[str]:
        return ['Bollinger Bands', 'Keltner Channels', 'RSI', 'ATR']

    def calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        bb_p = int(self.param("bb_period"))
        bb_s = self.param("bb_std")
        kc_p = int(self.param("kc_period"))
        kc_m = self.param("kc_mult")
        rsi_p = int(self.param("rsi_period"))
        atr_p = int(self.param("atr_period"))

        bb = ta.volatility.BollingerBands(df["close"], window=bb_p, window_dev=bb_s)
        df["bb_upper"] = bb.bollinger_hband()
        df["bb_lower"] = bb.bollinger_lband()
        df["bb_mid"] = bb.bollinger_mavg()
        df["bb_width"] = df["bb_upper"] - df["bb_lower"]

        # Keltner Channel using EMA + ATR
        df["kc_mid"] = ta.trend.EMAIndicator(df["close"], window=kc_p).ema_indicator()
        kc_atr = ta.volatility.AverageTrueRange(df["high"], df["low"], df["close"], window=kc_p).average_true_range()
        df["kc_upper"] = df["kc_mid"] + kc_m * kc_atr
        df["kc_lower"] = df["kc_mid"] - kc_m * kc_atr

        # Squeeze: BB inside KC (fillna to avoid NaN booleans on early rows)
        df["squeeze"] = ((df["bb_lower"] > df["kc_lower"]) & (df["bb_upper"] < df["kc_upper"])).fillna(False)
        df["rsi"] = ta.momentum.RSIIndicator(df["close"], window=rsi_p).rsi()
        df["atr"] = ta.volatility.AverageTrueRange(df["high"], df["low"], df["close"], window=atr_p).average_true_range()
        return df

    def generate_signal(self, df: pd.DataFrame, pair: str, regime: str | None = None) -> Signal:
        if len(df) < 40:
            return HOLD_SIGNAL

        row = df.iloc[-1]
        prev = df.iloc[-2]

        for col in ("bb_upper", "bb_lower", "bb_mid", "rsi", "atr"):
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

        # Squeeze release: was squeezed, now not
        was_squeeze = bool(prev.get("squeeze", False))
        now_squeeze = bool(row.get("squeeze", False))

        if was_squeeze and not now_squeeze:
            # Breakout direction from RSI and price vs BB mid
            if row["close"] > row["bb_mid"] and row["rsi"] > 55:
                log.info("signal_buy_squeeze", strategy=self.name, pair=pair, close=row["close"])
                return Signal(
                    direction=Direction.BUY,
                    entry_price=row["close"],
                    stop_loss=row["close"] - sl_dist,
                    take_profit=row["close"] + tp_dist,
                    confidence=0.75,
                    reason=f"BB squeeze breakout UP, RSI={row['rsi']:.0f}",
                )
            elif row["close"] < row["bb_mid"] and row["rsi"] < 45:
                log.info("signal_sell_squeeze", strategy=self.name, pair=pair, close=row["close"])
                return Signal(
                    direction=Direction.SELL,
                    entry_price=row["close"],
                    stop_loss=row["close"] + sl_dist,
                    take_profit=row["close"] - tp_dist,
                    confidence=0.75,
                    reason=f"BB squeeze breakout DOWN, RSI={row['rsi']:.0f}",
                )

        return HOLD_SIGNAL
