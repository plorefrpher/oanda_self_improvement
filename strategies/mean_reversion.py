"""Mean-reversion strategy using RSI extremes and Bollinger Bands.

This strategy fires only in **ranging** regimes and looks for RSI reaching
oversold/overbought levels while price touches Bollinger Band extremes.
"""
from __future__ import annotations

from typing import Any

import pandas as pd
import structlog
import ta

from strategies.base import BaseStrategy, Direction, Signal, HOLD_SIGNAL
from strategies.registry import register

log = structlog.get_logger(__name__)


@register
class MeanReversionStrategy(BaseStrategy):
    name = "mean_reversion"
    family = "mean_reversion"
    compatible_regimes: list[str] = ["ranging"]
    version = "1.0.0"

    parameters: dict[str, Any] = {
        "rsi_period": 14,
        "rsi_oversold": 30,
        "rsi_overbought": 70,
        "bb_period": 20,
        "bb_std": 2.0,
        "atr_period": 14,
        "atr_sl_mult": 1.0,
        "atr_tp_mult": 2.0,
    }

    parameter_bounds: dict[str, tuple[float, float]] = {
        "rsi_period": (7, 21),
        "rsi_oversold": (20, 40),
        "rsi_overbought": (60, 80),
        "bb_period": (14, 30),
        "bb_std": (1.5, 3.0),
        "atr_period": (7, 21),
        "atr_sl_mult": (0.5, 2.5),
        "atr_tp_mult": (1.0, 4.0),
    }

    pairs: list[str] = [
        "EUR_USD", "GBP_USD", "USD_JPY", "USD_CHF",
        "AUD_USD", "USD_CAD", "NZD_USD",
    ]

    # Active during London + NY (mean reversion works best in liquid hours)
    session_hours: list[tuple[int, int]] = [(7, 21)]

    # ------------------------------------------------------------------
    # Interface
    # ------------------------------------------------------------------
    def required_indicators(self) -> list[str]:
        return ["rsi", "bb_upper", "bb_middle", "bb_lower", "atr"]

    def calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        rsi_p = int(self.param("rsi_period"))
        bb_p = int(self.param("bb_period"))
        bb_s = float(self.param("bb_std"))
        atr_p = int(self.param("atr_period"))

        df["rsi"] = ta.momentum.RSIIndicator(df["close"], window=rsi_p).rsi()

        bb = ta.volatility.BollingerBands(df["close"], window=bb_p, window_dev=bb_s)
        df["bb_upper"] = bb.bollinger_hband()
        df["bb_middle"] = bb.bollinger_mavg()
        df["bb_lower"] = bb.bollinger_lband()

        df["atr"] = ta.volatility.AverageTrueRange(
            df["high"], df["low"], df["close"], window=atr_p
        ).average_true_range()
        return df

    def generate_signal(
        self,
        df: pd.DataFrame,
        pair: str,
        regime: str | None = None,
        *,
        htf_bias: str = "neutral",
    ) -> Signal:
        """Generate a mean-reversion signal.

        Parameters
        ----------
        regime : str
            Must be ``"ranging"`` for this strategy to fire.
        """
        if regime is not None and regime != "ranging":
            return HOLD_SIGNAL

        if len(df) < 2:
            return HOLD_SIGNAL

        cur = df.iloc[-1]

        # Session gate
        if hasattr(cur.name, "hour"):
            utc_hour = cur.name.hour
        elif "timestamp" in df.columns:
            utc_hour = pd.Timestamp(cur["timestamp"]).hour
        else:
            utc_hour = 12
        if not self.is_session_active(utc_hour):
            return HOLD_SIGNAL

        for col in ("rsi", "bb_upper", "bb_middle", "bb_lower", "atr"):
            if pd.isna(cur.get(col)):
                return HOLD_SIGNAL

        rsi = cur["rsi"]
        close = cur["close"]
        bb_upper = cur["bb_upper"]
        bb_lower = cur["bb_lower"]
        bb_middle = cur["bb_middle"]
        atr = cur["atr"]
        if atr <= 0:
            return HOLD_SIGNAL

        oversold = self.param("rsi_oversold")
        overbought = self.param("rsi_overbought")
        sl_mult = self.param("atr_sl_mult")
        tp_mult = self.param("atr_tp_mult")

        # BUY: RSI oversold + price at or below lower Bollinger Band
        if rsi <= oversold and close <= bb_lower:
            sl = close - sl_mult * atr
            tp = bb_middle  # revert to mean
            # If mean is too close, use ATR-based TP instead
            if (tp - close) < tp_mult * atr * 0.5:
                tp = close + tp_mult * atr
            self._log.info(
                "signal_buy_mr", pair=pair, close=close,
                rsi=rsi, bb_lower=bb_lower, sl=sl, tp=tp,
            )
            return Signal(
                direction=Direction.BUY,
                entry_price=close,
                stop_loss=round(sl, 5),
                take_profit=round(tp, 5),
                confidence=min(1.0, (oversold - rsi) / 20 + 0.3),
                reason=f"Mean reversion BUY | RSI {rsi:.1f} <= {oversold} | close at BB lower",
            )

        # SELL: RSI overbought + price at or above upper Bollinger Band
        if rsi >= overbought and close >= bb_upper:
            sl = close + sl_mult * atr
            tp = bb_middle
            if (close - tp) < tp_mult * atr * 0.5:
                tp = close - tp_mult * atr
            self._log.info(
                "signal_sell_mr", pair=pair, close=close,
                rsi=rsi, bb_upper=bb_upper, sl=sl, tp=tp,
            )
            return Signal(
                direction=Direction.SELL,
                entry_price=close,
                stop_loss=round(sl, 5),
                take_profit=round(tp, 5),
                confidence=min(1.0, (rsi - overbought) / 20 + 0.3),
                reason=f"Mean reversion SELL | RSI {rsi:.1f} >= {overbought} | close at BB upper",
            )

        return HOLD_SIGNAL
