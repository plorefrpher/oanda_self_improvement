"""Triple EMA crossover trend-following strategy (M15)."""
from __future__ import annotations

from typing import Any

import pandas as pd
import structlog
import ta

from strategies.base import BaseStrategy, Direction, Signal, HOLD_SIGNAL
from strategies.registry import register

log = structlog.get_logger(__name__)


@register
class EMACrossoverStrategy(BaseStrategy):
    """Trend-following triple EMA crossover on M15 candles.

    Entry logic
    -----------
    * **BUY** -- fast EMA crosses above *both* mid and slow EMA, RSI > 50,
      higher-TF bias is bullish or neutral, and session is active.
    * **SELL** -- fast EMA crosses below *both* mid and slow EMA, RSI < 50,
      higher-TF bias is bearish or neutral, and session is active.

    Stop / Target
    -------------
    ATR-based: SL = entry +/- atr_sl_mult * ATR, TP = entry +/- atr_tp_mult * ATR.
    """

    name = "ema_crossover"
    family = "trend_following"
    compatible_regimes: list[str] = ["trending_up", "trending_down"]
    version = "1.0.0"

    parameters: dict[str, Any] = {
        "fast_ema": 15,
        "mid_ema": 25,
        "slow_ema": 50,
        "rsi_period": 14,
        "atr_period": 14,
        "atr_sl_mult": 1.0,
        "atr_tp_mult": 2.0,
    }

    parameter_bounds: dict[str, tuple[float, float]] = {
        "fast_ema": (5, 30),
        "mid_ema": (15, 50),
        "slow_ema": (30, 100),
        "rsi_period": (7, 21),
        "atr_period": (7, 21),
        "atr_sl_mult": (0.5, 2.5),
        "atr_tp_mult": (1.0, 4.0),
    }

    pairs: list[str] = [
        "EUR_USD", "GBP_USD", "USD_JPY", "USD_CHF",
        "AUD_USD", "USD_CAD", "NZD_USD",
    ]

    # London + NY sessions
    session_hours: list[tuple[int, int]] = [(7, 16), (12, 21)]

    # ------------------------------------------------------------------
    # Interface
    # ------------------------------------------------------------------
    def required_indicators(self) -> list[str]:
        return ["ema_fast", "ema_mid", "ema_slow", "rsi", "atr"]

    def calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        fast = int(self.param("fast_ema"))
        mid = int(self.param("mid_ema"))
        slow = int(self.param("slow_ema"))
        rsi_p = int(self.param("rsi_period"))
        atr_p = int(self.param("atr_period"))

        df["ema_fast"] = ta.trend.EMAIndicator(df["close"], window=fast).ema_indicator()
        df["ema_mid"] = ta.trend.EMAIndicator(df["close"], window=mid).ema_indicator()
        df["ema_slow"] = ta.trend.EMAIndicator(df["close"], window=slow).ema_indicator()
        df["rsi"] = ta.momentum.RSIIndicator(df["close"], window=rsi_p).rsi()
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
        if len(df) < 3:
            return HOLD_SIGNAL

        cur = df.iloc[-1]
        prev = df.iloc[-2]

        # Session gate
        if hasattr(cur.name, "hour"):
            utc_hour = cur.name.hour
        elif "timestamp" in df.columns:
            utc_hour = pd.Timestamp(cur["timestamp"]).hour
        else:
            utc_hour = 12  # fallback
        if not self.is_session_active(utc_hour):
            return HOLD_SIGNAL

        # Need indicators present
        for col in ("ema_fast", "ema_mid", "ema_slow", "rsi", "atr"):
            if pd.isna(cur.get(col)):
                return HOLD_SIGNAL

        atr = cur["atr"]
        if atr <= 0:
            return HOLD_SIGNAL
        close = cur["close"]
        sl_mult = self.param("atr_sl_mult")
        tp_mult = self.param("atr_tp_mult")

        # --- BUY: fast crosses above mid and slow --
        fast_above_now = cur["ema_fast"] > cur["ema_mid"] and cur["ema_fast"] > cur["ema_slow"]
        fast_below_prev = prev["ema_fast"] <= prev["ema_mid"] or prev["ema_fast"] <= prev["ema_slow"]
        buy_cross = fast_above_now and fast_below_prev

        # --- SELL: fast crosses below mid and slow --
        fast_below_now = cur["ema_fast"] < cur["ema_mid"] and cur["ema_fast"] < cur["ema_slow"]
        fast_above_prev_sell = prev["ema_fast"] >= prev["ema_mid"] or prev["ema_fast"] >= prev["ema_slow"]
        sell_cross = fast_below_now and fast_above_prev_sell

        if buy_cross and cur["rsi"] > 50 and htf_bias in ("bullish", "neutral"):
            sl = close - sl_mult * atr
            tp = close + tp_mult * atr
            self._log.info("signal_buy", pair=pair, close=close, sl=sl, tp=tp)
            return Signal(
                direction=Direction.BUY,
                entry_price=close,
                stop_loss=round(sl, 5),
                take_profit=round(tp, 5),
                confidence=min(1.0, (cur["rsi"] - 50) / 30),
                reason=f"EMA cross up | RSI {cur['rsi']:.1f} | bias {htf_bias}",
            )

        if sell_cross and cur["rsi"] < 50 and htf_bias in ("bearish", "neutral"):
            sl = close + sl_mult * atr
            tp = close - tp_mult * atr
            self._log.info("signal_sell", pair=pair, close=close, sl=sl, tp=tp)
            return Signal(
                direction=Direction.SELL,
                entry_price=close,
                stop_loss=round(sl, 5),
                take_profit=round(tp, 5),
                confidence=min(1.0, (50 - cur["rsi"]) / 30),
                reason=f"EMA cross down | RSI {cur['rsi']:.1f} | bias {htf_bias}",
            )

        return HOLD_SIGNAL
