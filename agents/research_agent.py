"""Research Agent — uses Claude to design and build new trading strategies.

This agent generates new strategy Python code by analyzing existing strategies,
backtest results, and market characteristics, then writing new strategy files
that follow the BaseStrategy interface.
"""
import os
import sys
import json
import subprocess
import importlib
import importlib.util
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import structlog

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db import get_session
from db.models import Strategy, ResearchQueue
from strategies.base import BaseStrategy
from strategies.registry import StrategyRegistry

log = structlog.get_logger("research_agent")

PROJECT_ROOT = Path(__file__).parent.parent
STRATEGIES_DIR = PROJECT_ROOT / "strategies"

# Strategy templates and ideas the agent can draw from
STRATEGY_IDEAS = [
    {
        "name": "ema_macd_composite",
        "family": "trend_following",
        "description": "EMA(50) defines trend, MACD provides momentum, RSI(14) filters overbought/oversold, ATR sets dynamic stops",
        "indicators": ["EMA(50)", "MACD(12,26,9)", "RSI(14)", "ATR(14)"],
        "entry_logic": "Long when price > EMA50, MACD crosses above signal, RSI > 40 and < 70. Short when price < EMA50, MACD crosses below signal, RSI > 30 and < 60.",
        "pairs": ["EUR_USD", "GBP_USD", "USD_JPY"],
    },
    {
        "name": "dual_ema_sar",
        "family": "trend_following",
        "description": "Dual EMA (5/55) with Parabolic SAR confirmation — the Auslanco strategy adapted for M15",
        "indicators": ["EMA(5)", "EMA(55)", "Parabolic SAR", "ATR(14)"],
        "entry_logic": "Long when EMA5 > EMA55 and SAR is below price. Short when EMA5 < EMA55 and SAR is above price. No trade zone when EMA55 is inside high/low channel.",
        "pairs": ["EUR_USD", "GBP_USD"],
    },
    {
        "name": "rsi_divergence",
        "family": "mean_reversion",
        "description": "RSI divergence strategy — price makes lower low while RSI makes higher low (bullish) or vice versa",
        "indicators": ["RSI(14)", "ATR(14)", "EMA(50)"],
        "entry_logic": "Detect RSI divergence over last 20 bars. Bullish divergence + price at support = long. Bearish divergence + price at resistance = short. Confirm with EMA50 direction.",
        "pairs": ["EUR_USD", "GBP_USD", "EUR_GBP"],
    },
    {
        "name": "bollinger_squeeze",
        "family": "breakout",
        "description": "Bollinger Band squeeze breakout — low volatility squeeze followed by expansion",
        "indicators": ["Bollinger Bands(20,2)", "Keltner Channels(20,1.5)", "RSI(14)", "ATR(14)"],
        "entry_logic": "Squeeze detected when BB is inside KC. Trade breakout direction when squeeze releases. Use RSI to confirm momentum direction. ATR for stops.",
        "pairs": ["EUR_USD", "GBP_USD", "USD_JPY"],
    },
    {
        "name": "ichimoku_cloud",
        "family": "trend_following",
        "description": "Ichimoku Cloud strategy adapted for M15 forex — uses cloud, tenkan/kijun cross, and chikou span",
        "indicators": ["Ichimoku(9,26,52)", "ATR(14)"],
        "entry_logic": "Long when price above cloud, tenkan crosses above kijun, chikou above price 26 bars ago. Short when opposite. Cloud thickness as trend strength filter.",
        "pairs": ["EUR_USD", "GBP_USD", "USD_JPY", "AUD_USD"],
    },
    {
        "name": "vwap_reversion",
        "family": "mean_reversion",
        "description": "VWAP-like reversion using volume-weighted typical price on M15",
        "indicators": ["VWAP approximation", "RSI(14)", "Bollinger Bands(20,2)", "ATR(14)"],
        "entry_logic": "Calculate session VWAP. Long when price drops > 1 ATR below VWAP with RSI < 35. Short when price rises > 1 ATR above VWAP with RSI > 65. TP at VWAP, SL at 1.5 ATR.",
        "pairs": ["EUR_USD", "GBP_USD"],
    },
    {
        "name": "multi_tf_pullback",
        "family": "trend_following",
        "description": "Multi-timeframe pullback — use H4 trend, H1 structure, M15 for entry on pullback to EMA",
        "indicators": ["EMA(50) on M15", "EMA(20) on M15", "RSI(14)", "ATR(14)"],
        "entry_logic": "Determine H4 trend from last 16 M15 bars (proxy). Enter on M15 pullback to EMA20 in direction of EMA50 trend. RSI between 40-60 on pullback. ATR for SL/TP.",
        "pairs": ["EUR_USD", "GBP_USD", "USD_JPY"],
    },
    {
        "name": "session_momentum",
        "family": "breakout",
        "description": "London session momentum — trade the first strong directional move at London open",
        "indicators": ["ATR(14)", "EMA(20)", "RSI(14)"],
        "entry_logic": "At London open (07:00 UTC), measure pre-London range (last 4 hours). If first 15min candle breaks range with RSI confirmation (>55 for long, <45 for short), enter in breakout direction. TP at 2x range, SL at opposite range boundary.",
        "pairs": ["EUR_USD", "GBP_USD", "EUR_GBP"],
    },
    {
        "name": "stochastic_cross",
        "family": "mean_reversion",
        "description": "Stochastic oscillator %K/%D crossover at overbought/oversold extremes",
        "indicators": ["Stochastic(%K,%D)", "ATR(14)"],
        "entry_logic": "Buy when %K crosses above %D below oversold (20). Sell when %K crosses below %D above overbought (80). ATR for dynamic SL/TP.",
        "pairs": ["EUR_USD", "GBP_USD", "USD_JPY"],
    },
    {
        "name": "cci_trend",
        "family": "trend_following",
        "description": "CCI (Commodity Channel Index) trend strategy with EMA filter",
        "indicators": ["CCI(20)", "EMA(50)", "ATR(14)"],
        "entry_logic": "Buy when CCI crosses above +100 with price > EMA50. Sell when CCI crosses below -100 with price < EMA50. ATR for dynamic SL/TP.",
        "pairs": ["EUR_USD", "GBP_USD", "USD_JPY", "AUD_USD"],
    },
    {
        "name": "williams_r",
        "family": "mean_reversion",
        "description": "Williams %R at extremes with Bollinger Band confirmation",
        "indicators": ["Williams %R(14)", "Bollinger Bands(20,2)", "ATR(14)"],
        "entry_logic": "Buy when Williams %R < -80 AND price at lower BB. Sell when Williams %R > -20 AND price at upper BB. ATR for dynamic SL/TP.",
        "pairs": ["EUR_USD", "GBP_USD", "EUR_GBP"],
    },
    {
        "name": "adx_breakout",
        "family": "breakout",
        "description": "ADX trend strength breakout using directional indicators",
        "indicators": ["ADX(14)", "+DI(14)", "-DI(14)", "ATR(14)"],
        "entry_logic": "Buy when ADX > 25 AND +DI > -DI AND ADX rising. Sell when ADX > 25 AND -DI > +DI AND ADX rising. ATR for dynamic SL/TP.",
        "pairs": ["EUR_USD", "GBP_USD", "USD_JPY", "USD_CHF"],
    },
    {
        "name": "keltner_breakout",
        "family": "breakout",
        "description": "Keltner Channel breakout strategy with RSI confirmation",
        "indicators": ["Keltner Channel(20,2)", "RSI(14)", "ATR(14)"],
        "entry_logic": "Buy when close breaks above upper KC with RSI > 55. Sell when close breaks below lower KC with RSI < 45. ATR for dynamic SL/TP.",
        "pairs": ["EUR_USD", "GBP_USD", "USD_JPY"],
    },
    {
        "name": "gold_momentum",
        "family": "trend_following",
        "description": "Gold-specific momentum strategy using EMA(20) + RSI(14) + ATR(14). Gold trends strongly — wider stops (2x ATR SL, 3x ATR TP). London+NY session.",
        "indicators": ["EMA(20)", "RSI(14)", "ATR(14)"],
        "entry_logic": "Long when price > EMA20, RSI > 50 and < 75, and close > prev close. Short when price < EMA20, RSI < 50 and > 25. Wide stops: 2x ATR SL, 3x ATR TP.",
        "pairs": ["XAU_USD"],
    },
    {
        "name": "index_trend",
        "family": "trend_following",
        "description": "Index trend-following using EMA(50) + MACD + RSI. Indices have strong trends and mean-revert less than forex.",
        "indicators": ["EMA(50)", "MACD(12,26,9)", "RSI(14)", "ATR(14)"],
        "entry_logic": "Long when price > EMA50, MACD > signal, RSI 40-70. Short when price < EMA50, MACD < signal, RSI 30-60. Full-day session for M15.",
        "pairs": ["US30_USD", "SPX500_USD", "NAS100_USD", "UK100_GBP"],
    },
    {
        "name": "oil_breakout",
        "family": "breakout",
        "description": "Oil breakout strategy using Bollinger Bands + ATR. Oil is volatile with strong breakouts.",
        "indicators": ["Bollinger Bands(20,2)", "ATR(14)", "RSI(14)"],
        "entry_logic": "Long when close breaks above upper BB with RSI > 55. Short when close breaks below lower BB with RSI < 45. ATR-based stops.",
        "pairs": ["BCO_USD", "WTICO_USD"],
    },
]

STRATEGY_TEMPLATE = '''"""Auto-generated strategy: {name}

{description}
Family: {family}
Generated: {timestamp}
"""
from typing import Any
import pandas as pd
import numpy as np
import ta
import structlog

from strategies.base import BaseStrategy, Signal, Direction

log = structlog.get_logger("{name}")


class {class_name}(BaseStrategy):
    """
    {description}

    Indicators: {indicators}
    Entry Logic: {entry_logic}
    """

    name = "{name}"
    family = "{family}"
    version = "1.0.0"

    pairs: list[str] = {pairs}

    parameters: dict[str, Any] = {default_params}

    parameter_bounds: dict[str, tuple[float, float]] = {param_bounds}

    def required_indicators(self) -> list[str]:
        return {indicator_list}

    def calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
{calculate_indicators_code}

    def generate_signal(self, df: pd.DataFrame, pair: str) -> Signal:
{generate_signal_code}
'''


def _to_class_name(snake_name: str) -> str:
    """Convert snake_case to PascalCase + Strategy suffix."""
    parts = snake_name.split("_")
    return "".join(p.capitalize() for p in parts) + "Strategy"


def _build_ema_macd_composite() -> dict:
    """Build the EMA+MACD composite strategy."""
    return {
        "default_params": {
            "ema_period": 50, "macd_fast": 12, "macd_slow": 26, "macd_signal": 9,
            "rsi_period": 14, "atr_period": 14, "atr_sl_mult": 1.5, "atr_tp_mult": 2.5,
        },
        "param_bounds": {
            "ema_period": (30, 80), "macd_fast": (8, 16), "macd_slow": (20, 35),
            "macd_signal": (5, 12), "rsi_period": (10, 21), "atr_period": (10, 21),
            "atr_sl_mult": (0.8, 2.5), "atr_tp_mult": (1.5, 4.0),
        },
        "indicator_list": ["EMA", "MACD", "RSI", "ATR"],
        "calculate_indicators_code": '''        ema_p = int(self.param("ema_period"))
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
        return df''',
        "generate_signal_code": '''        from strategies.base import HOLD_SIGNAL
        if len(df) < 60:
            return HOLD_SIGNAL

        row = df.iloc[-1]
        prev = df.iloc[-2]

        if pd.isna(row.get("ema")) or pd.isna(row.get("macd")) or pd.isna(row.get("atr")):
            return HOLD_SIGNAL

        if not self.is_session_active(row["timestamp"].hour if hasattr(row["timestamp"], "hour") else 12):
            return HOLD_SIGNAL

        atr = row["atr"]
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

        return HOLD_SIGNAL''',
    }


def _build_bollinger_squeeze() -> dict:
    """Build the Bollinger Band squeeze breakout strategy."""
    return {
        "default_params": {
            "bb_period": 20, "bb_std": 2.0, "kc_period": 20, "kc_mult": 1.5,
            "rsi_period": 14, "atr_period": 14, "atr_sl_mult": 1.5, "atr_tp_mult": 2.0,
        },
        "param_bounds": {
            "bb_period": (15, 30), "bb_std": (1.5, 2.5), "kc_period": (15, 30),
            "kc_mult": (1.0, 2.0), "rsi_period": (10, 21), "atr_period": (10, 21),
            "atr_sl_mult": (0.8, 2.5), "atr_tp_mult": (1.5, 4.0),
        },
        "indicator_list": ["Bollinger Bands", "Keltner Channels", "RSI", "ATR"],
        "calculate_indicators_code": '''        bb_p = int(self.param("bb_period"))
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

        # Squeeze: BB inside KC
        df["squeeze"] = (df["bb_lower"] > df["kc_lower"]) & (df["bb_upper"] < df["kc_upper"])
        df["rsi"] = ta.momentum.RSIIndicator(df["close"], window=rsi_p).rsi()
        df["atr"] = ta.volatility.AverageTrueRange(df["high"], df["low"], df["close"], window=atr_p).average_true_range()
        return df''',
        "generate_signal_code": '''        from strategies.base import HOLD_SIGNAL
        if len(df) < 40:
            return HOLD_SIGNAL

        row = df.iloc[-1]
        prev = df.iloc[-2]

        if pd.isna(row.get("bb_upper")) or pd.isna(row.get("atr")):
            return HOLD_SIGNAL

        if not self.is_session_active(row["timestamp"].hour if hasattr(row["timestamp"], "hour") else 12):
            return HOLD_SIGNAL

        atr = row["atr"]
        sl_dist = atr * self.param("atr_sl_mult")
        tp_dist = atr * self.param("atr_tp_mult")

        # Squeeze release: was squeezed, now not
        was_squeeze = prev.get("squeeze", False)
        now_squeeze = row.get("squeeze", False)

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

        return HOLD_SIGNAL''',
    }


def _build_session_momentum() -> dict:
    """Build the London session momentum strategy."""
    return {
        "default_params": {
            "pre_london_hours": 4, "atr_period": 14, "atr_sl_mult": 1.5,
            "atr_tp_mult": 2.5, "rsi_period": 14, "rsi_long_thresh": 55,
            "rsi_short_thresh": 45,
        },
        "param_bounds": {
            "pre_london_hours": (3, 6), "atr_period": (10, 21),
            "atr_sl_mult": (1.0, 2.5), "atr_tp_mult": (1.5, 4.0),
            "rsi_period": (10, 21), "rsi_long_thresh": (50, 65),
            "rsi_short_thresh": (35, 50),
        },
        "indicator_list": ["ATR", "EMA", "RSI"],
        "calculate_indicators_code": '''        atr_p = int(self.param("atr_period"))
        rsi_p = int(self.param("rsi_period"))

        df["atr"] = ta.volatility.AverageTrueRange(df["high"], df["low"], df["close"], window=atr_p).average_true_range()
        df["rsi"] = ta.momentum.RSIIndicator(df["close"], window=rsi_p).rsi()
        df["ema20"] = ta.trend.EMAIndicator(df["close"], window=20).ema_indicator()

        # Calculate pre-London range (Asian session high/low)
        pre_hours = int(self.param("pre_london_hours"))
        pre_bars = pre_hours * 4  # M15 bars
        df["range_high"] = df["high"].rolling(window=pre_bars).max()
        df["range_low"] = df["low"].rolling(window=pre_bars).min()
        df["range_size"] = df["range_high"] - df["range_low"]
        return df''',
        "generate_signal_code": '''        from strategies.base import HOLD_SIGNAL
        if len(df) < 30:
            return HOLD_SIGNAL

        row = df.iloc[-1]

        if pd.isna(row.get("atr")) or pd.isna(row.get("range_high")):
            return HOLD_SIGNAL

        # Only trade at London open (07:00-08:00 UTC)
        hour = row["timestamp"].hour if hasattr(row["timestamp"], "hour") else 12
        if hour < 7 or hour > 8:
            return HOLD_SIGNAL

        atr = row["atr"]
        sl_dist = atr * self.param("atr_sl_mult")
        tp_dist = atr * self.param("atr_tp_mult")

        # Breakout above pre-London range with RSI confirmation
        if (row["close"] > row["range_high"]
                and row["rsi"] > self.param("rsi_long_thresh")):
            log.info("signal_buy_momentum", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.BUY,
                entry_price=row["close"],
                stop_loss=row["close"] - sl_dist,
                take_profit=row["close"] + tp_dist,
                confidence=0.7,
                reason=f"London momentum breakout UP, RSI={row['rsi']:.0f}",
            )

        # Breakout below pre-London range
        if (row["close"] < row["range_low"]
                and row["rsi"] < self.param("rsi_short_thresh")):
            log.info("signal_sell_momentum", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.SELL,
                entry_price=row["close"],
                stop_loss=row["close"] + sl_dist,
                take_profit=row["close"] - tp_dist,
                confidence=0.7,
                reason=f"London momentum breakout DOWN, RSI={row['rsi']:.0f}",
            )

        return HOLD_SIGNAL''',
    }


# Map of strategy ideas to their code builders
def _build_dual_ema_sar() -> dict:
    """Build the Dual EMA + Parabolic SAR strategy."""
    return {
        "default_params": {
            "fast_ema": 5, "slow_ema": 55, "sar_step": 0.02, "sar_max": 0.2,
            "atr_period": 14, "atr_sl_mult": 1.5, "atr_tp_mult": 2.5,
        },
        "param_bounds": {
            "fast_ema": (3, 10), "slow_ema": (40, 80), "sar_step": (0.01, 0.04),
            "sar_max": (0.1, 0.3), "atr_period": (10, 21),
            "atr_sl_mult": (0.8, 2.5), "atr_tp_mult": (1.5, 4.0),
        },
        "indicator_list": ["EMA", "Parabolic SAR", "ATR"],
        "calculate_indicators_code": '''        fast = int(self.param("fast_ema"))
        slow = int(self.param("slow_ema"))
        sar_s = self.param("sar_step")
        sar_m = self.param("sar_max")
        atr_p = int(self.param("atr_period"))

        df["ema_fast"] = ta.trend.EMAIndicator(df["close"], window=fast).ema_indicator()
        df["ema_slow"] = ta.trend.EMAIndicator(df["close"], window=slow).ema_indicator()
        df["sar"] = ta.trend.PSARIndicator(df["high"], df["low"], df["close"], step=sar_s, max_step=sar_m).psar()
        df["atr"] = ta.volatility.AverageTrueRange(df["high"], df["low"], df["close"], window=atr_p).average_true_range()
        # No-trade zone: slow EMA inside high/low channel
        df["ema_in_channel"] = (df["ema_slow"] >= df["low"]) & (df["ema_slow"] <= df["high"])
        return df''',
        "generate_signal_code": '''        from strategies.base import HOLD_SIGNAL
        if len(df) < 60:
            return HOLD_SIGNAL

        row = df.iloc[-1]
        if pd.isna(row.get("ema_fast")) or pd.isna(row.get("sar")) or pd.isna(row.get("atr")):
            return HOLD_SIGNAL

        if not self.is_session_active(row["timestamp"].hour if hasattr(row["timestamp"], "hour") else 12):
            return HOLD_SIGNAL

        # No-trade zone
        if row.get("ema_in_channel", False):
            return HOLD_SIGNAL

        atr = row["atr"]
        sl_dist = atr * self.param("atr_sl_mult")
        tp_dist = atr * self.param("atr_tp_mult")

        # Long: fast > slow and SAR below price
        if row["ema_fast"] > row["ema_slow"] and row["sar"] < row["close"]:
            log.info("signal_buy", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.BUY, entry_price=row["close"],
                stop_loss=row["close"] - sl_dist, take_profit=row["close"] + tp_dist,
                confidence=0.7, reason=f"Dual EMA+SAR long",
            )

        # Short: fast < slow and SAR above price
        if row["ema_fast"] < row["ema_slow"] and row["sar"] > row["close"]:
            log.info("signal_sell", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.SELL, entry_price=row["close"],
                stop_loss=row["close"] + sl_dist, take_profit=row["close"] - tp_dist,
                confidence=0.7, reason=f"Dual EMA+SAR short",
            )

        return HOLD_SIGNAL''',
    }


def _build_rsi_divergence() -> dict:
    """Build the RSI divergence strategy."""
    return {
        "default_params": {
            "rsi_period": 14, "lookback": 20, "ema_period": 50,
            "atr_period": 14, "atr_sl_mult": 1.5, "atr_tp_mult": 2.5,
        },
        "param_bounds": {
            "rsi_period": (10, 21), "lookback": (15, 30), "ema_period": (30, 80),
            "atr_period": (10, 21), "atr_sl_mult": (0.8, 2.5), "atr_tp_mult": (1.5, 4.0),
        },
        "indicator_list": ["RSI", "EMA", "ATR"],
        "calculate_indicators_code": '''        rsi_p = int(self.param("rsi_period"))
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
        df["bull_div"] = (df["low"] <= df["price_low_roll"].shift(1)) & (df["rsi"] > df["rsi_low_roll"].shift(1))
        # Bearish divergence: price makes new high but RSI doesn't
        df["bear_div"] = (df["high"] >= df["price_high_roll"].shift(1)) & (df["rsi"] < df["rsi_high_roll"].shift(1))
        return df''',
        "generate_signal_code": '''        from strategies.base import HOLD_SIGNAL
        if len(df) < 60:
            return HOLD_SIGNAL

        row = df.iloc[-1]
        if pd.isna(row.get("rsi")) or pd.isna(row.get("atr")):
            return HOLD_SIGNAL

        if not self.is_session_active(row["timestamp"].hour if hasattr(row["timestamp"], "hour") else 12):
            return HOLD_SIGNAL

        atr = row["atr"]
        sl_dist = atr * self.param("atr_sl_mult")
        tp_dist = atr * self.param("atr_tp_mult")

        # Bullish divergence + EMA support
        if row.get("bull_div", False) and row["rsi"] < 40 and row["close"] > row["ema"] * 0.998:
            log.info("signal_buy_div", strategy=self.name, pair=pair, close=row["close"], rsi=row["rsi"])
            return Signal(
                direction=Direction.BUY, entry_price=row["close"],
                stop_loss=row["close"] - sl_dist, take_profit=row["close"] + tp_dist,
                confidence=0.75, reason=f"RSI bullish divergence, RSI={row['rsi']:.0f}",
            )

        # Bearish divergence + EMA resistance
        if row.get("bear_div", False) and row["rsi"] > 60 and row["close"] < row["ema"] * 1.002:
            log.info("signal_sell_div", strategy=self.name, pair=pair, close=row["close"], rsi=row["rsi"])
            return Signal(
                direction=Direction.SELL, entry_price=row["close"],
                stop_loss=row["close"] + sl_dist, take_profit=row["close"] - tp_dist,
                confidence=0.75, reason=f"RSI bearish divergence, RSI={row['rsi']:.0f}",
            )

        return HOLD_SIGNAL''',
    }


def _build_multi_tf_pullback() -> dict:
    """Build the multi-timeframe pullback strategy."""
    return {
        "default_params": {
            "ema_trend": 50, "ema_entry": 20, "rsi_period": 14,
            "atr_period": 14, "atr_sl_mult": 1.5, "atr_tp_mult": 2.5,
            "rsi_pullback_low": 40, "rsi_pullback_high": 60,
        },
        "param_bounds": {
            "ema_trend": (30, 80), "ema_entry": (10, 30), "rsi_period": (10, 21),
            "atr_period": (10, 21), "atr_sl_mult": (0.8, 2.5), "atr_tp_mult": (1.5, 4.0),
            "rsi_pullback_low": (35, 50), "rsi_pullback_high": (50, 65),
        },
        "indicator_list": ["EMA", "RSI", "ATR"],
        "calculate_indicators_code": '''        ema_t = int(self.param("ema_trend"))
        ema_e = int(self.param("ema_entry"))
        rsi_p = int(self.param("rsi_period"))
        atr_p = int(self.param("atr_period"))

        df["ema_trend"] = ta.trend.EMAIndicator(df["close"], window=ema_t).ema_indicator()
        df["ema_entry"] = ta.trend.EMAIndicator(df["close"], window=ema_e).ema_indicator()
        df["rsi"] = ta.momentum.RSIIndicator(df["close"], window=rsi_p).rsi()
        df["atr"] = ta.volatility.AverageTrueRange(df["high"], df["low"], df["close"], window=atr_p).average_true_range()

        # Proxy H4 trend from EMA slope over 16 bars (4 hours of M15)
        df["ema_trend_slope"] = df["ema_trend"].diff(16)
        # Pullback detection: price touches EMA entry while trend EMA is directional
        df["at_ema_entry"] = abs(df["close"] - df["ema_entry"]) < df["atr"] * 0.3
        return df''',
        "generate_signal_code": '''        from strategies.base import HOLD_SIGNAL
        if len(df) < 60:
            return HOLD_SIGNAL

        row = df.iloc[-1]
        if pd.isna(row.get("ema_trend")) or pd.isna(row.get("atr")):
            return HOLD_SIGNAL

        if not self.is_session_active(row["timestamp"].hour if hasattr(row["timestamp"], "hour") else 12):
            return HOLD_SIGNAL

        atr = row["atr"]
        sl_dist = atr * self.param("atr_sl_mult")
        tp_dist = atr * self.param("atr_tp_mult")

        rsi_low = self.param("rsi_pullback_low")
        rsi_high = self.param("rsi_pullback_high")

        # Long: uptrend (EMA slope positive) + pullback to EMA entry + RSI in pullback zone
        if (row.get("ema_trend_slope", 0) > 0
                and row.get("at_ema_entry", False)
                and row["close"] > row["ema_trend"]
                and rsi_low < row["rsi"] < rsi_high):
            log.info("signal_buy_pullback", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.BUY, entry_price=row["close"],
                stop_loss=row["close"] - sl_dist, take_profit=row["close"] + tp_dist,
                confidence=0.7, reason=f"Multi-TF pullback long, RSI={row['rsi']:.0f}",
            )

        # Short: downtrend + pullback to EMA entry + RSI in pullback zone
        if (row.get("ema_trend_slope", 0) < 0
                and row.get("at_ema_entry", False)
                and row["close"] < row["ema_trend"]
                and rsi_low < row["rsi"] < rsi_high):
            log.info("signal_sell_pullback", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.SELL, entry_price=row["close"],
                stop_loss=row["close"] + sl_dist, take_profit=row["close"] - tp_dist,
                confidence=0.7, reason=f"Multi-TF pullback short, RSI={row['rsi']:.0f}",
            )

        return HOLD_SIGNAL''',
    }


def _build_stochastic_cross() -> dict:
    """Build the Stochastic %K/%D crossover strategy."""
    return {
        "default_params": {
            "stoch_k": 14, "stoch_d": 3, "stoch_smooth": 3,
            "overbought": 80, "oversold": 20,
            "atr_period": 14, "atr_sl_mult": 1.5, "atr_tp_mult": 2.0,
        },
        "param_bounds": {
            "stoch_k": (5, 21), "stoch_d": (2, 5), "stoch_smooth": (2, 5),
            "overbought": (70, 90), "oversold": (10, 30),
            "atr_period": (10, 21), "atr_sl_mult": (0.8, 2.5), "atr_tp_mult": (1.5, 4.0),
        },
        "indicator_list": ["Stochastic", "ATR"],
        "calculate_indicators_code": '''        stoch_k = int(self.param("stoch_k"))
        stoch_d = int(self.param("stoch_d"))
        stoch_smooth = int(self.param("stoch_smooth"))
        atr_p = int(self.param("atr_period"))

        stoch = ta.momentum.StochasticOscillator(
            df["high"], df["low"], df["close"],
            window=stoch_k, smooth_window=stoch_d,
        )
        df["stoch_k"] = stoch.stoch()
        df["stoch_d"] = stoch.stoch_signal()
        df["atr"] = ta.volatility.AverageTrueRange(df["high"], df["low"], df["close"], window=atr_p).average_true_range()
        return df''',
        "generate_signal_code": '''        from strategies.base import HOLD_SIGNAL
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

        return HOLD_SIGNAL''',
    }


def _build_cci_trend() -> dict:
    """Build the CCI trend strategy."""
    return {
        "default_params": {
            "cci_period": 20, "cci_upper": 100, "cci_lower": -100,
            "ema_period": 50, "atr_period": 14, "atr_sl_mult": 1.5, "atr_tp_mult": 2.5,
        },
        "param_bounds": {
            "cci_period": (10, 30), "cci_upper": (80, 150), "cci_lower": (-150, -80),
            "ema_period": (30, 80), "atr_period": (10, 21),
            "atr_sl_mult": (0.8, 2.5), "atr_tp_mult": (1.5, 4.0),
        },
        "indicator_list": ["CCI", "EMA", "ATR"],
        "calculate_indicators_code": '''        cci_p = int(self.param("cci_period"))
        ema_p = int(self.param("ema_period"))
        atr_p = int(self.param("atr_period"))

        df["cci"] = ta.trend.CCIIndicator(df["high"], df["low"], df["close"], window=cci_p).cci()
        df["ema"] = ta.trend.EMAIndicator(df["close"], window=ema_p).ema_indicator()
        df["atr"] = ta.volatility.AverageTrueRange(df["high"], df["low"], df["close"], window=atr_p).average_true_range()
        return df''',
        "generate_signal_code": '''        from strategies.base import HOLD_SIGNAL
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

        return HOLD_SIGNAL''',
    }


def _build_williams_r() -> dict:
    """Build the Williams %R with Bollinger Bands strategy."""
    return {
        "default_params": {
            "williams_period": 14, "bb_period": 20, "bb_std": 2.0,
            "upper": -20, "lower": -80,
            "atr_period": 14, "atr_sl_mult": 1.0, "atr_tp_mult": 2.0,
        },
        "param_bounds": {
            "williams_period": (7, 21), "bb_period": (15, 30), "bb_std": (1.5, 2.5),
            "upper": (-30, -10), "lower": (-90, -70),
            "atr_period": (10, 21), "atr_sl_mult": (0.5, 2.0), "atr_tp_mult": (1.5, 4.0),
        },
        "indicator_list": ["Williams %R", "Bollinger Bands", "ATR"],
        "calculate_indicators_code": '''        wr_p = int(self.param("williams_period"))
        bb_p = int(self.param("bb_period"))
        bb_s = self.param("bb_std")
        atr_p = int(self.param("atr_period"))

        df["williams_r"] = ta.momentum.WilliamsRIndicator(df["high"], df["low"], df["close"], lbp=wr_p).williams_r()
        bb = ta.volatility.BollingerBands(df["close"], window=bb_p, window_dev=bb_s)
        df["bb_upper"] = bb.bollinger_hband()
        df["bb_lower"] = bb.bollinger_lband()
        df["bb_mid"] = bb.bollinger_mavg()
        df["atr"] = ta.volatility.AverageTrueRange(df["high"], df["low"], df["close"], window=atr_p).average_true_range()
        return df''',
        "generate_signal_code": '''        from strategies.base import HOLD_SIGNAL
        if len(df) < 40:
            return HOLD_SIGNAL

        row = df.iloc[-1]

        if pd.isna(row.get("williams_r")) or pd.isna(row.get("bb_upper")) or pd.isna(row.get("atr")):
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

        return HOLD_SIGNAL''',
    }


def _build_adx_breakout() -> dict:
    """Build the ADX trend strength breakout strategy."""
    return {
        "default_params": {
            "adx_period": 14, "adx_threshold": 25, "di_period": 14,
            "atr_period": 14, "atr_sl_mult": 1.5, "atr_tp_mult": 2.5,
        },
        "param_bounds": {
            "adx_period": (10, 21), "adx_threshold": (20, 35), "di_period": (10, 21),
            "atr_period": (10, 21), "atr_sl_mult": (0.8, 2.5), "atr_tp_mult": (1.5, 4.0),
        },
        "indicator_list": ["ADX", "+DI", "-DI", "ATR"],
        "calculate_indicators_code": '''        adx_p = int(self.param("adx_period"))
        atr_p = int(self.param("atr_period"))

        adx_ind = ta.trend.ADXIndicator(df["high"], df["low"], df["close"], window=adx_p)
        df["adx"] = adx_ind.adx()
        df["plus_di"] = adx_ind.adx_pos()
        df["minus_di"] = adx_ind.adx_neg()
        df["atr"] = ta.volatility.AverageTrueRange(df["high"], df["low"], df["close"], window=atr_p).average_true_range()
        return df''',
        "generate_signal_code": '''        from strategies.base import HOLD_SIGNAL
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

        return HOLD_SIGNAL''',
    }


def _build_keltner_breakout() -> dict:
    """Build the Keltner Channel breakout strategy."""
    return {
        "default_params": {
            "kc_period": 20, "kc_mult": 2.0, "ema_period": 20,
            "atr_period": 14, "atr_sl_mult": 1.5, "atr_tp_mult": 2.5,
            "rsi_period": 14,
        },
        "param_bounds": {
            "kc_period": (10, 30), "kc_mult": (1.0, 3.0), "ema_period": (10, 30),
            "atr_period": (10, 21), "atr_sl_mult": (0.8, 2.5), "atr_tp_mult": (1.5, 4.0),
            "rsi_period": (10, 21),
        },
        "indicator_list": ["Keltner Channel", "RSI", "ATR"],
        "calculate_indicators_code": '''        kc_p = int(self.param("kc_period"))
        kc_m = self.param("kc_mult")
        rsi_p = int(self.param("rsi_period"))
        atr_p = int(self.param("atr_period"))

        kc = ta.volatility.KeltnerChannel(df["high"], df["low"], df["close"], window=kc_p, window_atr=kc_p, multiplier=kc_m)
        df["kc_upper"] = kc.keltner_channel_hband()
        df["kc_lower"] = kc.keltner_channel_lband()
        df["kc_mid"] = kc.keltner_channel_mband()
        df["rsi"] = ta.momentum.RSIIndicator(df["close"], window=rsi_p).rsi()
        df["atr"] = ta.volatility.AverageTrueRange(df["high"], df["low"], df["close"], window=atr_p).average_true_range()
        return df''',
        "generate_signal_code": '''        from strategies.base import HOLD_SIGNAL
        if len(df) < 40:
            return HOLD_SIGNAL

        row = df.iloc[-1]
        prev = df.iloc[-2]

        if pd.isna(row.get("kc_upper")) or pd.isna(row.get("rsi")) or pd.isna(row.get("atr")):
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

        return HOLD_SIGNAL''',
    }


def _build_gold_momentum() -> dict:
    """Build the gold momentum strategy."""
    return {
        "default_params": {
            "ema_period": 20, "rsi_period": 14, "atr_period": 14,
            "atr_sl_mult": 2.0, "atr_tp_mult": 3.0,
        },
        "param_bounds": {
            "ema_period": (10, 30), "rsi_period": (10, 21), "atr_period": (10, 21),
            "atr_sl_mult": (1.5, 3.0), "atr_tp_mult": (2.0, 5.0),
        },
        "indicator_list": ["EMA", "RSI", "ATR"],
        "calculate_indicators_code": '''        ema_p = int(self.param("ema_period"))
        rsi_p = int(self.param("rsi_period"))
        atr_p = int(self.param("atr_period"))

        df["ema"] = ta.trend.EMAIndicator(df["close"], window=ema_p).ema_indicator()
        df["rsi"] = ta.momentum.RSIIndicator(df["close"], window=rsi_p).rsi()
        df["atr"] = ta.volatility.AverageTrueRange(df["high"], df["low"], df["close"], window=atr_p).average_true_range()
        return df''',
        "generate_signal_code": '''        from strategies.base import HOLD_SIGNAL
        if len(df) < 30:
            return HOLD_SIGNAL

        row = df.iloc[-1]
        prev = df.iloc[-2]

        if pd.isna(row.get("ema")) or pd.isna(row.get("rsi")) or pd.isna(row.get("atr")):
            return HOLD_SIGNAL

        # London + NY session: 07:00-21:00 UTC
        hour = row["timestamp"].hour if hasattr(row["timestamp"], "hour") else 12
        if hour < 7 or hour >= 21:
            return HOLD_SIGNAL

        atr = row["atr"]
        sl_dist = atr * self.param("atr_sl_mult")
        tp_dist = atr * self.param("atr_tp_mult")

        # Long: price > EMA, RSI 50-75, momentum up
        if (row["close"] > row["ema"]
                and 50 < row["rsi"] < 75
                and row["close"] > prev["close"]):
            log.info("signal_buy", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.BUY, entry_price=row["close"],
                stop_loss=row["close"] - sl_dist, take_profit=row["close"] + tp_dist,
                confidence=0.7, reason=f"Gold momentum long, RSI={row['rsi']:.0f}",
            )

        # Short: price < EMA, RSI 25-50, momentum down
        if (row["close"] < row["ema"]
                and 25 < row["rsi"] < 50
                and row["close"] < prev["close"]):
            log.info("signal_sell", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.SELL, entry_price=row["close"],
                stop_loss=row["close"] + sl_dist, take_profit=row["close"] - tp_dist,
                confidence=0.7, reason=f"Gold momentum short, RSI={row['rsi']:.0f}",
            )

        return HOLD_SIGNAL''',
    }


def _build_index_trend() -> dict:
    """Build the index trend-following strategy."""
    return {
        "default_params": {
            "ema_period": 50, "macd_fast": 12, "macd_slow": 26, "macd_signal": 9,
            "rsi_period": 14, "atr_period": 14, "atr_sl_mult": 1.5, "atr_tp_mult": 2.5,
        },
        "param_bounds": {
            "ema_period": (30, 80), "macd_fast": (8, 16), "macd_slow": (20, 35),
            "macd_signal": (5, 12), "rsi_period": (10, 21), "atr_period": (10, 21),
            "atr_sl_mult": (1.0, 2.5), "atr_tp_mult": (1.5, 4.0),
        },
        "indicator_list": ["EMA", "MACD", "RSI", "ATR"],
        "calculate_indicators_code": '''        ema_p = int(self.param("ema_period"))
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
        return df''',
        "generate_signal_code": '''        from strategies.base import HOLD_SIGNAL
        if len(df) < 60:
            return HOLD_SIGNAL

        row = df.iloc[-1]
        prev = df.iloc[-2]

        if pd.isna(row.get("ema")) or pd.isna(row.get("macd")) or pd.isna(row.get("atr")):
            return HOLD_SIGNAL

        atr = row["atr"]
        sl_dist = atr * self.param("atr_sl_mult")
        tp_dist = atr * self.param("atr_tp_mult")

        # Long: price > EMA, MACD crosses above signal, RSI in range
        if (row["close"] > row["ema"]
                and row["macd"] > row["macd_signal"]
                and prev["macd"] <= prev["macd_signal"]
                and 40 < row["rsi"] < 70):
            log.info("signal_buy", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.BUY, entry_price=row["close"],
                stop_loss=row["close"] - sl_dist, take_profit=row["close"] + tp_dist,
                confidence=0.7, reason=f"Index trend long: MACD cross up, RSI={row['rsi']:.0f}",
            )

        # Short: price < EMA, MACD crosses below signal, RSI in range
        if (row["close"] < row["ema"]
                and row["macd"] < row["macd_signal"]
                and prev["macd"] >= prev["macd_signal"]
                and 30 < row["rsi"] < 60):
            log.info("signal_sell", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.SELL, entry_price=row["close"],
                stop_loss=row["close"] + sl_dist, take_profit=row["close"] - tp_dist,
                confidence=0.7, reason=f"Index trend short: MACD cross down, RSI={row['rsi']:.0f}",
            )

        return HOLD_SIGNAL''',
    }


def _build_oil_breakout() -> dict:
    """Build the oil breakout strategy."""
    return {
        "default_params": {
            "bb_period": 20, "bb_std": 2.0, "rsi_period": 14,
            "atr_period": 14, "atr_sl_mult": 1.5, "atr_tp_mult": 2.5,
        },
        "param_bounds": {
            "bb_period": (15, 30), "bb_std": (1.5, 2.5),
            "rsi_period": (10, 21), "atr_period": (10, 21),
            "atr_sl_mult": (1.0, 2.5), "atr_tp_mult": (1.5, 4.0),
        },
        "indicator_list": ["Bollinger Bands", "RSI", "ATR"],
        "calculate_indicators_code": '''        bb_p = int(self.param("bb_period"))
        bb_s = self.param("bb_std")
        rsi_p = int(self.param("rsi_period"))
        atr_p = int(self.param("atr_period"))

        bb = ta.volatility.BollingerBands(df["close"], window=bb_p, window_dev=bb_s)
        df["bb_upper"] = bb.bollinger_hband()
        df["bb_lower"] = bb.bollinger_lband()
        df["bb_mid"] = bb.bollinger_mavg()
        df["rsi"] = ta.momentum.RSIIndicator(df["close"], window=rsi_p).rsi()
        df["atr"] = ta.volatility.AverageTrueRange(df["high"], df["low"], df["close"], window=atr_p).average_true_range()
        return df''',
        "generate_signal_code": '''        from strategies.base import HOLD_SIGNAL
        if len(df) < 40:
            return HOLD_SIGNAL

        row = df.iloc[-1]
        prev = df.iloc[-2]

        if pd.isna(row.get("bb_upper")) or pd.isna(row.get("rsi")) or pd.isna(row.get("atr")):
            return HOLD_SIGNAL

        atr = row["atr"]
        sl_dist = atr * self.param("atr_sl_mult")
        tp_dist = atr * self.param("atr_tp_mult")

        # Long: close breaks above upper BB with RSI > 55
        if (row["close"] > row["bb_upper"]
                and prev["close"] <= prev["bb_upper"]
                and row["rsi"] > 55):
            log.info("signal_buy", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.BUY, entry_price=row["close"],
                stop_loss=row["close"] - sl_dist, take_profit=row["close"] + tp_dist,
                confidence=0.7, reason=f"Oil BB breakout UP, RSI={row['rsi']:.0f}",
            )

        # Short: close breaks below lower BB with RSI < 45
        if (row["close"] < row["bb_lower"]
                and prev["close"] >= prev["bb_lower"]
                and row["rsi"] < 45):
            log.info("signal_sell", strategy=self.name, pair=pair, close=row["close"])
            return Signal(
                direction=Direction.SELL, entry_price=row["close"],
                stop_loss=row["close"] + sl_dist, take_profit=row["close"] - tp_dist,
                confidence=0.7, reason=f"Oil BB breakout DOWN, RSI={row['rsi']:.0f}",
            )

        return HOLD_SIGNAL''',
    }


STRATEGY_BUILDERS = {
    "ema_macd_composite": _build_ema_macd_composite,
    "bollinger_squeeze": _build_bollinger_squeeze,
    "session_momentum": _build_session_momentum,
    "dual_ema_sar": _build_dual_ema_sar,
    "rsi_divergence": _build_rsi_divergence,
    "multi_tf_pullback": _build_multi_tf_pullback,
    "stochastic_cross": _build_stochastic_cross,
    "cci_trend": _build_cci_trend,
    "williams_r": _build_williams_r,
    "adx_breakout": _build_adx_breakout,
    "keltner_breakout": _build_keltner_breakout,
    "gold_momentum": _build_gold_momentum,
    "index_trend": _build_index_trend,
    "oil_breakout": _build_oil_breakout,
}


def generate_strategy_file(idea: dict) -> str | None:
    """Generate a new strategy Python file from an idea definition.

    Returns the file path if successful, None otherwise.
    """
    name = idea["name"]
    class_name = _to_class_name(name)
    file_path = STRATEGIES_DIR / f"{name}.py"

    if file_path.exists():
        log.info("strategy_exists", name=name, path=str(file_path))
        return str(file_path)

    builder = STRATEGY_BUILDERS.get(name)
    if not builder:
        log.warning("no_builder", name=name)
        return None

    code_parts = builder()

    code = STRATEGY_TEMPLATE.format(
        name=name,
        class_name=class_name,
        family=idea["family"],
        description=idea["description"],
        indicators=", ".join(idea.get("indicators", [])),
        entry_logic=idea.get("entry_logic", ""),
        timestamp=datetime.now(timezone.utc).isoformat(),
        pairs=repr(idea.get("pairs", ["EUR_USD"])),
        default_params=repr(code_parts["default_params"]),
        param_bounds=repr(code_parts["param_bounds"]),
        indicator_list=repr(code_parts["indicator_list"]),
        calculate_indicators_code=code_parts["calculate_indicators_code"],
        generate_signal_code=code_parts["generate_signal_code"],
    )

    # Add the register decorator import at the top
    register_import = "from strategies.registry import register\n"
    register_decorator = f"\n@register\n"

    # Insert register import after the existing imports
    lines = code.split("\n")
    for i, line in enumerate(lines):
        if line.startswith("from strategies.base import"):
            lines.insert(i + 1, register_import.rstrip())
            break

    # Insert decorator before class definition
    code = "\n".join(lines)
    code = code.replace(f"class {class_name}", f"@register\nclass {class_name}")

    file_path.write_text(code)
    log.info("strategy_generated", name=name, path=str(file_path), family=idea["family"])
    return str(file_path)


def validate_strategy(file_path: str) -> bool:
    """Validate that a generated strategy file compiles and instantiates."""
    try:
        spec = importlib.util.spec_from_file_location("test_strat", file_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        # Find the strategy class
        for attr_name in dir(mod):
            attr = getattr(mod, attr_name)
            if (isinstance(attr, type) and issubclass(attr, BaseStrategy)
                    and attr is not BaseStrategy):
                instance = attr()
                assert instance.name
                assert instance.family
                assert instance.parameters
                assert instance.parameter_bounds
                log.info("strategy_validated", name=instance.name, path=file_path)
                return True

        log.warning("strategy_no_class", path=file_path)
        return False
    except Exception as e:
        log.error("strategy_validation_failed", path=file_path, error=str(e))
        return False


def register_strategy_in_db(name: str, family: str, pairs: list[str],
                            parameters: dict) -> int | None:
    """Register a new strategy in the database."""
    session = get_session()
    try:
        existing = session.query(Strategy).filter_by(name=name).first()
        if existing:
            log.info("strategy_already_in_db", name=name, id=existing.id)
            return existing.id

        strat = Strategy(
            name=name,
            family=family,
            lifecycle_stage="research",
        )
        strat.set_pairs(pairs)
        strat.set_parameters(parameters)
        session.add(strat)
        session.commit()
        log.info("strategy_registered_in_db", name=name, id=strat.id)
        return strat.id
    finally:
        session.close()


def build_next_strategy() -> str | None:
    """Build the next strategy from the ideas list that hasn't been built yet.

    Returns the strategy name if successful, None if all strategies are built.
    """
    for idea in STRATEGY_IDEAS:
        name = idea["name"]
        file_path = STRATEGIES_DIR / f"{name}.py"

        if file_path.exists():
            continue

        if name not in STRATEGY_BUILDERS:
            continue

        log.info("building_strategy", name=name, family=idea["family"])

        path = generate_strategy_file(idea)
        if not path:
            continue

        if validate_strategy(path):
            register_strategy_in_db(
                name=name,
                family=idea["family"],
                pairs=idea.get("pairs", ["EUR_USD"]),
                parameters=STRATEGY_BUILDERS[name]()["default_params"],
            )
            return name
        else:
            # Remove invalid file
            os.remove(path)
            log.warning("strategy_removed_invalid", name=name)

    log.info("all_strategies_built")
    return None


def get_available_ideas() -> list[dict]:
    """Get strategy ideas that haven't been built yet."""
    available = []
    for idea in STRATEGY_IDEAS:
        name = idea["name"]
        file_path = STRATEGIES_DIR / f"{name}.py"
        if not file_path.exists() and name in STRATEGY_BUILDERS:
            available.append(idea)
    return available
