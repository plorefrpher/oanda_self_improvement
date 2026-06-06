"""ML Ensemble strategy -- uses LightGBM + XGBoost model for signal generation."""
from __future__ import annotations

import os
from typing import Any

import numpy as np
import pandas as pd
import structlog

from strategies.base import BaseStrategy, Direction, Signal, HOLD_SIGNAL
from strategies.registry import register

log = structlog.get_logger(__name__)


@register
class MLEnsembleStrategy(BaseStrategy):
    """ML-based strategy that generates signals from a trained ensemble model.

    The model predicts {SELL=-1, HOLD=0, BUY=+1} from ~30 engineered features.
    Only acts when model confidence exceeds *min_confidence*.
    """

    name = "ml_ensemble"
    family = "ml"
    version = "1.0.0"
    compatible_regimes: list[str] = ["trending_up", "trending_down", "ranging", "high_vol"]

    parameters: dict[str, Any] = {
        "min_confidence": 0.55,  # Minimum predicted probability to act
        "atr_sl_mult": 1.5,     # Stop-loss in ATR multiples
        "atr_tp_mult": 2.5,     # Take-profit in ATR multiples
        "model_name": "ml_ensemble",  # Model filename (without .pkl)
    }

    parameter_bounds: dict[str, tuple[float, float]] = {
        "min_confidence": (0.50, 0.75),
        "atr_sl_mult": (1.0, 3.0),
        "atr_tp_mult": (1.5, 4.0),
    }

    pairs: list[str] = ["EUR_USD", "GBP_USD", "USD_JPY", "AUD_USD"]

    def __init__(self, parameters=None, pairs=None):
        super().__init__(parameters=parameters, pairs=pairs)

        # Lazy imports to avoid circular / heavy deps at module level
        from ml.feature_engine import FeatureEngine

        self.feature_engine = FeatureEngine()
        self.model = None
        self._model_load_attempted = False

    # ------------------------------------------------------------------
    # BaseStrategy interface
    # ------------------------------------------------------------------
    def required_indicators(self) -> list[str]:
        return [
            "EMA(50)", "RSI(14)", "MACD", "BB(20,2)", "ATR(14)",
            "ADX(14)", "Stochastic(14,3)",
        ]

    def calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        """Compute all ML features as 'indicators'."""
        return self.feature_engine.compute_features(df)

    def generate_signal(self, df: pd.DataFrame, pair: str, regime: str | None = None) -> Signal:
        """Generate a trade signal using the ML model.

        If no trained model is available, returns HOLD.
        """
        self.apply_pair_params(pair)

        # Session filter
        cur = df.iloc[-1] if len(df) > 0 else None
        if cur is not None:
            if "timestamp" in df.columns:
                utc_hour = pd.Timestamp(cur["timestamp"]).hour
            elif hasattr(cur.name, "hour"):
                utc_hour = cur.name.hour
            else:
                utc_hour = 12
            if not self.is_session_active(utc_hour):
                return HOLD_SIGNAL

        min_conf = self.param("min_confidence")
        sl_mult = self.param("atr_sl_mult")
        tp_mult = self.param("atr_tp_mult")

        # Ensure model is loaded
        self._ensure_model_loaded()
        if self.model is None:
            return HOLD_SIGNAL

        # Compute features
        df_feat = self.feature_engine.compute_features(df)
        feat_cols = self.feature_engine.feature_columns(df_feat)

        if not feat_cols:
            self._log.warning("ml_no_features", pair=pair)
            return HOLD_SIGNAL

        # Take last row
        last_row = df_feat[feat_cols].iloc[[-1]]

        # Check for NaN in features
        if last_row.isna().any().any():
            self._log.debug("ml_nan_features", pair=pair)
            return HOLD_SIGNAL

        # Get prediction
        try:
            proba = self.model.predict_proba(last_row)  # shape (1, 3)
            # Classes: 0=SELL(-1), 1=HOLD(0), 2=BUY(+1)
            pred_class = int(np.argmax(proba[0]))
            confidence = float(proba[0][pred_class])
        except Exception as e:
            self._log.error("ml_predict_error", pair=pair, error=str(e))
            return HOLD_SIGNAL

        # Only act if confidence exceeds threshold and prediction is not HOLD
        if pred_class == 1 or confidence < min_conf:
            return HOLD_SIGNAL

        # Determine direction
        if pred_class == 2:
            direction = Direction.BUY
        elif pred_class == 0:
            direction = Direction.SELL
        else:
            return HOLD_SIGNAL

        # Compute entry, SL, TP from ATR
        import ta
        close = float(df["close"].iloc[-1])
        atr_series = ta.volatility.AverageTrueRange(
            df["high"], df["low"], df["close"], window=14
        ).average_true_range()
        atr = float(atr_series.iloc[-1]) if not atr_series.empty else 0.0

        if atr <= 0:
            return HOLD_SIGNAL

        if direction == Direction.BUY:
            stop_loss = close - sl_mult * atr
            take_profit = close + tp_mult * atr
        else:
            stop_loss = close + sl_mult * atr
            take_profit = close - tp_mult * atr

        signal = Signal(
            direction=direction,
            entry_price=close,
            stop_loss=round(stop_loss, 5),
            take_profit=round(take_profit, 5),
            confidence=confidence,
            reason=f"ML ensemble pred={pred_class} conf={confidence:.3f}",
        )

        self._log.info(
            "ml_signal",
            pair=pair,
            direction=direction.value,
            confidence=round(confidence, 4),
            entry=close,
            sl=signal.stop_loss,
            tp=signal.take_profit,
        )

        return signal

    # ------------------------------------------------------------------
    # Model loading
    # ------------------------------------------------------------------
    def _ensure_model_loaded(self) -> None:
        """Try to load the model from disk once."""
        if self.model is not None or self._model_load_attempted:
            return

        self._model_load_attempted = True
        model_name = self.param("model_name")

        try:
            from ml.trainer import MLTrainer
            trainer = MLTrainer()
            self.model = trainer.load_model(model_name)
            if self.model:
                self._log.info("ml_model_loaded", name=model_name)
            else:
                self._log.info("ml_model_not_found", name=model_name,
                               msg="Strategy will return HOLD until model is trained")
        except Exception as e:
            self._log.error("ml_model_load_error", error=str(e))
