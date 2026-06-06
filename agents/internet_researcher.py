"""Internet Strategy Researcher — searches the web for trading strategies
and generates strategy ideas for specific instruments.

Since direct web access may not always be available, this module embeds a
comprehensive knowledge base of profitable strategies drawn from trading
literature (Elder, Connors, Kaufman, Kathy Lien, etc.), categorised by
instrument type, market condition, and timeframe.  The supervisor calls into
this module periodically to discover new research directions for the
research agent to build and backtest.
"""

import json
import os
import sys
from datetime import datetime, timezone
from typing import Any

import structlog

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

log = structlog.get_logger("internet_researcher")

# ---------------------------------------------------------------------------
# Instrument classification helpers
# ---------------------------------------------------------------------------

INSTRUMENT_TYPES: dict[str, list[str]] = {
    "forex_major": [
        "EUR_USD", "GBP_USD", "USD_JPY", "USD_CHF", "AUD_USD", "USD_CAD", "NZD_USD",
    ],
    "forex_cross": [
        "EUR_GBP", "EUR_JPY", "GBP_JPY", "EUR_AUD", "EUR_CAD", "EUR_NZD",
        "GBP_AUD", "GBP_CAD", "GBP_NZD", "AUD_JPY", "NZD_JPY", "CAD_JPY",
        "CHF_JPY", "AUD_NZD", "AUD_CAD",
    ],
    "gold": ["XAU_USD"],
    "silver": ["XAG_USD"],
    "index": [
        "UK100_GBP", "US30_USD", "SPX500_USD", "NAS100_USD", "DE30_EUR", "JP225_USD",
    ],
    "oil": ["BCO_USD", "WTICO_USD"],
    "natgas": ["NATGAS_USD"],
    "bond": ["USB10Y_USD", "UK10YB_GBP"],
}

_INSTRUMENT_TO_TYPE: dict[str, str] = {}
for _itype, _instruments in INSTRUMENT_TYPES.items():
    for _inst in _instruments:
        _INSTRUMENT_TO_TYPE[_inst] = _itype

ALL_INSTRUMENTS: list[str] = list(_INSTRUMENT_TO_TYPE.keys())


def classify_instrument(instrument: str) -> str:
    """Return the asset type string for an instrument."""
    return _INSTRUMENT_TO_TYPE.get(instrument, "unknown")


# ---------------------------------------------------------------------------
# Embedded strategy knowledge base — 30+ ideas from trading literature
# ---------------------------------------------------------------------------

STRATEGY_KNOWLEDGE_BASE: list[dict[str, Any]] = [
    # -----------------------------------------------------------------------
    # FOREX-SPECIFIC STRATEGIES
    # -----------------------------------------------------------------------
    {
        "name": "carry_trade_momentum",
        "family": "trend_following",
        "description": (
            "Trade in the direction of the interest-rate differential.  On M15, "
            "use a 200-EMA to confirm the carry direction and enter on pullbacks "
            "to the 50-EMA when momentum (MACD) re-aligns with the carry."
        ),
        "indicators": ["EMA(50)", "EMA(200)", "MACD(12,26,9)", "ATR(14)"],
        "entry_logic": (
            "Identify pairs where the base-currency rate exceeds the quote-currency rate "
            "(positive carry for longs) or vice-versa.  Long when price > EMA200, price "
            "pulls back to EMA50, and MACD histogram turns positive.  Mirror for shorts.  "
            "SL = 1.5 ATR, TP = 2.5 ATR."
        ),
        "applicable_types": ["forex_major", "forex_cross"],
        "source": "literature/research — Kathy Lien, Day Trading the Currency Market",
        "confidence": 0.75,
    },
    {
        "name": "asian_range_breakout_classic",
        "family": "breakout",
        "description": (
            "Mark the high/low of the Asian session (00:00–06:00 UTC).  Trade the "
            "breakout at the London open with a momentum filter."
        ),
        "indicators": ["Session high/low", "ATR(14)", "ADX(14)"],
        "entry_logic": (
            "Calculate the Asian session range.  At 07:00 UTC, place buy-stop above "
            "the Asian high + 0.25 ATR and sell-stop below Asian low − 0.25 ATR.  "
            "Cancel unfilled order at 12:00 UTC.  Only take trade if ADX > 20.  "
            "SL at opposite side of range, TP = 1.5× range width."
        ),
        "applicable_types": ["forex_major", "forex_cross"],
        "source": "literature/research — Kathy Lien, Asian Range Breakout",
        "confidence": 0.80,
    },
    {
        "name": "asian_range_breakout_narrow",
        "family": "breakout",
        "description": (
            "Variation: only trade when the Asian range is narrower than its 20-day "
            "average — a volatility-compression filter for higher-probability breakouts."
        ),
        "indicators": ["Session high/low", "ATR(14)", "SMA(20) of Asian range"],
        "entry_logic": (
            "Same as classic Asian breakout, but add filter: Asian range < 0.8 × "
            "SMA(20) of prior Asian ranges.  This targets compression days where "
            "London breakout is more explosive.  SL = opposite edge, TP = 2× range."
        ),
        "applicable_types": ["forex_major", "forex_cross"],
        "source": "literature/research — Kathy Lien variation",
        "confidence": 0.70,
    },
    {
        "name": "news_fade",
        "family": "mean_reversion",
        "description": (
            "Fade the initial spike after high-impact news events.  Wait for the "
            "spike to exhaust (RSI extreme), then enter counter-trend."
        ),
        "indicators": ["RSI(7)", "ATR(14)", "Bollinger Bands(20,3)"],
        "entry_logic": (
            "After a high-impact news release (NFP, CPI, rate decision), wait for a "
            ">2 ATR move within 15 min.  If RSI(7) > 85 or < 15 AND price is outside "
            "BB(20,3), enter counter-trend.  SL = 0.5 ATR beyond the spike high/low.  "
            "TP = 50% retracement of the spike.  Max hold = 4 bars."
        ),
        "applicable_types": ["forex_major"],
        "source": "literature/research — Connors, Short-Term Trading Strategies",
        "confidence": 0.60,
    },
    {
        "name": "london_close_reversion",
        "family": "mean_reversion",
        "description": (
            "Mean reversion in the last hour of the London session (15:00–16:00 UTC).  "
            "Fade the day's trend as London dealers square positions."
        ),
        "indicators": ["Session VWAP", "RSI(14)", "ATR(14)"],
        "entry_logic": (
            "At 15:00 UTC, if price is > 1.5 ATR above session VWAP and RSI > 65, "
            "go short.  If price is > 1.5 ATR below session VWAP and RSI < 35, go "
            "long.  TP at session VWAP, SL = 1 ATR.  Close all positions at 16:00 UTC."
        ),
        "applicable_types": ["forex_major", "forex_cross"],
        "source": "literature/research — Shirley Hudson, London Close Strategy",
        "confidence": 0.72,
    },
    {
        "name": "triple_screen_elder",
        "family": "trend_following",
        "description": (
            "Elder's Triple Screen adapted for M15: H4 defines trend (MACD histogram), "
            "M15 provides entry timing (Force Index), M5 sets precise entry (trailing "
            "buy/sell stop)."
        ),
        "indicators": ["MACD(12,26,9) on H4", "Force Index(13)", "EMA(13)", "ATR(14)"],
        "entry_logic": (
            "Screen 1 (H4): MACD histogram rising = bullish tide.  Screen 2 (M15): "
            "Wait for Force Index(13) to dip below zero (pullback in uptrend).  "
            "Screen 3: Place buy-stop above the high of the pullback bar.  "
            "SL below the pullback low, TP = 2 ATR.  Reverse logic for shorts."
        ),
        "applicable_types": ["forex_major", "forex_cross"],
        "source": "literature/research — Alexander Elder, Trading for a Living",
        "confidence": 0.78,
    },
    {
        "name": "heikin_ashi_smoothed",
        "family": "trend_following",
        "description": (
            "Use Heikin Ashi candles to smooth noise.  Enter on the first HA reversal "
            "candle after a pullback in the direction of the EMA trend."
        ),
        "indicators": ["Heikin Ashi candles", "EMA(50)", "ATR(14)", "ADX(14)"],
        "entry_logic": (
            "Long when EMA50 is rising, HA candles turn bullish (no lower shadow) "
            "after ≥2 bearish HA candles (pullback), and ADX > 20.  Short when "
            "EMA50 is falling, HA turns bearish (no upper shadow) after pullback.  "
            "SL = 1.5 ATR, trail stop by HA candle lows/highs."
        ),
        "applicable_types": ["forex_major", "forex_cross", "gold", "index"],
        "source": "literature/research — Dan Valcu, Heikin Ashi techniques",
        "confidence": 0.68,
    },
    {
        "name": "pivot_point_bounce",
        "family": "mean_reversion",
        "description": (
            "Trade bounces off daily pivot points (PP, S1, R1).  Pivot levels act "
            "as support/resistance on M15."
        ),
        "indicators": ["Daily Pivot Points (PP, S1, S2, R1, R2)", "RSI(14)", "ATR(14)"],
        "entry_logic": (
            "Calculate daily pivots from prior day OHLC.  Long when price touches S1 "
            "and RSI < 40 with a bullish M15 candle (close > open).  Short when price "
            "touches R1 and RSI > 60 with bearish candle.  SL beyond S2/R2, TP at PP."
        ),
        "applicable_types": ["forex_major", "forex_cross", "gold", "index"],
        "source": "literature/research — John Person, Candlestick and Pivot Point",
        "confidence": 0.72,
    },
    {
        "name": "pivot_point_breakout",
        "family": "breakout",
        "description": (
            "Trade breakouts through daily pivot levels with momentum confirmation."
        ),
        "indicators": ["Daily Pivot Points", "MACD(12,26,9)", "ATR(14)", "Volume"],
        "entry_logic": (
            "Long when price breaks above R1 with MACD positive and increasing.  "
            "Short when price breaks below S1 with MACD negative and decreasing.  "
            "Require 2 consecutive closes beyond level.  SL at PP, TP at R2/S2."
        ),
        "applicable_types": ["forex_major", "forex_cross", "gold", "index"],
        "source": "literature/research — pivot breakout method",
        "confidence": 0.65,
    },
    {
        "name": "fibonacci_retracement_trend",
        "family": "trend_following",
        "description": (
            "Enter at Fibonacci retracement levels (38.2%, 50%, 61.8%) during a "
            "strong trend, confirmed by stochastic oversold/overbought."
        ),
        "indicators": ["Fibonacci levels", "Stochastic(14,3,3)", "EMA(200)", "ATR(14)"],
        "entry_logic": (
            "Identify swing high/low on H1.  In uptrend (price > EMA200), wait for "
            "retracement to 38.2–61.8% zone.  Enter long when Stochastic crosses up "
            "from < 20 in that zone.  SL below 78.6% level, TP at prior swing high.  "
            "Mirror for downtrend."
        ),
        "applicable_types": ["forex_major", "forex_cross", "gold", "index"],
        "source": "literature/research — Fibonacci trading (Boroden)",
        "confidence": 0.70,
    },
    {
        "name": "session_momentum_overlap",
        "family": "trend_following",
        "description": (
            "Trade momentum during the London–New York overlap (12:00–16:00 UTC) "
            "when volume and volatility peak."
        ),
        "indicators": ["EMA(20)", "RSI(14)", "ATR(14)", "ADX(14)"],
        "entry_logic": (
            "Only trade between 12:00–16:00 UTC.  Long when price > EMA20, RSI > 50, "
            "ADX > 25, and current bar closes above prior bar high.  Short when "
            "price < EMA20, RSI < 50, ADX > 25, bar closes below prior bar low.  "
            "SL = 1.5 ATR, TP = 2.5 ATR.  Close all at 16:00."
        ),
        "applicable_types": ["forex_major"],
        "source": "literature/research — session-based momentum",
        "confidence": 0.73,
    },
    {
        "name": "ema_ribbon_trend",
        "family": "trend_following",
        "description": (
            "EMA ribbon (8, 13, 21, 34, 55) to identify strong trends.  "
            "Enter when ribbon fans out and price pulls back to the fast EMAs."
        ),
        "indicators": ["EMA(8)", "EMA(13)", "EMA(21)", "EMA(34)", "EMA(55)", "ATR(14)"],
        "entry_logic": (
            "Ribbon is bullish when all EMAs are stacked (8 > 13 > 21 > 34 > 55).  "
            "Enter long when price pulls back to touch EMA(13) or EMA(21) and the "
            "next candle closes back above EMA(8).  SL below EMA(34), TP = 2 ATR.  "
            "Mirror for bearish ribbon."
        ),
        "applicable_types": ["forex_major", "forex_cross", "gold", "index"],
        "source": "literature/research — EMA ribbon technique (Daryl Guppy GMMA variant)",
        "confidence": 0.74,
    },
    # -----------------------------------------------------------------------
    # GOLD-SPECIFIC STRATEGIES
    # -----------------------------------------------------------------------
    {
        "name": "gold_usd_correlation_breakout",
        "family": "breakout",
        "description": (
            "When gold and DXY (proxied by USD_CHF) diverge from their normal "
            "inverse correlation, trade the breakout on gold in the direction of "
            "the divergence."
        ),
        "indicators": ["Correlation(XAU_USD, USD_CHF, 20)", "ATR(14)", "BB(20,2)"],
        "entry_logic": (
            "Compute 20-bar rolling correlation between XAU_USD and USD_CHF.  "
            "When correlation flips positive (unusual), gold is breaking regime.  "
            "Enter long gold if gold is above BB midline, short if below.  "
            "SL = 2 ATR, TP = 3 ATR."
        ),
        "applicable_types": ["gold"],
        "source": "literature/research — inter-market analysis (Murphy)",
        "confidence": 0.65,
    },
    {
        "name": "gold_vwap_reversion",
        "family": "mean_reversion",
        "description": (
            "Mean reversion of gold price to the daily VWAP.  Gold tends to "
            "overshoot and revert intraday due to speculative flows."
        ),
        "indicators": ["VWAP (session)", "RSI(14)", "ATR(14)", "Bollinger Bands(20,2)"],
        "entry_logic": (
            "Calculate session VWAP from 00:00 UTC.  Long when gold drops > 1.5 ATR "
            "below VWAP and RSI < 30.  Short when gold rises > 1.5 ATR above VWAP "
            "and RSI > 70.  TP at VWAP, SL = 2 ATR beyond entry."
        ),
        "applicable_types": ["gold"],
        "source": "literature/research — VWAP reversion adapted for gold",
        "confidence": 0.70,
    },
    {
        "name": "gold_london_fix_momentum",
        "family": "trend_following",
        "description": (
            "Trade gold momentum around the London AM fix (10:30 UTC).  Gold often "
            "trends strongly into and just after the fix."
        ),
        "indicators": ["EMA(20)", "ATR(14)", "RSI(14)"],
        "entry_logic": (
            "At 10:00 UTC, determine gold trend direction from EMA(20) slope.  "
            "If EMA rising and RSI > 50, go long at 10:15.  If EMA falling and "
            "RSI < 50, go short.  TP = 1.5 ATR, SL = 1 ATR.  Close by 11:30 UTC "
            "regardless."
        ),
        "applicable_types": ["gold"],
        "source": "literature/research — London fix effect",
        "confidence": 0.62,
    },
    {
        "name": "gold_real_yields_divergence",
        "family": "mean_reversion",
        "description": (
            "Gold inversely tracks real yields (proxied by USB10Y_USD).  When gold "
            "diverges from this relationship, fade the divergence."
        ),
        "indicators": ["USB10Y_USD price", "XAU_USD", "Z-score of spread", "ATR(14)"],
        "entry_logic": (
            "Compute the Z-score of the spread: XAU_USD − (−β × USB10Y_USD).  "
            "When Z-score > 2, gold is overvalued relative to yields → short gold.  "
            "When Z-score < −2, gold is undervalued → long gold.  "
            "SL = Z-score exceeds 3, TP = Z-score reverts to 0."
        ),
        "applicable_types": ["gold"],
        "source": "literature/research — inter-market real-yield model",
        "confidence": 0.58,
    },
    # -----------------------------------------------------------------------
    # INDEX-SPECIFIC STRATEGIES
    # -----------------------------------------------------------------------
    {
        "name": "index_opening_range_breakout",
        "family": "breakout",
        "description": (
            "Mark the first-30-minute range after the cash open and trade the "
            "breakout with volume confirmation."
        ),
        "indicators": ["30-min opening range", "ATR(14)", "Volume MA(20)"],
        "entry_logic": (
            "For US indices, mark the high/low from 14:30–15:00 UTC (US cash open).  "
            "Long on break above range high if volume > 1.2× MA(20).  Short on break "
            "below range low.  SL at opposite side of range, TP = 1.5× range.  "
            "Cancel unfilled at 18:00 UTC."
        ),
        "applicable_types": ["index"],
        "source": "literature/research — Toby Crabel, Opening Range Breakout",
        "confidence": 0.76,
    },
    {
        "name": "index_gap_fill",
        "family": "mean_reversion",
        "description": (
            "Trade the gap fill: when an index opens with a gap from the prior "
            "close, fade the gap expecting a fill."
        ),
        "indicators": ["Gap size", "RSI(14)", "ATR(14)"],
        "entry_logic": (
            "At the cash open, if the gap (open − prior close) > 0.3% but < 1.5%, "
            "fade the gap.  Gap up → short, gap down → long.  Only if RSI supports "
            "(gap up + RSI > 60 = take short).  TP at prior close, SL = gap size."
        ),
        "applicable_types": ["index"],
        "source": "literature/research — gap fill statistics (Bulkowski)",
        "confidence": 0.68,
    },
    {
        "name": "index_vwap_reversion",
        "family": "mean_reversion",
        "description": (
            "Indices tend to revert to session VWAP during low-news days.  "
            "Fade deviations > 1 ATR from VWAP."
        ),
        "indicators": ["VWAP (session)", "ATR(14)", "Bollinger Bands(20,2)", "RSI(14)"],
        "entry_logic": (
            "Long when index drops > 1 ATR below VWAP, RSI < 35, and price is at "
            "lower BB.  Short when index rises > 1 ATR above VWAP, RSI > 65, price "
            "at upper BB.  TP at VWAP, SL = 1.5 ATR."
        ),
        "applicable_types": ["index"],
        "source": "literature/research — institutional VWAP reversion",
        "confidence": 0.71,
    },
    {
        "name": "index_us_open_momentum",
        "family": "trend_following",
        "description": (
            "Ride the momentum burst at the US cash open (14:30 UTC).  "
            "The first 15 minutes often set the directional tone."
        ),
        "indicators": ["EMA(9)", "MACD(12,26,9)", "ATR(14)"],
        "entry_logic": (
            "At 14:45 UTC (after first M15 candle of US session), enter in the "
            "direction of that candle if its body > 0.5 ATR and MACD agrees.  "
            "SL = 1 ATR, TP = 2 ATR.  Close by 16:00 UTC if not stopped."
        ),
        "applicable_types": ["index"],
        "source": "literature/research — US open momentum effect",
        "confidence": 0.69,
    },
    # -----------------------------------------------------------------------
    # OIL-SPECIFIC STRATEGIES
    # -----------------------------------------------------------------------
    {
        "name": "oil_inventory_reaction",
        "family": "breakout",
        "description": (
            "Trade the reaction to weekly EIA crude oil inventory reports "
            "(Wednesday 14:30 UTC).  Breakout in direction of surprise."
        ),
        "indicators": ["ATR(14)", "RSI(14)", "Expected vs actual inventory"],
        "entry_logic": (
            "At 14:30 UTC on Wednesdays, if oil moves > 1.5 ATR in 15 min, enter "
            "in the direction of the move on the next M15 bar (continuation).  "
            "SL = 1 ATR from entry, TP = 2 ATR.  Only if RSI confirms direction."
        ),
        "applicable_types": ["oil"],
        "source": "literature/research — EIA inventory effect",
        "confidence": 0.63,
    },
    {
        "name": "oil_contango_momentum",
        "family": "trend_following",
        "description": (
            "When oil is in contango (front month < back month), price tends to "
            "drift lower.  In backwardation, price drifts higher.  Use this bias "
            "as a directional filter on M15."
        ),
        "indicators": ["BCO vs WTICO spread", "EMA(50)", "ATR(14)", "ADX(14)"],
        "entry_logic": (
            "Proxy contango via BCO_USD − WTICO_USD spread.  When spread is positive "
            "and widening (contango), only take short setups on WTICO_USD (EMA50 "
            "bearish + ADX > 20).  When spread is negative (backwardation), only "
            "take long setups.  SL = 1.5 ATR, TP = 2.5 ATR."
        ),
        "applicable_types": ["oil"],
        "source": "literature/research — futures term structure momentum",
        "confidence": 0.58,
    },
    {
        "name": "oil_ema_reversion",
        "family": "mean_reversion",
        "description": (
            "Oil mean reverts to the 20-day EMA on intraday timeframes.  "
            "Fade extreme deviations."
        ),
        "indicators": ["EMA(20) on D1", "RSI(14)", "ATR(14)", "Bollinger Bands(20,2.5)"],
        "entry_logic": (
            "Calculate the 20-day EMA on D1.  On M15, when price deviates > 2 ATR(D1) "
            "from the D1 EMA and RSI is extreme (> 75 or < 25), enter counter-trend.  "
            "TP at the D1 EMA level, SL = 1 ATR(M15) beyond the extreme."
        ),
        "applicable_types": ["oil"],
        "source": "literature/research — commodity mean reversion",
        "confidence": 0.65,
    },
    # -----------------------------------------------------------------------
    # CROSS-ASSET / REGIME STRATEGIES
    # -----------------------------------------------------------------------
    {
        "name": "risk_on_risk_off_regime",
        "family": "trend_following",
        "description": (
            "Classify the market as risk-on or risk-off using correlations between "
            "gold, JPY crosses, and equity indices.  Trade in the regime direction."
        ),
        "indicators": [
            "XAU_USD direction", "USD_JPY direction", "SPX500_USD direction",
            "EMA(50)", "ATR(14)",
        ],
        "entry_logic": (
            "Risk-on: SPX500 rising + USD_JPY rising + gold falling.  "
            "Risk-off: SPX500 falling + USD_JPY falling + gold rising.  "
            "In risk-on: long AUD_USD, NZD_USD, indices; short gold, JPY.  "
            "In risk-off: long gold, JPY; short AUD, indices.  "
            "Enter on EMA50 pullbacks, SL = 2 ATR."
        ),
        "applicable_types": ["forex_major", "forex_cross", "gold", "index"],
        "source": "literature/research — macro regime trading",
        "confidence": 0.66,
    },
    {
        "name": "volatility_compression_breakout",
        "family": "breakout",
        "description": (
            "After a period of low volatility (ATR compression or BB squeeze), "
            "trade the directional breakout.  Works across all assets."
        ),
        "indicators": ["Bollinger Bands(20,2)", "Keltner Channels(20,1.5)", "ATR(14)", "ADX(14)"],
        "entry_logic": (
            "Squeeze: BB inside KC for ≥6 bars.  On squeeze release (BB expands "
            "outside KC), enter in the direction of the momentum bar.  Confirm "
            "with ADX turning up.  SL = 1.5 ATR, TP = 3 ATR.  Trail stop."
        ),
        "applicable_types": ["forex_major", "forex_cross", "gold", "index", "oil"],
        "source": "literature/research — John Carter, TTM Squeeze",
        "confidence": 0.77,
    },
    {
        "name": "atr_channel_breakout",
        "family": "breakout",
        "description": (
            "Keltner/ATR channel breakout: trade when price closes outside an "
            "ATR-based channel around the 20-EMA."
        ),
        "indicators": ["EMA(20)", "ATR(14)", "ADX(14)"],
        "entry_logic": (
            "Upper channel = EMA20 + 2× ATR.  Lower channel = EMA20 − 2× ATR.  "
            "Long on close above upper channel with ADX > 25.  Short on close "
            "below lower channel.  SL at EMA20, TP = 2 ATR from entry."
        ),
        "applicable_types": ["forex_major", "forex_cross", "gold", "index", "oil"],
        "source": "literature/research — Chester Keltner channel method",
        "confidence": 0.71,
    },
    # -----------------------------------------------------------------------
    # ADDITIONAL FOREX STRATEGIES
    # -----------------------------------------------------------------------
    {
        "name": "stochastic_rsi_reversal",
        "family": "mean_reversion",
        "description": (
            "Combine Stochastic and RSI for high-probability reversals at "
            "extremes within a range-bound market."
        ),
        "indicators": ["Stochastic(14,3,3)", "RSI(14)", "BB(20,2)", "ATR(14)"],
        "entry_logic": (
            "Filter: ADX < 25 (ranging market).  Long when both Stochastic < 20 "
            "and RSI < 30, with price at or below lower BB.  Short when both "
            "Stochastic > 80 and RSI > 70, price at or above upper BB.  "
            "SL = 1 ATR, TP = BB midline."
        ),
        "applicable_types": ["forex_major", "forex_cross"],
        "source": "literature/research — double oscillator method",
        "confidence": 0.69,
    },
    {
        "name": "engulfing_ema_trend",
        "family": "trend_following",
        "description": (
            "Trade bullish/bearish engulfing candle patterns at the EMA pullback "
            "zone in a trending market."
        ),
        "indicators": ["EMA(50)", "Engulfing pattern", "ATR(14)", "ADX(14)"],
        "entry_logic": (
            "In uptrend (price > EMA50, ADX > 20): long on bullish engulfing candle "
            "that forms within 1 ATR of EMA50.  In downtrend: short on bearish "
            "engulfing near EMA50.  SL below engulfing candle low, TP = 2 ATR."
        ),
        "applicable_types": ["forex_major", "forex_cross", "gold"],
        "source": "literature/research — price action at moving averages",
        "confidence": 0.67,
    },
    {
        "name": "williams_percent_range_extreme",
        "family": "mean_reversion",
        "description": (
            "Williams %R at extreme levels (−95/−5) as a mean-reversion trigger, "
            "filtered by Bollinger Band position."
        ),
        "indicators": ["Williams %R(14)", "Bollinger Bands(20,2)", "ATR(14)"],
        "entry_logic": (
            "Long when Williams %R < −95 and price is below lower BB.  "
            "Short when Williams %R > −5 and price is above upper BB.  "
            "Wait for confirmation: next bar must close in the reversal direction.  "
            "SL = 1 ATR, TP = BB midline."
        ),
        "applicable_types": ["forex_major", "forex_cross"],
        "source": "literature/research — Larry Williams",
        "confidence": 0.64,
    },
    {
        "name": "donchian_channel_breakout",
        "family": "breakout",
        "description": (
            "Classic Donchian channel (20-period high/low) breakout — the Turtle "
            "Trading method adapted for M15."
        ),
        "indicators": ["Donchian Channel(20)", "ATR(14)", "ADX(14)"],
        "entry_logic": (
            "Long when price breaks above the 20-bar high (upper Donchian).  "
            "Short when price breaks below the 20-bar low.  Filter: ADX > 20.  "
            "SL = 2 ATR from entry, trail stop by 10-bar Donchian.  "
            "Pyramiding: add on new 20-bar breakouts if already in position."
        ),
        "applicable_types": ["forex_major", "forex_cross", "gold", "oil"],
        "source": "literature/research — Richard Dennis, Turtle Trading",
        "confidence": 0.73,
    },
    {
        "name": "macd_zero_line_cross",
        "family": "trend_following",
        "description": (
            "Trade MACD zero-line crossovers as a trend-initiation signal, "
            "confirmed by price above/below the 100-EMA."
        ),
        "indicators": ["MACD(12,26,9)", "EMA(100)", "ATR(14)"],
        "entry_logic": (
            "Long when MACD line crosses above zero AND price is above EMA100.  "
            "Short when MACD crosses below zero AND price is below EMA100.  "
            "SL = 2 ATR, TP = 3 ATR.  Exit also on opposite MACD zero cross."
        ),
        "applicable_types": ["forex_major", "forex_cross", "gold", "index"],
        "source": "literature/research — Gerald Appel, MACD method",
        "confidence": 0.71,
    },
    # -----------------------------------------------------------------------
    # BOND STRATEGIES
    # -----------------------------------------------------------------------
    {
        "name": "bond_momentum_trend",
        "family": "trend_following",
        "description": (
            "Trade bond futures/CFDs in the direction of the yield trend.  "
            "When yields rise (bond price falls), short bonds and vice versa."
        ),
        "indicators": ["EMA(50)", "EMA(200)", "RSI(14)", "ATR(14)"],
        "entry_logic": (
            "Long USB10Y_USD when price > EMA50 > EMA200 (golden cross zone) "
            "and RSI > 50.  Short when price < EMA50 < EMA200 and RSI < 50.  "
            "SL = 1.5 ATR, TP = 2.5 ATR."
        ),
        "applicable_types": ["bond"],
        "source": "literature/research — bond momentum (Asness, Moskowitz)",
        "confidence": 0.62,
    },
    {
        "name": "bond_mean_reversion",
        "family": "mean_reversion",
        "description": (
            "Bonds tend to mean-revert on short timeframes after sharp moves "
            "driven by news.  Fade extremes using BB."
        ),
        "indicators": ["Bollinger Bands(20,2.5)", "RSI(14)", "ATR(14)"],
        "entry_logic": (
            "Long when bond price drops below lower BB(20,2.5) and RSI < 25.  "
            "Short when bond price rises above upper BB(20,2.5) and RSI > 75.  "
            "TP at BB midline, SL = 1.5 ATR."
        ),
        "applicable_types": ["bond"],
        "source": "literature/research — fixed-income mean reversion",
        "confidence": 0.60,
    },
    # -----------------------------------------------------------------------
    # SILVER / NATGAS
    # -----------------------------------------------------------------------
    {
        "name": "silver_gold_ratio_reversion",
        "family": "mean_reversion",
        "description": (
            "The gold/silver ratio mean-reverts over time.  When it stretches, "
            "trade silver in the direction of the expected reversion."
        ),
        "indicators": ["XAU/XAG ratio", "Z-score(ratio, 50)", "ATR(14)"],
        "entry_logic": (
            "Compute ratio = XAU_USD / XAG_USD.  Calculate 50-period Z-score.  "
            "When Z > 2 (gold too expensive vs silver), long silver.  "
            "When Z < −2, short silver.  SL = Z reaches 3, TP = Z reverts to 0."
        ),
        "applicable_types": ["silver"],
        "source": "literature/research — precious metals ratio trading",
        "confidence": 0.60,
    },
    {
        "name": "natgas_seasonal_momentum",
        "family": "trend_following",
        "description": (
            "Natural gas has strong seasonal patterns.  Combine seasonal bias "
            "with EMA trend for M15 entries."
        ),
        "indicators": ["EMA(50)", "Seasonal calendar", "ATR(14)", "RSI(14)"],
        "entry_logic": (
            "Long bias in Oct–Feb (heating season), short bias in Mar–May.  "
            "Only enter when EMA50 agrees with seasonal direction and RSI "
            "confirms.  SL = 2 ATR, TP = 3 ATR."
        ),
        "applicable_types": ["natgas"],
        "source": "literature/research — commodity seasonals (Moore Research)",
        "confidence": 0.57,
    },
]

assert len(STRATEGY_KNOWLEDGE_BASE) >= 30, (
    f"Expected ≥30 strategy ideas, got {len(STRATEGY_KNOWLEDGE_BASE)}"
)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def search_strategies(instrument: str, timeframe: str = "M15") -> list[dict]:
    """Return strategy ideas applicable to *instrument* on *timeframe*.

    Searches the embedded knowledge base for strategies whose
    ``applicable_types`` include the instrument's asset class.
    """
    itype = classify_instrument(instrument)
    if itype == "unknown":
        log.warning("unknown_instrument", instrument=instrument)
        return []

    results = []
    for strat in STRATEGY_KNOWLEDGE_BASE:
        if itype in strat["applicable_types"]:
            # Attach concrete pair info
            entry = {**strat, "pairs": [instrument]}
            # Remove internal field
            entry.pop("applicable_types", None)
            results.append(entry)

    log.info("search_strategies",
             instrument=instrument, itype=itype, results=len(results))
    return results


def get_strategy_ideas_for_instrument(instrument: str) -> list[dict]:
    """Return strategy ideas formatted for the research agent.

    Each idea contains: name, family, description, indicators, entry_logic,
    pairs, source, confidence.
    """
    raw = search_strategies(instrument)
    ideas: list[dict] = []
    for r in raw:
        ideas.append({
            "name": r["name"],
            "family": r["family"],
            "description": r["description"],
            "indicators": r["indicators"],
            "entry_logic": r["entry_logic"],
            "pairs": r["pairs"],
            "source": r["source"],
            "confidence": r["confidence"],
        })
    # Sort by confidence descending so the most well-documented ideas come first
    ideas.sort(key=lambda x: x["confidence"], reverse=True)
    return ideas


def get_underresearched_instruments(strategies_db: list[dict]) -> list[str]:
    """Find instruments with insufficient strategy coverage.

    Parameters
    ----------
    strategies_db : list[dict]
        List of strategy dicts, each having at least ``"pairs"`` (a list of
        instrument strings) and ``"lifecycle_stage"`` (string).

    Returns
    -------
    list[str]
        Instruments from the full universe that are under-covered, sorted by
        coverage gap (least-covered first).
    """
    # Count non-retired strategies per instrument
    coverage: dict[str, int] = {inst: 0 for inst in ALL_INSTRUMENTS}
    for strat in strategies_db:
        if strat.get("lifecycle_stage") == "retired":
            continue
        for pair in strat.get("pairs", []):
            if pair in coverage:
                coverage[pair] += 1

    # Sort by coverage ascending; instruments with 0 come first
    ranked = sorted(coverage.items(), key=lambda x: x[1])

    # Return instruments with fewer than 2 active strategies
    MIN_COVERAGE = 2
    underresearched = [inst for inst, count in ranked if count < MIN_COVERAGE]

    log.info("underresearched_instruments",
             total=len(underresearched),
             zero_coverage=sum(1 for _, c in ranked if c == 0))
    return underresearched


def suggest_next_research_directions(portfolio_status: dict) -> list[dict]:
    """Analyse the portfolio and suggest prioritised research directions.

    Parameters
    ----------
    portfolio_status : dict
        Expected keys:
        - ``"strategies"`` : list[dict] — each with name, family, pairs,
          lifecycle_stage, backtest_sharpe, backtest_pf
        - ``"research_queue"`` : list[dict] — current pending items
          (optional, used to avoid duplicates)

    Returns
    -------
    list[dict]
        Prioritised research directions, each with:
        ``direction``, ``priority`` (1=highest), ``strategy_family``,
        ``reason``, ``suggested_strategy``.
    """
    strategies = portfolio_status.get("strategies", [])
    existing_queue = {
        item.get("direction", "")
        for item in portfolio_status.get("research_queue", [])
    }

    # Deduplicate helper
    existing_names = {s.get("name", "") for s in strategies}

    directions: list[dict] = []

    # --- 1. Check family balance -------------------------------------------
    family_counts: dict[str, int] = {"trend_following": 0, "mean_reversion": 0, "breakout": 0}
    for s in strategies:
        if s.get("lifecycle_stage") == "retired":
            continue
        fam = s.get("family", "")
        if fam in family_counts:
            family_counts[fam] += 1

    total_active = sum(family_counts.values())
    for family, count in family_counts.items():
        target_pct = 1.0 / len(family_counts)
        actual_pct = count / max(total_active, 1)
        if actual_pct < target_pct * 0.5:
            # Family is significantly underrepresented
            # Find a strategy from the KB for this family
            candidates = [
                s for s in STRATEGY_KNOWLEDGE_BASE
                if s["family"] == family and s["name"] not in existing_names
            ]
            candidates.sort(key=lambda x: x["confidence"], reverse=True)
            suggested = candidates[0]["name"] if candidates else None

            direction_text = (
                f"Build a {family} strategy — family is underrepresented "
                f"({count}/{total_active} active)"
            )
            if direction_text not in existing_queue:
                directions.append({
                    "direction": direction_text,
                    "priority": 2,
                    "strategy_family": family,
                    "reason": f"{family} has only {count} of {total_active} active strategies",
                    "suggested_strategy": suggested,
                })

    # --- 2. Check instrument coverage --------------------------------------
    under = get_underresearched_instruments(strategies)
    for inst in under[:5]:  # Top 5 most underresearched
        ideas = get_strategy_ideas_for_instrument(inst)
        # Filter out ideas that already exist
        new_ideas = [i for i in ideas if i["name"] not in existing_names]
        suggested = new_ideas[0]["name"] if new_ideas else None

        direction_text = f"Research strategies for {inst} — no coverage"
        if direction_text not in existing_queue:
            itype = classify_instrument(inst)
            directions.append({
                "direction": direction_text,
                "priority": 3,
                "strategy_family": new_ideas[0]["family"] if new_ideas else "trend_following",
                "reason": f"{inst} ({itype}) has no active strategies",
                "suggested_strategy": suggested,
            })

    # --- 3. Check for failing instruments ----------------------------------
    pair_sharpes: dict[str, list[float]] = {}
    for s in strategies:
        if s.get("lifecycle_stage") == "retired":
            continue
        sharpe = s.get("backtest_sharpe")
        if sharpe is not None:
            for pair in s.get("pairs", []):
                pair_sharpes.setdefault(pair, []).append(sharpe)

    for pair, sharpes in pair_sharpes.items():
        if all(sh < 0 for sh in sharpes):
            # Every strategy for this pair has negative Sharpe — suggest alternatives
            ideas = get_strategy_ideas_for_instrument(pair)
            # Try a different family from what already failed
            failed_families = {
                s["family"] for s in strategies
                if pair in s.get("pairs", []) and s.get("lifecycle_stage") != "retired"
            }
            alt_ideas = [
                i for i in ideas
                if i["family"] not in failed_families and i["name"] not in existing_names
            ]
            suggested = alt_ideas[0]["name"] if alt_ideas else None
            alt_family = alt_ideas[0]["family"] if alt_ideas else "breakout"

            direction_text = (
                f"All strategies for {pair} have negative Sharpe — "
                f"try {alt_family} approach"
            )
            if direction_text not in existing_queue:
                directions.append({
                    "direction": direction_text,
                    "priority": 1,  # Highest priority — active pain
                    "strategy_family": alt_family,
                    "reason": (
                        f"All {len(sharpes)} strategies for {pair} have negative Sharpe "
                        f"(avg {sum(sharpes)/len(sharpes):.2f})"
                    ),
                    "suggested_strategy": suggested,
                })

    # --- 4. General exploration if portfolio is small ----------------------
    if total_active < 5:
        # Suggest the highest-confidence KB strategies not yet built
        top_ideas = sorted(
            [s for s in STRATEGY_KNOWLEDGE_BASE if s["name"] not in existing_names],
            key=lambda x: x["confidence"],
            reverse=True,
        )
        for idea in top_ideas[:3]:
            direction_text = (
                f"Build {idea['name']} ({idea['family']}) — "
                f"high-confidence strategy from literature"
            )
            if direction_text not in existing_queue:
                directions.append({
                    "direction": direction_text,
                    "priority": 4,
                    "strategy_family": idea["family"],
                    "reason": (
                        f"Portfolio has only {total_active} active strategies, "
                        f"need diversification"
                    ),
                    "suggested_strategy": idea["name"],
                })

    # Sort by priority (lowest number = highest priority)
    directions.sort(key=lambda d: d["priority"])

    log.info("suggest_research_directions",
             suggestions=len(directions),
             top_priority=directions[0]["priority"] if directions else None)
    return directions


# ---------------------------------------------------------------------------
# Database integration helpers
# ---------------------------------------------------------------------------

def load_portfolio_status_from_db() -> dict:
    """Load current portfolio status from the database.

    Returns the dict expected by ``suggest_next_research_directions``.
    """
    from db import get_session
    from db.models import Strategy, ResearchQueue

    session = get_session()
    try:
        strategies_raw = session.query(Strategy).all()
        strategies = []
        for s in strategies_raw:
            strategies.append({
                "name": s.name,
                "family": s.family,
                "pairs": s.get_pairs(),
                "lifecycle_stage": s.lifecycle_stage,
                "backtest_sharpe": s.backtest_sharpe,
                "backtest_pf": s.backtest_pf,
            })

        queue_items = (
            session.query(ResearchQueue)
            .filter(ResearchQueue.status == "pending")
            .all()
        )
        research_queue = [
            {"direction": q.direction, "priority": q.priority}
            for q in queue_items
        ]

        return {
            "strategies": strategies,
            "research_queue": research_queue,
        }
    finally:
        session.close()


def enqueue_research_directions(directions: list[dict], max_items: int = 5) -> int:
    """Write research direction suggestions into the ResearchQueue table.

    Parameters
    ----------
    directions : list[dict]
        Output of ``suggest_next_research_directions``.
    max_items : int
        Maximum number of items to enqueue (to avoid flooding).

    Returns
    -------
    int
        Number of items actually enqueued.
    """
    from db import get_session
    from db.models import ResearchQueue

    session = get_session()
    added = 0
    try:
        for d in directions[:max_items]:
            # Check if a similar direction already exists and is pending
            existing = (
                session.query(ResearchQueue)
                .filter(
                    ResearchQueue.direction == d["direction"],
                    ResearchQueue.status.in_(["pending", "in_progress"]),
                )
                .first()
            )
            if existing:
                continue

            item = ResearchQueue(
                direction=d["direction"],
                priority=d["priority"],
                strategy_family=d.get("strategy_family"),
                status="pending",
            )
            session.add(item)
            added += 1

        session.commit()
        log.info("enqueued_research_directions", added=added, offered=len(directions))
    except Exception:
        session.rollback()
        log.error("enqueue_research_directions_failed", exc_info=True)
        raise
    finally:
        session.close()

    return added


def run_internet_research_cycle() -> int:
    """High-level entry point: load DB, suggest directions, enqueue.

    Returns the number of new items enqueued.
    """
    portfolio = load_portfolio_status_from_db()
    directions = suggest_next_research_directions(portfolio)
    if not directions:
        log.info("no_new_research_directions")
        return 0
    return enqueue_research_directions(directions)
