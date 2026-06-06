"""Instrument scoring and pair rotation.

Scores currency pairs by tradability using a composite metric of
spread-to-ATR ratio, ADX strength, Hurst exponent, and volatility.
Includes correlation-based concentration risk checks.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
import structlog
from ta.trend import ADXIndicator
from ta.volatility import AverageTrueRange

log = structlog.get_logger(service="instrument_scorer")

# Default scoring weights (from config/settings.yaml)
DEFAULT_WEIGHTS = {
    "spread_to_atr": 0.4,
    "adx_strength": 0.2,
    "hurst_exponent": 0.2,
    "volatility": 0.2,
}

# Maximum pairwise correlation before triggering concentration warning
MAX_CORRELATION = 0.85


@dataclass
class PairScore:
    """Detailed scoring breakdown for a single pair."""

    pair: str
    composite_score: float
    spread_to_atr_score: float
    adx_score: float
    hurst_score: float
    volatility_score: float
    raw_spread_to_atr: float
    raw_adx: float
    raw_hurst: float
    raw_volatility: float

    def summary(self) -> dict[str, Any]:
        return {
            "pair": self.pair,
            "composite": round(self.composite_score, 4),
            "spread_to_atr": round(self.spread_to_atr_score, 4),
            "adx": round(self.adx_score, 4),
            "hurst": round(self.hurst_score, 4),
            "volatility": round(self.volatility_score, 4),
        }


class InstrumentScorer:
    """Scores and ranks currency pairs for tradability.

    Usage::

        scorer = InstrumentScorer()
        ranked = scorer.rank_pairs(pairs_data)
        active = scorer.get_active_pairs(pairs_data, threshold=0.5)
    """

    def __init__(
        self,
        weights: dict[str, float] | None = None,
        atr_period: int = 14,
        adx_period: int = 14,
        hurst_max_lag: int = 100,
        vol_window: int = 20,
    ) -> None:
        self.weights = weights or dict(DEFAULT_WEIGHTS)
        self.atr_period = atr_period
        self.adx_period = adx_period
        self.hurst_max_lag = hurst_max_lag
        self.vol_window = vol_window
        self._log = log.bind(component="instrument_scorer")

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def score_pair(self, pair: str, data: pd.DataFrame) -> PairScore:
        """Compute a composite tradability score for a single pair.

        Parameters
        ----------
        pair:
            Currency pair identifier, e.g. ``"EUR_USD"``.
        data:
            Price DataFrame with bid/ask OHLC columns or mid-price
            ``open, high, low, close`` columns.

        Returns
        -------
        PairScore with composite in [0, 1] (higher = more tradable).
        """
        df = self._ensure_ohlc(data)

        # --- Raw metrics ---
        raw_spread_to_atr = self._spread_to_atr(df, pair)
        raw_adx = self._adx(df)
        raw_hurst = self._hurst_exponent(df)
        raw_vol = self._volatility(df)

        # --- Normalise to [0, 1] scores ---
        # Spread-to-ATR: lower is better -> invert
        spread_score = max(0.0, 1.0 - raw_spread_to_atr)

        # ADX: higher is better (more trending = more tradable)
        # Scale: 0-50 -> 0-1
        adx_score = min(1.0, raw_adx / 50.0)

        # Hurst: > 0.5 = trending, < 0.5 = mean-reverting
        # Both extremes are tradable; 0.5 (random walk) is worst
        hurst_score = abs(raw_hurst - 0.5) * 2.0

        # Volatility: normalised score.  Mid-range vol is best for most
        # strategies.  Very low vol = no opportunity, very high = risky.
        # Use a bell-curve-like mapping centered around 0.5 percentile.
        vol_score = self._vol_score(raw_vol)

        # --- Weighted composite ---
        composite = (
            self.weights["spread_to_atr"] * spread_score
            + self.weights["adx_strength"] * adx_score
            + self.weights["hurst_exponent"] * hurst_score
            + self.weights["volatility"] * vol_score
        )

        return PairScore(
            pair=pair,
            composite_score=composite,
            spread_to_atr_score=spread_score,
            adx_score=adx_score,
            hurst_score=hurst_score,
            volatility_score=vol_score,
            raw_spread_to_atr=raw_spread_to_atr,
            raw_adx=raw_adx,
            raw_hurst=raw_hurst,
            raw_volatility=raw_vol,
        )

    def rank_pairs(
        self, pairs_data: dict[str, pd.DataFrame]
    ) -> list[tuple[str, float, PairScore]]:
        """Score and rank all pairs, highest composite first.

        Returns list of ``(pair, composite_score, PairScore)`` tuples.
        """
        scores: list[tuple[str, float, PairScore]] = []
        for pair, df in pairs_data.items():
            try:
                ps = self.score_pair(pair, df)
                scores.append((pair, ps.composite_score, ps))
            except Exception:
                self._log.warning("scoring_failed", pair=pair, exc_info=True)

        scores.sort(key=lambda x: x[1], reverse=True)
        self._log.info(
            "pairs_ranked",
            ranking=[(p, round(s, 4)) for p, s, _ in scores],
        )
        return scores

    def get_active_pairs(
        self,
        pairs_data: dict[str, pd.DataFrame],
        threshold: float = 0.4,
        max_pairs: int = 6,
    ) -> list[str]:
        """Return pairs above the score threshold, respecting max count."""
        ranked = self.rank_pairs(pairs_data)
        active = [pair for pair, score, _ in ranked if score >= threshold]
        return active[:max_pairs]

    def correlation_check(
        self,
        pairs_data: dict[str, pd.DataFrame],
        active_pairs: list[str],
        max_corr: float = MAX_CORRELATION,
    ) -> list[tuple[str, str, float]]:
        """Check pairwise return correlations for concentration risk.

        Returns list of ``(pair_a, pair_b, correlation)`` for pairs
        exceeding ``max_corr``.
        """
        returns: dict[str, pd.Series] = {}
        for pair in active_pairs:
            if pair not in pairs_data:
                continue
            df = self._ensure_ohlc(pairs_data[pair])
            returns[pair] = df["close"].pct_change().dropna()

        if len(returns) < 2:
            return []

        # Align all return series by timestamp index
        ret_df = pd.concat(returns.values(), axis=1, keys=returns.keys())
        ret_df = ret_df.dropna()
        if ret_df.empty:
            return []

        corr_matrix = ret_df.corr()
        violations: list[tuple[str, str, float]] = []

        pairs_list = list(returns.keys())
        for i in range(len(pairs_list)):
            for j in range(i + 1, len(pairs_list)):
                c = corr_matrix.loc[pairs_list[i], pairs_list[j]]
                if abs(c) > max_corr:
                    violations.append((pairs_list[i], pairs_list[j], float(c)))
                    self._log.warning(
                        "high_correlation",
                        pair_a=pairs_list[i],
                        pair_b=pairs_list[j],
                        correlation=round(float(c), 4),
                    )

        return violations

    def get_correlation_matrix(
        self, pairs_data: dict[str, pd.DataFrame]
    ) -> pd.DataFrame:
        """Return full pairwise return correlation matrix."""
        returns: dict[str, pd.Series] = {}
        for pair, df in pairs_data.items():
            df_c = self._ensure_ohlc(df)
            returns[pair] = df_c["close"].pct_change().dropna()

        ret_df = pd.DataFrame(returns).dropna()
        return ret_df.corr()

    # ------------------------------------------------------------------
    # Metric implementations
    # ------------------------------------------------------------------

    def _spread_to_atr(self, df: pd.DataFrame, pair: str) -> float:
        """Average spread as a fraction of ATR."""
        if "ask_close" in df.columns and "bid_close" in df.columns:
            spread = (df["ask_close"] - df["bid_close"]).mean()
        else:
            # Estimate spread from pair type
            spread = 0.0002 if "JPY" not in pair else 0.02

        atr_ind = AverageTrueRange(
            high=df["high"], low=df["low"], close=df["close"],
            window=self.atr_period,
        )
        atr = atr_ind.average_true_range()
        mean_atr = atr.dropna().mean()

        if mean_atr == 0:
            return 1.0
        return float(spread / mean_atr)

    def _adx(self, df: pd.DataFrame) -> float:
        """Current ADX value."""
        adx_ind = ADXIndicator(
            high=df["high"], low=df["low"], close=df["close"],
            window=self.adx_period,
        )
        adx_series = adx_ind.adx().dropna()
        if adx_series.empty:
            return 0.0
        return float(adx_series.iloc[-1])

    def _hurst_exponent(self, df: pd.DataFrame) -> float:
        """Compute Hurst exponent via rescaled range (R/S) analysis.

        H > 0.5: trending (persistent)
        H = 0.5: random walk
        H < 0.5: mean-reverting (anti-persistent)
        """
        close = df["close"].dropna().values
        if len(close) < 40:
            return 0.5  # not enough data, assume random walk

        max_lag = min(self.hurst_max_lag, len(close) // 2)
        lags = range(2, max_lag)
        tau: list[float] = []
        rs_values: list[float] = []

        for lag in lags:
            # Split into non-overlapping sub-series
            n_subseries = len(close) // lag
            if n_subseries < 1:
                continue

            rs_list: list[float] = []
            for k in range(n_subseries):
                subseries = close[k * lag: (k + 1) * lag]
                if len(subseries) < 2:
                    continue
                mean_val = np.mean(subseries)
                deviations = subseries - mean_val
                cumulative = np.cumsum(deviations)
                r = np.max(cumulative) - np.min(cumulative)
                s = np.std(subseries, ddof=1)
                if s > 0:
                    rs_list.append(r / s)

            if rs_list:
                tau.append(lag)
                rs_values.append(np.mean(rs_list))

        if len(tau) < 3:
            return 0.5

        # Filter out zero R/S values to avoid log(0) = -inf
        tau_arr = np.array(tau)
        rs_arr = np.array(rs_values)
        valid = rs_arr > 0
        tau_arr = tau_arr[valid]
        rs_arr = rs_arr[valid]

        if len(tau_arr) < 3:
            return 0.5

        log_tau = np.log(tau_arr)
        log_rs = np.log(rs_arr)

        # Linear regression: log(R/S) = H * log(n) + c
        try:
            coeffs = np.polyfit(log_tau, log_rs, 1)
            hurst = float(coeffs[0])
            # Clamp to [0, 1]
            return max(0.0, min(1.0, hurst))
        except Exception:
            return 0.5

    def _volatility(self, df: pd.DataFrame) -> float:
        """Annualised realised volatility from log returns."""
        close = df["close"].dropna()
        if len(close) < 2:
            return 0.0
        close = close.clip(lower=1e-10)
        log_ret = np.log(close / close.shift(1)).dropna()
        # Annualise: M15 bars -> ~35,040 per year (365.25 * 96)
        annual_factor = np.sqrt(35_040)
        return float(log_ret.std() * annual_factor)

    @staticmethod
    def _vol_score(annualised_vol: float) -> float:
        """Map annualised volatility to a [0,1] score.

        Sweet spot around 5-15% annualised vol for forex.
        Very low (<2%) or very high (>30%) penalised.
        """
        if annualised_vol <= 0:
            return 0.0
        # Bell-curve: peak at ~10%, sigma ~8%
        return float(np.exp(-0.5 * ((annualised_vol - 0.10) / 0.08) ** 2))

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _ensure_ohlc(df: pd.DataFrame) -> pd.DataFrame:
        """Ensure mid-price OHLC columns exist."""
        if "close" in df.columns and "high" in df.columns and "low" in df.columns:
            return df
        if "bid_close" in df.columns and "ask_close" in df.columns:
            df = df.copy()
            df["open"] = (df["bid_open"] + df["ask_open"]) / 2
            df["high"] = (df["bid_high"] + df["ask_high"]) / 2
            df["low"] = (df["bid_low"] + df["ask_low"]) / 2
            df["close"] = (df["bid_close"] + df["ask_close"]) / 2
            return df
        raise ValueError(
            "DataFrame must have OHLC columns or bid/ask OHLC columns"
        )
