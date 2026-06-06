"""Triple-barrier labeling for trade signals.

Labels each signal bar with the outcome of a triple-barrier test:
- Upper barrier = take profit (entry + atr_tp_mult * ATR)
- Lower barrier = stop loss (entry - atr_sl_mult * ATR), reversed for shorts
- Vertical barrier = max_holding_bars (time expiry)

Label: +1 (TP hit first), -1 (SL hit first), 0 collapsed to sign of unrealised PnL.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def label_signals(
    df: pd.DataFrame,
    signals: pd.DataFrame,
    max_holding_bars: int = 40,
) -> pd.DataFrame:
    """Label each signal with triple-barrier outcome.

    Parameters
    ----------
    df : pd.DataFrame
        Full OHLC candle data with columns: open, high, low, close.
        Must also have 'atr' column pre-computed.
    signals : pd.DataFrame
        DataFrame with columns: bar_idx, direction (1=long, -1=short),
        atr_tp_mult, atr_sl_mult.  bar_idx indexes into *df*.

    Returns
    -------
    pd.DataFrame
        Copy of *signals* with added column ``label`` (+1, -1, or sign of PnL
        when vertical barrier hit).
    """
    if signals.empty:
        return signals.assign(label=pd.Series(dtype=int))

    labels = []
    n = len(df)

    highs = df["high"].values
    lows = df["low"].values
    closes = df["close"].values
    atrs = df["atr"].values if "atr" in df.columns else None

    for _, sig in signals.iterrows():
        bar_idx = int(sig["bar_idx"])
        direction = int(sig["direction"])  # 1 = long, -1 = short
        tp_mult = float(sig.get("atr_tp_mult", 2.0))
        sl_mult = float(sig.get("atr_sl_mult", 1.0))

        entry = closes[bar_idx]
        atr_val = atrs[bar_idx] if atrs is not None else 0.0

        if atr_val is None or atr_val != atr_val or atr_val <= 0:
            labels.append(0)
            continue

        if direction == 1:  # long
            upper = entry + tp_mult * atr_val
            lower = entry - sl_mult * atr_val
        else:  # short
            upper = entry + sl_mult * atr_val  # SL for short
            lower = entry - tp_mult * atr_val  # TP for short

        label = _scan_barriers(
            highs, lows, closes, bar_idx, n,
            upper, lower, direction, max_holding_bars,
        )
        labels.append(label)

    result = signals.copy()
    result["label"] = labels
    return result


def _scan_barriers(
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    bar_idx: int,
    n: int,
    upper: float,
    lower: float,
    direction: int,
    max_holding_bars: int,
) -> int:
    """Scan forward from bar_idx+1 to determine which barrier is hit first."""
    entry = closes[bar_idx]
    end_idx = min(bar_idx + max_holding_bars + 1, n)

    for i in range(bar_idx + 1, end_idx):
        h = highs[i]
        l = lows[i]

        hit_upper = h >= upper
        hit_lower = l <= lower

        if hit_upper and hit_lower:
            # Both hit on same bar -- assume closer to open triggers first
            # Simple heuristic: if direction is long, pessimistic = SL first
            # Slightly more nuanced: check distance from open to each barrier
            # but we use the conservative approach
            if direction == 1:
                return -1  # pessimistic for long
            else:
                return -1  # pessimistic for short
        elif hit_upper:
            return 1 if direction == 1 else -1  # TP for long, SL for short
        elif hit_lower:
            return -1 if direction == 1 else 1  # SL for long, TP for short

    # Vertical barrier: time expired
    if end_idx - 1 < n:
        final_close = closes[min(end_idx - 1, n - 1)]
    else:
        final_close = closes[n - 1]

    unrealised = (final_close - entry) * direction
    if unrealised > 0:
        return 1
    elif unrealised < 0:
        return -1
    else:
        return 0
