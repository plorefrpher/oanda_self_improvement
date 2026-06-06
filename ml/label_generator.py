"""Training label generation: triple-barrier and trend-scanning methods."""
from __future__ import annotations

import numpy as np
import pandas as pd
import structlog

log = structlog.get_logger(__name__)


def generate_labels(
    df: pd.DataFrame,
    horizon: int = 16,
    tp_mult: float = 2.0,
    sl_mult: float = 1.0,
    atr_window: int = 14,
) -> pd.Series:
    """Triple-barrier-style labels using forward ATR-based barriers.

    For each bar *t*, compute:
      - TP barrier = close[t] + tp_mult * ATR[t]  (long side)
      - SL barrier = close[t] - sl_mult * ATR[t]  (long side)

    Then look forward up to *horizon* bars:
      - If TP is hit first -> label = +1
      - If SL is hit first -> label = -1
      - If neither is hit  -> label =  0

    Returns a pd.Series of {-1, 0, +1} aligned with *df* index.
    Trailing rows that cannot look forward *horizon* bars are NaN.
    """
    import ta as _ta

    close = df["close"].values
    high = df["high"].values
    low = df["low"].values

    atr = _ta.volatility.AverageTrueRange(
        df["high"], df["low"], df["close"], window=atr_window
    ).average_true_range().values

    n = len(df)
    labels = np.full(n, np.nan)

    for i in range(n - horizon):
        if np.isnan(atr[i]) or atr[i] == 0:
            continue

        tp_level = close[i] + tp_mult * atr[i]
        sl_level = close[i] - sl_mult * atr[i]

        hit = 0  # default: no barrier hit
        for j in range(1, horizon + 1):
            idx = i + j
            # Check SL first (conservative: losing exits take priority)
            if low[idx] <= sl_level:
                hit = -1
                break
            if high[idx] >= tp_level:
                hit = 1
                break

        labels[i] = hit

    return pd.Series(labels, index=df.index, name="label")


def trend_scanning_labels(
    df: pd.DataFrame,
    horizons: list[int] | None = None,
    min_t_stat: float = 0.0,
) -> pd.DataFrame:
    """Lopez de Prado trend-scanning labels.

    For each bar, fit a linear regression of close prices over each candidate
    horizon and pick the horizon that maximises |t-statistic| of the slope.

    Returns a DataFrame with columns:
      - ``ts_label``: sign of the best trend (+1 / -1 / 0)
      - ``ts_t_stat``: t-statistic of the best trend
      - ``ts_horizon``: the winning horizon length
    """
    if horizons is None:
        horizons = [4, 8, 16, 32]

    close = df["close"].values
    n = len(close)
    max_h = max(horizons)

    ts_label = np.full(n, np.nan)
    ts_t_stat = np.full(n, np.nan)
    ts_horizon = np.zeros(n, dtype=int)

    for i in range(n - max_h):
        best_abs_t = 0.0
        best_t = 0.0
        best_h = horizons[0]

        for h in horizons:
            if i + h + 1 > n:
                continue

            # Fit OLS: y = a + b*x  where x = 0..h-1, y = close[i+1..i+h]
            y = close[i + 1 : i + h + 1]
            x = np.arange(h, dtype=float)
            n_pts = h

            x_mean = x.mean()
            y_mean = y.mean()
            ss_xx = np.sum((x - x_mean) ** 2)
            ss_xy = np.sum((x - x_mean) * (y - y_mean))

            if ss_xx == 0:
                continue

            b = ss_xy / ss_xx
            residuals = y - (y_mean + b * (x - x_mean))
            ss_res = np.sum(residuals ** 2)

            if n_pts <= 2:
                continue

            se_b = np.sqrt(ss_res / (n_pts - 2) / ss_xx) if ss_res > 0 else 0.0
            t_stat = b / se_b if se_b > 0 else 0.0

            if abs(t_stat) > best_abs_t:
                best_abs_t = abs(t_stat)
                best_t = t_stat
                best_h = h

        ts_t_stat[i] = best_t
        ts_horizon[i] = best_h

        if best_abs_t > min_t_stat:
            ts_label[i] = 1.0 if best_t > 0 else -1.0
        else:
            ts_label[i] = 0.0

    result = pd.DataFrame(
        {
            "ts_label": ts_label,
            "ts_t_stat": ts_t_stat,
            "ts_horizon": ts_horizon,
        },
        index=df.index,
    )
    return result
