"""Advanced ensemble regime detection.

Combines three independent regime classifiers via majority vote:
1. 3-state Gaussian HMM on log-returns + rolling volatility
2. GARCH(1,1) conditional volatility regime (low / normal / high)
3. Wasserstein-distance rolling regime-change detector

Final regime = consensus (2-of-3 agreement) from:
  trending_up, trending_down, ranging, high_vol
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any

import numpy as np
import pandas as pd
import structlog
from arch import arch_model
from hmmlearn.hmm import GaussianHMM
from scipy.stats import wasserstein_distance

log = structlog.get_logger(service="regime_detector")

REGIME_LABELS = {
    "trending_up": "trending_up",
    "trending_down": "trending_down",
    "ranging": "ranging",
    "high_vol": "high_vol",
}

# Default number of hidden states for the HMM
N_STATES = 3


class RegimeDetector:
    """Ensemble market regime classifier.

    Usage::

        rd = RegimeDetector()
        rd.fit(price_data)
        regime = rd.predict(price_data)
    """

    def __init__(
        self,
        n_states: int = N_STATES,
        vol_window: int = 20,
        wasserstein_window: int = 50,
        wasserstein_threshold: float = 0.15,
        random_state: int = 42,
    ) -> None:
        self.n_states = n_states
        self.vol_window = vol_window
        self.wasserstein_window = wasserstein_window
        self.wasserstein_threshold = wasserstein_threshold
        self.random_state = random_state

        # HMM state
        self._hmm_model: GaussianHMM | None = None
        self._state_label_map: dict[int, str] = {}
        self._feat_mean: np.ndarray = np.zeros(2)
        self._feat_std: np.ndarray = np.ones(2)

        # GARCH state
        self._garch_q25: float = 0.0
        self._garch_q75: float = float("inf")

        self._is_fitted: bool = False
        self._log = log.bind(component="regime_detector")

    # ==================================================================
    # Feature engineering
    # ==================================================================

    @staticmethod
    def _log_returns(df: pd.DataFrame) -> np.ndarray:
        """Compute log returns from the ``close`` column."""
        close = df["close"].values.astype(float)
        close = np.where(close > 0, close, np.nan)
        return np.diff(np.log(close))

    def _build_features(self, df: pd.DataFrame) -> np.ndarray:
        """Build feature matrix: [log_return, rolling_vol].

        Expects a DataFrame with a ``close`` column (mid-price).
        """
        log_returns = self._log_returns(df)

        # Rolling volatility (std of log returns)
        vol = pd.Series(log_returns).rolling(self.vol_window).std().values

        # Align: both start at index vol_window-1 of log_returns
        start = self.vol_window - 1
        lr = log_returns[start:]
        v = vol[start:]

        # Remove any NaN rows
        mask = ~(np.isnan(lr) | np.isnan(v))
        features = np.column_stack([lr[mask], v[mask]])
        return features

    # ==================================================================
    # 1. HMM
    # ==================================================================

    def _fit_hmm(self, features_scaled: np.ndarray) -> None:
        """Train the Gaussian HMM."""
        self._hmm_model = GaussianHMM(
            n_components=self.n_states,
            covariance_type="diag",
            n_iter=200,
            random_state=self.random_state,
            verbose=False,
        )
        self._hmm_model.fit(features_scaled)

    def _label_states(self, features: np.ndarray) -> None:
        """Map numeric HMM states to human-readable regime labels.

        Heuristic: sort states by mean log-return, then label:
        - Highest mean return -> trending_up
        - Lowest mean return  -> trending_down
        - Middle              -> ranging (or high_vol if vol is highest)
        """
        means = self._hmm_model.means_  # shape (n_states, 2)
        sorted_by_return = np.argsort(means[:, 0])  # ascending

        self._state_label_map = {}
        if self.n_states == 3:
            self._state_label_map[int(sorted_by_return[0])] = "trending_down"
            self._state_label_map[int(sorted_by_return[2])] = "trending_up"

            mid_state = int(sorted_by_return[1])
            mid_vol = means[mid_state, 1]
            avg_vol = means[:, 1].mean()
            if mid_vol > avg_vol * 1.3:
                self._state_label_map[mid_state] = "high_vol"
            else:
                self._state_label_map[mid_state] = "ranging"
        else:
            for i in range(self.n_states):
                self._state_label_map[i] = f"state_{i}"

    def _hmm_predict_series(self, features_scaled: np.ndarray) -> list[str]:
        """Return per-row HMM regime labels."""
        if self._hmm_model is None:
            return ["ranging"] * len(features_scaled)
        states = self._hmm_model.predict(features_scaled)
        return [self._state_label_map.get(int(s), "ranging") for s in states]

    # ==================================================================
    # 2. GARCH(1,1) volatility regime
    # ==================================================================

    def _fit_garch(self, log_returns: np.ndarray) -> None:
        """Fit GARCH(1,1) and store conditional volatility percentiles."""
        # arch requires returns scaled to percentage-like magnitude
        scaled = log_returns * 100.0
        am = arch_model(scaled, vol="Garch", p=1, q=1, mean="Zero", rescale=False)
        try:
            res = am.fit(disp="off", show_warning=False)
            cond_vol = res.conditional_volatility
            self._garch_q25 = float(np.nanpercentile(cond_vol, 25))
            self._garch_q75 = float(np.nanpercentile(cond_vol, 75))
            self._log.info(
                "garch_fitted",
                q25=round(self._garch_q25, 6),
                q75=round(self._garch_q75, 6),
            )
        except Exception:
            self._log.warning("garch_fit_failed", exc_info=True)
            self._garch_q25 = 0.0
            self._garch_q75 = float("inf")

    def _garch_predict_series(self, log_returns: np.ndarray) -> list[str]:
        """Classify each point by GARCH conditional volatility regime."""
        try:
            scaled = log_returns * 100.0
            am = arch_model(scaled, vol="Garch", p=1, q=1, mean="Zero", rescale=False)
            res = am.fit(disp="off", show_warning=False)
            cond_vol = res.conditional_volatility
        except Exception:
            self._log.warning("garch_predict_fit_failed", exc_info=True)
            return ["ranging"] * len(log_returns)

        # Compute rolling mean of recent returns for trend direction
        ret_series = pd.Series(log_returns)
        rolling_mean = ret_series.rolling(20, min_periods=10).mean().values

        labels: list[str] = []
        for i, v in enumerate(cond_vol):
            if np.isnan(v):
                labels.append("ranging")
            elif v > self._garch_q75:
                # High vol: check trend direction
                rm = rolling_mean[i] if i < len(rolling_mean) else 0.0
                if not np.isnan(rm) and rm > 0:
                    labels.append("trending_up")
                elif not np.isnan(rm) and rm < 0:
                    labels.append("trending_down")
                else:
                    labels.append("high_vol")
            elif v < self._garch_q25:
                # Low vol: check trend direction
                rm = rolling_mean[i] if i < len(rolling_mean) else 0.0
                if not np.isnan(rm) and rm > 0:
                    labels.append("trending_up")
                elif not np.isnan(rm) and rm < 0:
                    labels.append("trending_down")
                else:
                    labels.append("ranging")
            else:
                # Normal vol: check trend direction
                rm = rolling_mean[i] if i < len(rolling_mean) else 0.0
                if not np.isnan(rm) and rm > 0:
                    labels.append("trending_up")
                elif not np.isnan(rm) and rm < 0:
                    labels.append("trending_down")
                else:
                    labels.append("ranging")
        return labels

    # ==================================================================
    # 3. Wasserstein distance regime-change detector
    # ==================================================================

    def _wasserstein_predict_series(
        self, log_returns: np.ndarray, mean_returns: np.ndarray,
    ) -> list[str]:
        """Detect regime changes via Wasserstein distance between rolling windows.

        When a regime change is detected (distance > threshold), classify based
        on the direction and magnitude of recent returns.  Otherwise, label as
        ``ranging``.

        Parameters
        ----------
        log_returns:
            Array of log returns.
        mean_returns:
            Per-row rolling mean of returns (same length), used to determine
            trend direction at change points.
        """
        w = self.wasserstein_window
        n = len(log_returns)
        labels: list[str] = []

        for i in range(n):
            if i < 2 * w:
                labels.append("ranging")
                continue

            prev_window = log_returns[i - 2 * w : i - w]
            curr_window = log_returns[i - w : i]
            dist = wasserstein_distance(prev_window, curr_window)

            if dist > self.wasserstein_threshold:
                # Regime change detected -- classify by direction
                recent_mean = float(np.mean(curr_window))
                if recent_mean > 0:
                    labels.append("trending_up")
                else:
                    labels.append("trending_down")
            else:
                labels.append("ranging")

        return labels

    # ==================================================================
    # Ensemble voting
    # ==================================================================

    @staticmethod
    def _ensemble_vote(
        hmm_labels: list[str],
        garch_labels: list[str],
        wasserstein_labels: list[str],
    ) -> list[str]:
        """Consensus vote requiring 2-of-3 agreement.

        If no two classifiers agree the result defaults to ``ranging``.
        """
        n = min(len(hmm_labels), len(garch_labels), len(wasserstein_labels))
        results: list[str] = []
        for i in range(n):
            votes = [hmm_labels[i], garch_labels[i], wasserstein_labels[i]]
            # Count occurrences
            counts: dict[str, int] = {}
            for v in votes:
                counts[v] = counts.get(v, 0) + 1
            # Pick label with >= 2 votes
            chosen = "ranging"
            for label, cnt in counts.items():
                if cnt >= 2:
                    chosen = label
                    break
            results.append(chosen)
        return results

    # ==================================================================
    # Fit
    # ==================================================================

    def fit(self, price_data: pd.DataFrame) -> RegimeDetector:
        """Train all sub-models on historical price data.

        Parameters
        ----------
        price_data:
            DataFrame with at least a ``close`` column.  If ``bid_close``
            and ``ask_close`` are present, mid-price is computed automatically.
        """
        df = self._ensure_close(price_data)
        features = self._build_features(df)
        log_returns = self._log_returns(df)

        if len(features) < self.vol_window * 2:
            self._log.warning(
                "insufficient_data_for_fit",
                rows=len(features),
                required=self.vol_window * 2,
            )
            return self

        # Standardise features for HMM
        self._feat_mean = features.mean(axis=0)
        self._feat_std = features.std(axis=0)
        self._feat_std[self._feat_std == 0] = 1.0
        features_scaled = (features - self._feat_mean) / self._feat_std

        # 1. HMM
        self._fit_hmm(features_scaled)
        self._label_states(features_scaled)

        # 2. GARCH (can fail on certain data distributions)
        clean_lr = log_returns[~np.isnan(log_returns)]
        if len(clean_lr) > 50:
            try:
                self._fit_garch(clean_lr)
            except Exception:
                self._log.warning("garch_fit_failed_in_fit", exc_info=True)
                # Fall back to HMM-only: set wide GARCH thresholds so it
                # classifies everything as "normal vol"
                self._garch_q25 = 0.0
                self._garch_q75 = float("inf")

        self._is_fitted = True
        self._log.info(
            "ensemble_fitted",
            n_states=self.n_states,
            data_points=len(features),
            converged=self._hmm_model.monitor_.converged,
        )
        return self

    # ==================================================================
    # Predict
    # ==================================================================

    def predict(self, price_data: pd.DataFrame) -> str:
        """Predict the current regime for the latest data point.

        Returns one of: ``trending_up``, ``trending_down``, ``ranging``,
        ``high_vol``.
        """
        if not self._is_fitted or self._hmm_model is None:
            self._log.warning("predict_called_before_fit")
            return "ranging"

        series = self.predict_series(price_data)
        if len(series) == 0:
            return "ranging"
        return series.iloc[-1]

    def predict_series(self, price_data: pd.DataFrame) -> pd.Series:
        """Return a regime label for each row (after warm-up period).

        The returned Series is aligned with the *end* of the input
        DataFrame.  Rows consumed by warm-up are labelled ``"unknown"``.
        """
        if not self._is_fitted or self._hmm_model is None:
            return pd.Series(["ranging"] * len(price_data), index=price_data.index)

        df = self._ensure_close(price_data)
        features = self._build_features(df)
        features_scaled = self._scale_features(features)
        log_returns = self._log_returns(df)

        if len(features_scaled) == 0:
            return pd.Series(["ranging"] * len(price_data), index=price_data.index)

        # Number of rows consumed by feature engineering (for alignment)
        # features length = len(log_returns) - (vol_window - 1) minus NaN rows
        # We align all sub-models to features length
        feat_len = len(features_scaled)

        # 1. HMM labels (one per feature row)
        hmm_labels = self._hmm_predict_series(features_scaled)

        # 2. GARCH labels -- use the tail of log_returns matching features
        #    log_returns is 1 shorter than df; features start at vol_window
        #    so the aligned log_returns slice is log_returns[vol_window-1:]
        lr_aligned = log_returns[self.vol_window - 1 :]
        # Trim to same length as features (NaN removal may have shortened it)
        lr_aligned = lr_aligned[: feat_len]
        if len(lr_aligned) < feat_len:
            # Pad front if needed
            lr_aligned = np.concatenate(
                [np.zeros(feat_len - len(lr_aligned)), lr_aligned]
            )
        garch_labels = self._garch_predict_series(lr_aligned)

        # 3. Wasserstein labels
        rolling_mean = pd.Series(lr_aligned).rolling(self.vol_window).mean().values
        wass_labels = self._wasserstein_predict_series(lr_aligned, rolling_mean)

        # Trim all to common length
        min_len = min(len(hmm_labels), len(garch_labels), len(wass_labels))
        hmm_labels = hmm_labels[-min_len:]
        garch_labels = garch_labels[-min_len:]
        wass_labels = wass_labels[-min_len:]

        # Ensemble vote
        ensemble = self._ensemble_vote(hmm_labels, garch_labels, wass_labels)

        # Pad front with "unknown" for rows consumed by feature engineering
        pad_len = len(price_data) - len(ensemble)
        full_labels = ["unknown"] * pad_len + ensemble
        return pd.Series(full_labels, index=price_data.index)

    # ==================================================================
    # Convenience
    # ==================================================================

    def get_regime_history(
        self,
        price_data: pd.DataFrame,
        lookback_days: int = 30,
    ) -> pd.DataFrame:
        """Return a DataFrame of ``(timestamp, regime)`` for recent history."""
        df = self._ensure_close(price_data)

        if "timestamp" in df.columns:
            df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
            cutoff = df["timestamp"].max() - timedelta(days=lookback_days)
            df = df[df["timestamp"] >= cutoff].copy()
        else:
            bars = lookback_days * 96
            df = df.tail(bars).copy()

        regimes = self.predict_series(df)
        result = pd.DataFrame({
            "timestamp": df["timestamp"].values if "timestamp" in df.columns else range(len(df)),
            "regime": regimes.values,
        })
        return result

    def retrain_weekly(self, price_data: pd.DataFrame) -> None:
        """Re-fit the model -- intended to be called on a weekly schedule."""
        self._log.info("weekly_retrain_start")
        self.fit(price_data)
        self._log.info("weekly_retrain_complete")

    def get_state_statistics(self) -> dict[str, Any]:
        """Return means and covariances for each labelled state."""
        if not self._is_fitted or self._hmm_model is None:
            return {}

        stats: dict[str, Any] = {}
        for state_idx, label in self._state_label_map.items():
            stats[label] = {
                "mean_log_return": float(self._hmm_model.means_[state_idx, 0]),
                "mean_volatility": float(self._hmm_model.means_[state_idx, 1]),
                "transition_probs": {
                    self._state_label_map.get(j, f"state_{j}"): float(
                        self._hmm_model.transmat_[state_idx, j]
                    )
                    for j in range(self.n_states)
                },
                "garch_vol_thresholds": {
                    "q25": self._garch_q25,
                    "q75": self._garch_q75,
                },
            }
        return stats

    # ==================================================================
    # Helpers
    # ==================================================================

    def _scale_features(self, features: np.ndarray) -> np.ndarray:
        """Apply the same standardisation used during fit."""
        return (features - self._feat_mean) / self._feat_std

    @staticmethod
    def _ensure_close(df: pd.DataFrame) -> pd.DataFrame:
        """If ``close`` column is missing, compute mid-price from bid/ask."""
        if "close" not in df.columns:
            if "bid_close" in df.columns and "ask_close" in df.columns:
                df = df.copy()
                df["close"] = (df["bid_close"] + df["ask_close"]) / 2
            else:
                raise ValueError(
                    "DataFrame must have 'close' or 'bid_close'+'ask_close' columns"
                )
        return df
