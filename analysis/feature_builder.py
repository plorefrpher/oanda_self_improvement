"""Feature extraction for the meta-labeling model.

Builds a feature matrix at each signal bar for LightGBM meta-model training
and inference.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def build_features(df: pd.DataFrame, signal_bars: np.ndarray | list[int]) -> pd.DataFrame:
    """Build feature matrix at signal bar timestamps.

    Parameters
    ----------
    df : pd.DataFrame
        Full OHLC candle data with columns: open, high, low, close, volume.
        Should also have indicator columns (rsi, macd_hist, bb_pctb, atr, ema_fast)
        pre-computed where available.  If missing, features that depend on them
        are filled with NaN.
    signal_bars : array-like of int
        Bar indices into *df* at which to extract features.

    Returns
    -------
    pd.DataFrame
        Feature matrix with one row per signal bar.  Index matches
        *signal_bars*.
    """
    signal_bars = np.asarray(signal_bars, dtype=int)
    signal_bars = signal_bars[(signal_bars >= 0) & (signal_bars < len(df))]

    close = df["close"].values.astype(float)
    high = df["high"].values.astype(float)
    low = df["low"].values.astype(float)

    # ----- Pre-compute series-level rolling quantities -----
    log_close = np.log(np.where(close > 0, close, np.nan))

    # Log returns at various lookbacks
    lr1 = _safe_diff(log_close, 1)
    lr4 = _safe_diff(log_close, 4)
    lr16 = _safe_diff(log_close, 16)

    # Rolling volatility
    vol5 = _rolling_std(lr1, 5)
    vol20 = _rolling_std(lr1, 20)

    # ATR percentile (100 bar)
    atr = df["atr"].values.astype(float) if "atr" in df.columns else np.full(len(df), np.nan)
    atr_pctile = _rolling_percentile(atr, 100)

    # RSI and RSI slope
    rsi = df["rsi"].values.astype(float) if "rsi" in df.columns else np.full(len(df), np.nan)
    rsi_slope = _safe_diff(rsi, 5)

    # MACD histogram
    macd_hist = (
        df["macd_hist"].values.astype(float)
        if "macd_hist" in df.columns
        else np.full(len(df), np.nan)
    )

    # Bollinger %B
    bb_pctb = (
        df["bb_pctb"].values.astype(float)
        if "bb_pctb" in df.columns
        else np.full(len(df), np.nan)
    )

    # Close-to-EMA distance normalised by ATR
    ema = (
        df["ema_fast"].values.astype(float)
        if "ema_fast" in df.columns
        else np.full(len(df), np.nan)
    )
    ema_dist = np.where(atr > 0, (close - ema) / atr, 0.0)

    # Spread features (need ask_close and bid_close)
    if "ask_close" in df.columns and "bid_close" in df.columns:
        spread = (df["ask_close"].values - df["bid_close"].values).astype(float)
    else:
        spread = np.full(len(df), np.nan)
    spread_pctile = _rolling_percentile(spread, 100)

    # Timestamps for time features
    has_ts = "timestamp" in df.columns
    if has_ts:
        timestamps = pd.to_datetime(df["timestamp"])

    # ----- Extract features at each signal bar -----
    records = []
    for idx in signal_bars:
        rec = {
            "bar_idx": idx,
            # Price features
            "lr1": lr1[idx],
            "lr4": lr4[idx],
            "lr16": lr16[idx],
            "vol5": vol5[idx],
            "vol20": vol20[idx],
            "ema_dist_atr": ema_dist[idx],
            # Indicator features
            "rsi": rsi[idx],
            "rsi_slope5": rsi_slope[idx],
            "macd_hist": macd_hist[idx],
            "bb_pctb": bb_pctb[idx],
            "atr_pctile": atr_pctile[idx],
            # Spread features
            "spread": spread[idx],
            "spread_pctile": spread_pctile[idx],
        }

        # Time features
        if has_ts:
            ts = timestamps.iloc[idx]
            hour = ts.hour + ts.minute / 60.0
            dow = ts.dayofweek
            rec["hour_sin"] = np.sin(2 * np.pi * hour / 24.0)
            rec["hour_cos"] = np.cos(2 * np.pi * hour / 24.0)
            rec["dow_sin"] = np.sin(2 * np.pi * dow / 7.0)
            rec["dow_cos"] = np.cos(2 * np.pi * dow / 7.0)
            # Session flags
            rec["session_asian"] = 1.0 if 0 <= ts.hour < 8 else 0.0
            rec["session_london"] = 1.0 if 7 <= ts.hour < 16 else 0.0
            rec["session_ny"] = 1.0 if 12 <= ts.hour < 21 else 0.0
        else:
            rec.update({
                "hour_sin": np.nan, "hour_cos": np.nan,
                "dow_sin": np.nan, "dow_cos": np.nan,
                "session_asian": np.nan, "session_london": np.nan,
                "session_ny": np.nan,
            })

        records.append(rec)

    feat_df = pd.DataFrame(records)
    feat_df.set_index("bar_idx", inplace=True)
    return feat_df


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _safe_diff(arr: np.ndarray, period: int) -> np.ndarray:
    """Compute diff over *period* bars, padding leading values with NaN."""
    result = np.full_like(arr, np.nan)
    if period < len(arr):
        result[period:] = arr[period:] - arr[:-period]
    return result


def _rolling_std(arr: np.ndarray, window: int) -> np.ndarray:
    """Rolling standard deviation using pandas for simplicity."""
    return pd.Series(arr).rolling(window, min_periods=window).std().values


def _rolling_percentile(arr: np.ndarray, window: int) -> np.ndarray:
    """Rolling percentile rank of current value within last *window* bars."""
    result = np.full(len(arr), np.nan)
    for i in range(window, len(arr)):
        win = arr[i - window: i + 1]
        valid = win[~np.isnan(win)]
        if len(valid) > 0:
            result[i] = np.sum(valid <= arr[i]) / len(valid)
    return result
