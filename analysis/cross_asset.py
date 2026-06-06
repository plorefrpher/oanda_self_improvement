"""Cross-asset feature engine -- computes inter-market features from multi-pair data.

Strategies can use these features (dxy_proxy, risk_sentiment, rolling
correlations) as additional filters to improve signal quality.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import structlog

log = structlog.get_logger(__name__)

# ---------------------------------------------------------------------------
# DXY proxy weights (approximate ICE DXY basket weights)
# Signs: positive = pair moves opposite to USD strength (e.g. EUR/USD),
#        negative = pair moves with USD strength (e.g. USD/JPY).
# ---------------------------------------------------------------------------
_DXY_WEIGHTS: dict[str, tuple[float, int]] = {
    # pair: (weight, sign)  sign=+1 means "quote is USD" so invert,
    #                       sign=-1 means "base is USD"
    "EUR_USD": (0.576, +1),   # EUR has biggest weight in DXY
    "USD_JPY": (0.136, -1),
    "GBP_USD": (0.119, +1),
    "USD_CHF": (0.036, -1),
    "USD_CAD": (0.091, -1),
    "USD_SEK": (0.042, -1),
}

# Pairs used for risk-sentiment proxy
_RISK_OFF_PAIRS = ["XAU_USD"]     # Gold up = risk-off
_RISK_OFF_JPY = ["USD_JPY"]       # JPY strengthening (pair falling) = risk-off
_RISK_ON_PAIRS = ["SPX500_USD", "US30_USD", "NAS100_USD"]  # Equities up = risk-on


class CrossAssetFeatureEngine:
    """Computes cross-asset features from multi-pair data.

    All methods expect ``pairs_data`` to be a ``{pair: DataFrame}``
    mapping where each DataFrame has at least a ``close`` column and a
    ``timestamp`` column.
    """

    # ------------------------------------------------------------------
    # DXY proxy
    # ------------------------------------------------------------------
    def compute_dxy_proxy(self, pairs_data: dict[str, pd.DataFrame]) -> pd.Series:
        """Compute a USD-strength index proxy from available USD pairs.

        Returns a normalised (z-score style) series aligned to the
        longest common timestamp index.
        """
        components: list[pd.Series] = []
        total_weight = 0.0

        for pair, (weight, sign) in _DXY_WEIGHTS.items():
            if pair not in pairs_data:
                continue
            df = pairs_data[pair]
            if "close" not in df.columns:
                continue
            # Returns: positive = USD strengthened
            returns = df.set_index("timestamp")["close"].pct_change()
            # Invert pairs where USD is the quote currency (EUR_USD etc.)
            if sign > 0:
                returns = -returns
            components.append(returns * weight)
            total_weight += weight

        if not components or total_weight == 0:
            log.debug("dxy_proxy_no_data")
            return pd.Series(dtype=float)

        # Align all component series on their common timestamps
        combined = pd.concat(components, axis=1).sum(axis=1) / total_weight
        # Cumulate to get a level (rebased to 100)
        dxy = (1 + combined).cumprod() * 100
        return dxy.rename("dxy_proxy")

    # ------------------------------------------------------------------
    # Risk sentiment
    # ------------------------------------------------------------------
    def compute_risk_sentiment(self, pairs_data: dict[str, pd.DataFrame]) -> pd.Series:
        """Risk-on / risk-off indicator.

        +1 = strong risk-on, -1 = strong risk-off, 0 = neutral.
        Uses a rolling z-score approach over 20 bars.

        Components:
        * Gold up + JPY strengthening = risk-off (negative)
        * Equities up = risk-on (positive)
        """
        signals: list[pd.Series] = []

        # Gold: rising gold = risk-off → negative contribution
        for pair in _RISK_OFF_PAIRS:
            if pair in pairs_data:
                df = pairs_data[pair]
                ret = df.set_index("timestamp")["close"].pct_change()
                signals.append(-ret.rename(f"{pair}_risk"))

        # JPY: USD/JPY falling = JPY strengthening = risk-off → negative
        for pair in _RISK_OFF_JPY:
            if pair in pairs_data:
                df = pairs_data[pair]
                ret = df.set_index("timestamp")["close"].pct_change()
                signals.append(-ret.rename(f"{pair}_risk"))

        # Equities: rising = risk-on → positive
        for pair in _RISK_ON_PAIRS:
            if pair in pairs_data:
                df = pairs_data[pair]
                ret = df.set_index("timestamp")["close"].pct_change()
                signals.append(ret.rename(f"{pair}_risk"))

        if not signals:
            log.debug("risk_sentiment_no_data")
            return pd.Series(dtype=float)

        combined = pd.concat(signals, axis=1).mean(axis=1)
        # Rolling z-score (20-bar window)
        rolling_mean = combined.rolling(20, min_periods=5).mean()
        rolling_std = combined.rolling(20, min_periods=5).std()
        zscore = (combined - rolling_mean) / rolling_std.replace(0, np.nan)
        # Clip to [-1, +1]
        sentiment = zscore.clip(-1, 1).fillna(0)
        return sentiment.rename("risk_sentiment")

    # ------------------------------------------------------------------
    # Rolling correlations
    # ------------------------------------------------------------------
    def compute_rolling_correlations(
        self,
        pairs_data: dict[str, pd.DataFrame],
        pair: str,
        window: int = 20,
    ) -> pd.DataFrame:
        """Rolling correlation of *pair* with other instruments.

        Returns a DataFrame with one column per other pair, indexed by
        the target pair's timestamps.
        """
        if pair not in pairs_data:
            return pd.DataFrame()

        target = pairs_data[pair].set_index("timestamp")["close"].pct_change()
        corrs: dict[str, pd.Series] = {}

        for other_pair, other_df in pairs_data.items():
            if other_pair == pair:
                continue
            other = other_df.set_index("timestamp")["close"].pct_change()
            # Align on common timestamps
            aligned = pd.concat([target.rename("target"), other.rename("other")],
                                axis=1).dropna()
            if len(aligned) < window:
                continue
            rc = aligned["target"].rolling(window, min_periods=window // 2).corr(aligned["other"])
            corrs[f"corr_{other_pair}"] = rc

        if not corrs:
            return pd.DataFrame()

        return pd.DataFrame(corrs)

    # ------------------------------------------------------------------
    # Bond yield proxy
    # ------------------------------------------------------------------
    def compute_bond_yield_proxy(self, pairs_data: dict[str, pd.DataFrame]) -> pd.Series:
        """Approximate bond-yield-differential signal from USD/JPY.

        A rising USD/JPY often tracks rising US-JP yield differentials.
        We use rate-of-change of USD/JPY as a rough proxy.
        """
        pair = "USD_JPY"
        if pair not in pairs_data:
            return pd.Series(dtype=float, name="bond_yield_proxy")

        df = pairs_data[pair]
        close = df.set_index("timestamp")["close"]
        # 20-bar rate of change, normalised
        roc = close.pct_change(20)
        zscore_mean = roc.rolling(50, min_periods=10).mean()
        zscore_std = roc.rolling(50, min_periods=10).std().replace(0, np.nan)
        proxy = ((roc - zscore_mean) / zscore_std).clip(-2, 2).fillna(0)
        return proxy.rename("bond_yield_proxy")

    # ------------------------------------------------------------------
    # Main enrichment API
    # ------------------------------------------------------------------
    def enrich_dataframe(
        self,
        df: pd.DataFrame,
        pair: str,
        pairs_data: dict[str, pd.DataFrame],
    ) -> pd.DataFrame:
        """Add cross-asset feature columns to a pair's DataFrame.

        Adds: ``dxy_proxy``, ``risk_sentiment``, ``bond_yield_proxy``,
        and correlation columns (``corr_XAU_USD``, ``corr_SPX500_USD``, etc.).

        The features are left-joined onto *df* by timestamp so the
        original row count is preserved.
        """
        df = df.copy()

        if "timestamp" not in df.columns:
            log.debug("enrich_no_timestamp", pair=pair)
            return df

        ts_index = pd.to_datetime(df["timestamp"])

        # DXY proxy
        try:
            dxy = self.compute_dxy_proxy(pairs_data)
            if not dxy.empty:
                df["dxy_proxy"] = ts_index.map(dxy).values
                df["dxy_proxy"] = df["dxy_proxy"].ffill().fillna(100.0)
            else:
                df["dxy_proxy"] = 100.0
        except Exception:
            df["dxy_proxy"] = 100.0
            log.debug("enrich_dxy_failed", pair=pair, exc_info=True)

        # Risk sentiment
        try:
            sentiment = self.compute_risk_sentiment(pairs_data)
            if not sentiment.empty:
                df["risk_sentiment"] = ts_index.map(sentiment).values
                df["risk_sentiment"] = df["risk_sentiment"].ffill().fillna(0.0)
            else:
                df["risk_sentiment"] = 0.0
        except Exception:
            df["risk_sentiment"] = 0.0
            log.debug("enrich_sentiment_failed", pair=pair, exc_info=True)

        # Bond yield proxy
        try:
            bond = self.compute_bond_yield_proxy(pairs_data)
            if not bond.empty:
                df["bond_yield_proxy"] = ts_index.map(bond).values
                df["bond_yield_proxy"] = df["bond_yield_proxy"].ffill().fillna(0.0)
            else:
                df["bond_yield_proxy"] = 0.0
        except Exception:
            df["bond_yield_proxy"] = 0.0
            log.debug("enrich_bond_failed", pair=pair, exc_info=True)

        # Rolling correlations with key assets
        try:
            corr_df = self.compute_rolling_correlations(pairs_data, pair, window=20)
            if not corr_df.empty:
                for col in corr_df.columns:
                    mapped = ts_index.map(corr_df[col]).values
                    df[col] = pd.Series(mapped).ffill().fillna(0.0).values
        except Exception:
            log.debug("enrich_corr_failed", pair=pair, exc_info=True)

        return df
