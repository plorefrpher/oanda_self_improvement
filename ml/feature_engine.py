"""Comprehensive ML feature engineering from OHLCV candle data."""
from __future__ import annotations

import numpy as np
import pandas as pd
import ta
import structlog

log = structlog.get_logger(__name__)


class FeatureEngine:
    """Computes ~30 features from OHLCV data for ML models.

    Expected input columns: open, high, low, close, volume.
    Optional columns for spread features: ask_close, bid_close (or ask_open, bid_open).
    """

    # Feature names grouped by category for introspection
    PRICE_FEATURES = [
        "log_ret_1", "log_ret_4", "log_ret_16",
        "rvol_5", "rvol_20", "rvol_60",
        "close_ema50_dist", "hl_range_pct",
    ]
    INDICATOR_FEATURES = [
        "rsi_14", "rsi_slope_5", "rsi_dist_50",
        "macd_hist", "macd_signal_dist",
        "bb_pctb", "bb_width_atr",
        "atr_14", "atr_pctrank_100",
        "adx_14", "di_diff",
        "stoch_k",
    ]
    TIME_FEATURES = [
        "hour_sin", "hour_cos",
        "dow_sin", "dow_cos",
    ]
    MICRO_FEATURES = [
        "spread", "spread_pctrank_100",
    ]

    ALL_FEATURES = PRICE_FEATURES + INDICATOR_FEATURES + TIME_FEATURES + MICRO_FEATURES

    def compute_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """Add feature columns to a copy of *df* and return it.

        Non-destructive: the original DataFrame is not modified.
        Rows with NaN features (warm-up period) are retained but will
        contain NaN values -- callers should dropna() before training.
        """
        df = df.copy()

        self._price_features(df)
        self._indicator_features(df)
        self._time_features(df)
        self._micro_features(df)

        return df

    def feature_columns(self, df: pd.DataFrame) -> list[str]:
        """Return the list of feature column names present in *df*.

        Excludes columns that are entirely NaN (e.g. spread when no
        bid/ask data is available).
        """
        return [
            c for c in self.ALL_FEATURES
            if c in df.columns and not df[c].isna().all()
        ]

    # ------------------------------------------------------------------
    # Price features (8)
    # ------------------------------------------------------------------
    def _price_features(self, df: pd.DataFrame) -> None:
        close = df["close"]
        close_safe = close.clip(lower=1e-10)

        # Log returns at various horizons
        df["log_ret_1"] = np.log(close_safe / close_safe.shift(1))
        df["log_ret_4"] = np.log(close_safe / close_safe.shift(4))
        df["log_ret_16"] = np.log(close_safe / close_safe.shift(16))

        # Rolling realised volatility (std of 1-bar log returns)
        log_ret = df["log_ret_1"]
        df["rvol_5"] = log_ret.rolling(5).std()
        df["rvol_20"] = log_ret.rolling(20).std()
        df["rvol_60"] = log_ret.rolling(60).std()

        # Close-to-EMA(50) distance normalised by ATR
        ema50 = ta.trend.EMAIndicator(close, window=50).ema_indicator()
        atr14 = ta.volatility.AverageTrueRange(
            df["high"], df["low"], close, window=14
        ).average_true_range()
        df["close_ema50_dist"] = (close - ema50) / atr14.replace(0, np.nan)
        df["close_ema50_dist"] = df["close_ema50_dist"].clip(-100, 100)

        # High-low range as fraction of close
        df["hl_range_pct"] = (df["high"] - df["low"]) / close.clip(lower=1e-10)

    # ------------------------------------------------------------------
    # Indicator features (12)
    # ------------------------------------------------------------------
    def _indicator_features(self, df: pd.DataFrame) -> None:
        close = df["close"]
        high = df["high"]
        low = df["low"]

        # RSI(14) and derivatives
        rsi_ind = ta.momentum.RSIIndicator(close, window=14)
        rsi = rsi_ind.rsi()
        df["rsi_14"] = rsi
        df["rsi_slope_5"] = rsi - rsi.shift(5)
        df["rsi_dist_50"] = rsi - 50.0

        # MACD histogram and signal distance
        macd_ind = ta.trend.MACD(close)
        df["macd_hist"] = macd_ind.macd_diff()
        df["macd_signal_dist"] = macd_ind.macd() - macd_ind.macd_signal()

        # Bollinger Bands %B and width/ATR
        bb_ind = ta.volatility.BollingerBands(close, window=20, window_dev=2)
        bb_high = bb_ind.bollinger_hband()
        bb_low = bb_ind.bollinger_lband()
        bb_width = bb_high - bb_low
        df["bb_pctb"] = (close - bb_low) / bb_width.replace(0, np.nan)
        df["bb_pctb"] = df["bb_pctb"].clip(-100, 100)

        atr14 = ta.volatility.AverageTrueRange(high, low, close, window=14).average_true_range()
        df["bb_width_atr"] = bb_width / atr14.replace(0, np.nan)
        df["bb_width_atr"] = df["bb_width_atr"].clip(-100, 100)

        # ATR(14) and its percentile rank over 100 bars
        df["atr_14"] = atr14
        df["atr_pctrank_100"] = atr14.rolling(100).rank(pct=True)

        # ADX(14) and DI difference
        adx_ind = ta.trend.ADXIndicator(high, low, close, window=14)
        df["adx_14"] = adx_ind.adx()
        df["di_diff"] = adx_ind.adx_pos() - adx_ind.adx_neg()

        # Stochastic %K
        stoch = ta.momentum.StochasticOscillator(high, low, close, window=14, smooth_window=3)
        df["stoch_k"] = stoch.stoch()

    # ------------------------------------------------------------------
    # Time features (4) -- cyclical encoding
    # ------------------------------------------------------------------
    def _time_features(self, df: pd.DataFrame) -> None:
        if "timestamp" in df.columns:
            ts = pd.to_datetime(df["timestamp"])
            hour = ts.dt.hour + ts.dt.minute / 60.0
            dow = ts.dt.dayofweek
        elif isinstance(df.index, pd.DatetimeIndex):
            hour = df.index.hour + df.index.minute / 60.0
            dow = df.index.dayofweek
        else:
            # Fallback: fill with zeros
            df["hour_sin"] = 0.0
            df["hour_cos"] = 0.0
            df["dow_sin"] = 0.0
            df["dow_cos"] = 0.0
            return

        df["hour_sin"] = np.sin(2 * np.pi * hour / 24.0)
        df["hour_cos"] = np.cos(2 * np.pi * hour / 24.0)
        df["dow_sin"] = np.sin(2 * np.pi * dow / 7.0)
        df["dow_cos"] = np.cos(2 * np.pi * dow / 7.0)

    # ------------------------------------------------------------------
    # Microstructure features (2)
    # ------------------------------------------------------------------
    def _micro_features(self, df: pd.DataFrame) -> None:
        # Compute spread if bid/ask columns available
        if "ask_close" in df.columns and "bid_close" in df.columns:
            spread = df["ask_close"] - df["bid_close"]
        elif "ask_open" in df.columns and "bid_open" in df.columns:
            spread = df["ask_open"] - df["bid_open"]
        else:
            # No spread data available -- fill with NaN
            df["spread"] = np.nan
            df["spread_pctrank_100"] = np.nan
            return

        df["spread"] = spread
        df["spread_pctrank_100"] = spread.rolling(100).rank(pct=True)
