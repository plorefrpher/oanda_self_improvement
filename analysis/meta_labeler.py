"""LightGBM meta-labeling model.

Trains a binary classifier on (features, triple_barrier_labels) to filter
signals -- only those with meta-label confidence above a threshold are kept.
"""
from __future__ import annotations

import pickle
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import structlog

log = structlog.get_logger("meta_labeler")

try:
    import lightgbm as lgb
except ImportError:
    lgb = None  # type: ignore[assignment]


class MetaLabeler:
    """LightGBM meta-model wrapper for signal filtering.

    Parameters
    ----------
    params : dict, optional
        LightGBM parameters.  Defaults are intentionally conservative
        to avoid overfitting on small forex datasets.
    """

    DEFAULT_PARAMS: dict[str, Any] = {
        "objective": "binary",
        "metric": "binary_logloss",
        "num_leaves": 15,
        "max_depth": 4,
        "min_child_samples": 50,
        "learning_rate": 0.05,
        "n_estimators": 300,
        "subsample": 0.8,
        "colsample_bytree": 0.8,
        "verbose": -1,
        "random_state": 42,
    }

    def __init__(self, params: dict[str, Any] | None = None) -> None:
        if lgb is None:
            raise ImportError("lightgbm is required: pip install lightgbm")
        self.params = {**self.DEFAULT_PARAMS, **(params or {})}
        self.model: lgb.LGBMClassifier | None = None
        self.feature_names: list[str] = []

    # ------------------------------------------------------------------
    # Training
    # ------------------------------------------------------------------

    def train(self, X: pd.DataFrame, y: pd.Series | np.ndarray) -> "MetaLabeler":
        """Train meta-model on features and binary labels.

        Parameters
        ----------
        X : pd.DataFrame
            Feature matrix (output of ``build_features``).
        y : array-like
            Binary labels -- 1 for profitable signal, 0 for unprofitable.
            (Triple-barrier +1 -> 1,  -1/0 -> 0.)

        Returns
        -------
        self
        """
        y_binary = np.where(np.asarray(y) == 1, 1, 0)

        self.feature_names = list(X.columns)

        # Drop rows with NaN
        mask = X.notna().all(axis=1)
        X_clean = X.loc[mask]
        y_clean = y_binary[mask.values]

        if len(X_clean) < self.params.get("min_child_samples", 50) * 2:
            log.warning(
                "meta_labeler_insufficient_data",
                rows=len(X_clean),
                min_required=self.params.get("min_child_samples", 50) * 2,
            )

        self.model = lgb.LGBMClassifier(**self.params)
        self.model.fit(X_clean, y_clean)

        log.info(
            "meta_labeler_trained",
            n_samples=len(X_clean),
            positive_rate=round(float(y_clean.mean()), 4),
            n_features=len(self.feature_names),
        )
        return self

    # ------------------------------------------------------------------
    # Inference
    # ------------------------------------------------------------------

    def predict_proba(self, X: pd.DataFrame) -> np.ndarray:
        """Return probability of positive class (profitable signal).

        Parameters
        ----------
        X : pd.DataFrame
            Feature matrix aligned to ``self.feature_names``.

        Returns
        -------
        np.ndarray
            1-D array of probabilities, shape (n_samples,).
            NaN-rows get probability 0.0 (conservative).
        """
        if self.model is None:
            raise RuntimeError("Model not trained yet -- call train() first.")

        X_aligned = X.reindex(columns=self.feature_names)
        mask = X_aligned.notna().all(axis=1)

        probs = np.zeros(len(X_aligned), dtype=float)
        if mask.any():
            probs[mask.values] = self.model.predict_proba(X_aligned.loc[mask])[:, 1]

        return probs

    # ------------------------------------------------------------------
    # Signal filtering
    # ------------------------------------------------------------------

    def filter_signals(
        self,
        signals: pd.DataFrame,
        features: pd.DataFrame,
        threshold: float = 0.55,
    ) -> pd.DataFrame:
        """Keep only signals whose meta-label confidence exceeds *threshold*.

        Parameters
        ----------
        signals : pd.DataFrame
            Signal rows (must share index with *features*).
        features : pd.DataFrame
            Feature matrix from ``build_features``.
        threshold : float
            Minimum predicted probability to keep a signal.

        Returns
        -------
        pd.DataFrame
            Filtered subset of *signals*.
        """
        if self.model is None:
            log.warning("meta_labeler_not_trained_passthrough")
            return signals

        probs = self.predict_proba(features)
        keep = probs >= threshold
        n_filtered = int((~keep).sum())

        log.info(
            "meta_filter_applied",
            total=len(signals),
            kept=int(keep.sum()),
            filtered=n_filtered,
            threshold=threshold,
        )

        return signals[keep]

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def save(self, path: str | Path) -> None:
        """Save model to disk using pickle (required for LightGBM model objects)."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "wb") as f:
            pickle.dump(
                {
                    "model": self.model,
                    "params": self.params,
                    "feature_names": self.feature_names,
                },
                f,
            )
        log.info("meta_labeler_saved", path=str(path))

    def load(self, path: str | Path) -> "MetaLabeler":
        """Load model from disk using pickle (required for LightGBM model objects)."""
        path = Path(path)
        with open(path, "rb") as f:
            data = pickle.load(f)  # noqa: S301 -- pickle needed for LightGBM models
        self.model = data["model"]
        self.params = data["params"]
        self.feature_names = data["feature_names"]
        log.info("meta_labeler_loaded", path=str(path))
        return self
