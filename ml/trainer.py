"""LightGBM + XGBoost training pipeline with walk-forward support."""
from __future__ import annotations

import os
import pickle
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
import structlog

log = structlog.get_logger(__name__)


@dataclass
class TrainResult:
    """Container for training results."""
    model: Any = None
    accuracy: float = 0.0
    f1: float = 0.0
    auc: float = 0.0
    feature_importances: dict[str, float] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)


class MLTrainer:
    """Trains LightGBM and XGBoost classifiers with conservative defaults."""

    # Conservative LightGBM parameters to prevent overfitting
    LGBM_PARAMS = {
        "objective": "multiclass",
        "num_class": 3,
        "metric": "multi_logloss",
        "num_leaves": 31,
        "max_depth": 6,
        "min_child_samples": 50,
        "learning_rate": 0.05,
        "n_estimators": 300,
        "subsample": 0.7,
        "colsample_bytree": 0.7,
        "reg_alpha": 0.1,
        "reg_lambda": 1.0,
        "verbose": -1,
        "random_state": 42,
    }

    # Conservative XGBoost parameters
    XGB_PARAMS = {
        "objective": "multi:softprob",
        "num_class": 3,
        "max_depth": 4,
        "min_child_weight": 50,
        "learning_rate": 0.05,
        "n_estimators": 300,
        "subsample": 0.7,
        "colsample_bytree": 0.7,
        "reg_alpha": 0.1,
        "reg_lambda": 1.0,
        "verbosity": 0,
        "random_state": 42,
        "eval_metric": "mlogloss",
    }

    def __init__(self, model_dir: str | None = None):
        self.model_dir = model_dir or os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "..", "models"
        )
        os.makedirs(self.model_dir, exist_ok=True)

    def train(
        self,
        X: pd.DataFrame | np.ndarray,
        y: pd.Series | np.ndarray,
        model_type: str = "lightgbm",
        params_override: dict | None = None,
    ) -> TrainResult:
        """Train a single model.

        Parameters
        ----------
        X : feature matrix
        y : labels (expected values: -1, 0, 1 -- mapped to 0, 1, 2 internally)
        model_type : "lightgbm" or "xgboost"
        params_override : optional parameter overrides
        """
        # Validate params_override bounds
        if params_override:
            assert params_override.get("min_child_samples", 50) >= 20, \
                f"min_child_samples must be >= 20, got {params_override.get('min_child_samples')}"
            assert params_override.get("num_leaves", 31) <= 63, \
                f"num_leaves must be <= 63, got {params_override.get('num_leaves')}"

        # Map labels: {-1, 0, 1} -> {0, 1, 2} for multiclass
        y_mapped = self._map_labels(y)

        if model_type == "lightgbm":
            return self._train_lgbm(X, y_mapped, params_override)
        elif model_type == "xgboost":
            return self._train_xgb(X, y_mapped, params_override)
        else:
            raise ValueError(f"Unknown model_type: {model_type}")

    def train_ensemble(
        self,
        X: pd.DataFrame | np.ndarray,
        y: pd.Series | np.ndarray,
    ) -> TrainResult:
        """Train both LightGBM and XGBoost, return an ensemble wrapper."""
        lgbm_result = self.train(X, y, model_type="lightgbm")
        xgb_result = self.train(X, y, model_type="xgboost")

        ensemble = EnsembleModel(
            models=[lgbm_result.model, xgb_result.model],
            weights=[0.5, 0.5],
        )

        # Compute ensemble accuracy from actual ensemble predictions
        # Re-split to get validation set for ensemble scoring
        from sklearn.model_selection import train_test_split
        from sklearn.metrics import accuracy_score, f1_score

        y_mapped = self._map_labels(y)
        X_tr, X_val, y_tr, y_val = train_test_split(
            X, y_mapped, test_size=0.2, shuffle=False
        )

        lgbm_proba = lgbm_result.model.predict_proba(X_val)
        xgb_proba = xgb_result.model.predict_proba(X_val)
        ensemble_proba = (lgbm_proba + xgb_proba) / 2
        ensemble_preds = ensemble_proba.argmax(axis=1)
        ensemble_accuracy = accuracy_score(y_val, ensemble_preds)
        ensemble_f1 = f1_score(y_val, ensemble_preds, average="weighted", zero_division=0)

        result = TrainResult(
            model=ensemble,
            accuracy=ensemble_accuracy,
            f1=ensemble_f1,
            auc=(lgbm_result.auc + xgb_result.auc) / 2,
            feature_importances=lgbm_result.feature_importances,
            metadata={
                "type": "ensemble",
                "lgbm_accuracy": lgbm_result.accuracy,
                "xgb_accuracy": xgb_result.accuracy,
                "ensemble_accuracy": ensemble_accuracy,
            },
        )

        log.info(
            "ensemble_trained",
            lgbm_acc=round(lgbm_result.accuracy, 4),
            xgb_acc=round(xgb_result.accuracy, 4),
            ensemble_acc=round(ensemble_accuracy, 4),
        )
        return result

    def walk_forward_train(
        self,
        df: pd.DataFrame,
        feature_engine,
        is_bars: int = 2000,
        oos_bars: int = 500,
        model_type: str = "lightgbm",
    ) -> list[dict]:
        """Walk-forward training: train on IS window, predict OOS, roll forward.

        Parameters
        ----------
        df : DataFrame with OHLCV + feature columns (or raw -- features computed here)
        feature_engine : FeatureEngine instance
        is_bars : in-sample window size
        oos_bars : out-of-sample window size

        Returns
        -------
        List of dicts with OOS predictions and metrics per fold.
        """
        from ml.label_generator import generate_labels

        # Compute features if not already present
        feat_cols = feature_engine.feature_columns(df)
        if not feat_cols:
            df = feature_engine.compute_features(df)
            feat_cols = feature_engine.feature_columns(df)

        # Generate labels
        labels = generate_labels(df)
        df = df.copy()
        df["label"] = labels

        # Drop rows with NaN features or labels
        valid_mask = df[feat_cols + ["label"]].notna().all(axis=1)
        df_valid = df[valid_mask].reset_index(drop=True)

        if len(df_valid) < is_bars + oos_bars:
            log.warning(
                "walk_forward_insufficient_data",
                available=len(df_valid),
                needed=is_bars + oos_bars,
            )
            return []

        results = []
        start = 0

        while start + is_bars + oos_bars <= len(df_valid):
            is_end = start + is_bars
            oos_end = is_end + oos_bars

            X_is = df_valid[feat_cols].iloc[start:is_end]
            y_is = df_valid["label"].iloc[start:is_end]
            X_oos = df_valid[feat_cols].iloc[is_end:oos_end]
            y_oos = df_valid["label"].iloc[is_end:oos_end]

            # Train
            train_result = self.train(X_is, y_is, model_type=model_type)

            # Predict OOS
            y_mapped_oos = self._map_labels(y_oos)
            if hasattr(train_result.model, "predict_proba"):
                proba = train_result.model.predict_proba(X_oos)
                preds = np.argmax(proba, axis=1)
            else:
                preds = train_result.model.predict(X_oos)

            oos_accuracy = float(np.mean(preds == y_mapped_oos))

            fold_result = {
                "fold_start": start,
                "is_end": is_end,
                "oos_end": oos_end,
                "is_accuracy": train_result.accuracy,
                "oos_accuracy": oos_accuracy,
                "model": train_result.model,
            }
            results.append(fold_result)

            log.info(
                "walk_forward_fold",
                fold=len(results),
                is_acc=round(train_result.accuracy, 4),
                oos_acc=round(oos_accuracy, 4),
            )

            start += oos_bars  # Roll forward

        return results

    def save_model(self, model, name: str) -> str:
        """Persist model to disk using pickle. Returns file path.

        Note: pickle is used because LightGBM/XGBoost model objects cannot
        be serialized with JSON. Only load models you have trained yourself.
        """
        path = os.path.join(self.model_dir, f"{name}.pkl")
        with open(path, "wb") as f:
            pickle.dump(model, f)
        log.info("model_saved", path=path)
        return path

    def load_model(self, name: str):
        """Load a previously saved model from disk.

        Warning: only load models that were trained by this system.
        """
        path = os.path.join(self.model_dir, f"{name}.pkl")
        if not os.path.exists(path):
            log.warning("model_not_found", path=path)
            return None
        with open(path, "rb") as f:
            model = pickle.load(f)  # noqa: S301 -- trusted internal models only
        log.info("model_loaded", path=path)
        return model

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------
    @staticmethod
    def _map_labels(y) -> np.ndarray:
        """Map {-1, 0, 1} labels to {0, 1, 2} for multiclass classifiers."""
        arr = np.asarray(y, dtype=float)
        return (arr + 1).astype(int)  # -1->0, 0->1, 1->2

    def _train_lgbm(self, X, y, params_override) -> TrainResult:
        import lightgbm as lgb
        from sklearn.model_selection import train_test_split
        from sklearn.metrics import accuracy_score, f1_score

        params = {**self.LGBM_PARAMS, **(params_override or {})}

        X_tr, X_val, y_tr, y_val = train_test_split(
            X, y, test_size=0.2, shuffle=False
        )

        model = lgb.LGBMClassifier(**params)
        model.fit(
            X_tr, y_tr,
            eval_set=[(X_val, y_val)],
        )

        preds = model.predict(X_val)
        acc = accuracy_score(y_val, preds)
        f1 = f1_score(y_val, preds, average="weighted", zero_division=0)

        # Feature importances
        feat_imp = {}
        if hasattr(X, "columns"):
            for col, imp in zip(X.columns, model.feature_importances_):
                feat_imp[col] = float(imp)

        log.info("lgbm_trained", accuracy=round(acc, 4), f1=round(f1, 4))
        return TrainResult(
            model=model, accuracy=acc, f1=f1,
            feature_importances=feat_imp,
            metadata={"type": "lightgbm", "params": params},
        )

    def _train_xgb(self, X, y, params_override) -> TrainResult:
        import xgboost as xgb
        from sklearn.model_selection import train_test_split
        from sklearn.metrics import accuracy_score, f1_score

        params = {**self.XGB_PARAMS, **(params_override or {})}

        X_tr, X_val, y_tr, y_val = train_test_split(
            X, y, test_size=0.2, shuffle=False
        )

        model = xgb.XGBClassifier(**params)
        model.fit(
            X_tr, y_tr,
            eval_set=[(X_val, y_val)],
            verbose=False,
        )

        preds = model.predict(X_val)
        acc = accuracy_score(y_val, preds)
        f1 = f1_score(y_val, preds, average="weighted", zero_division=0)

        feat_imp = {}
        if hasattr(X, "columns"):
            for col, imp in zip(X.columns, model.feature_importances_):
                feat_imp[col] = float(imp)

        log.info("xgb_trained", accuracy=round(acc, 4), f1=round(f1, 4))
        return TrainResult(
            model=model, accuracy=acc, f1=f1,
            feature_importances=feat_imp,
            metadata={"type": "xgboost", "params": params},
        )


class EnsembleModel:
    """Simple weighted-average ensemble of classifiers."""

    def __init__(self, models: list, weights: list[float] | None = None):
        self.models = models
        self.weights = weights or [1.0 / len(models)] * len(models)

    def predict_proba(self, X) -> np.ndarray:
        """Weighted average of predicted probabilities."""
        probas = []
        for model, w in zip(self.models, self.weights):
            if hasattr(model, "predict_proba"):
                probas.append(w * model.predict_proba(X))
            else:
                # Fallback: one-hot from hard predictions
                preds = model.predict(X)
                n_classes = 3
                onehot = np.zeros((len(preds), n_classes))
                for i, p in enumerate(preds):
                    onehot[i, int(p)] = 1.0
                probas.append(w * onehot)
        return np.sum(probas, axis=0)

    def predict(self, X) -> np.ndarray:
        """Hard prediction from averaged probabilities."""
        proba = self.predict_proba(X)
        return np.argmax(proba, axis=1)
