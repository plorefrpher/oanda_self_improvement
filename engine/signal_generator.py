"""Strategy evaluation and signal generation."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import pandas as pd
import structlog

from strategies.base import BaseStrategy, Signal, Direction, HOLD_SIGNAL

log = structlog.get_logger(__name__)


@dataclass
class AnnotatedSignal:
    """A signal enriched with strategy and pair metadata."""

    signal: Signal
    strategy: BaseStrategy
    strategy_name: str
    pair: str
    timestamp: datetime


class SignalGenerator:
    """Evaluates all active strategies against current market data."""

    def __init__(self, min_confidence: float = 0.0) -> None:
        self.min_confidence = min_confidence
        self._log = log.bind(component="signal_generator")

    def evaluate_all_strategies(
        self,
        candle_data: dict[str, pd.DataFrame],
        strategies: list[BaseStrategy],
    ) -> list[AnnotatedSignal]:
        """Run every active strategy against its target pairs.

        Parameters
        ----------
        candle_data : dict mapping pair name -> DataFrame of recent candles.
                      Each DataFrame must have at least: open, high, low, close, volume.
        strategies : list of BaseStrategy instances to evaluate.

        Returns
        -------
        list of AnnotatedSignal with actionable (BUY/SELL) signals only.
        """
        now = datetime.now(timezone.utc)
        utc_hour = now.hour
        results: list[AnnotatedSignal] = []

        for strategy in strategies:
            # Session filter: skip strategies outside their trading window
            if not strategy.is_session_active(utc_hour):
                self._log.debug("session_inactive", strategy=strategy.name,
                                utc_hour=utc_hour)
                continue

            for pair in strategy.pairs:
                df = candle_data.get(pair)
                if df is None or df.empty:
                    self._log.debug("no_data_for_pair", strategy=strategy.name,
                                    pair=pair)
                    continue

                try:
                    signal = self._evaluate_single(strategy, df.copy(), pair)
                except Exception:
                    self._log.exception("strategy_evaluation_failed",
                                        strategy=strategy.name, pair=pair)
                    continue

                if signal is None or not signal.is_actionable:
                    continue

                # Confidence filter
                if signal.confidence < self.min_confidence:
                    self._log.debug("low_confidence_signal",
                                    strategy=strategy.name, pair=pair,
                                    confidence=signal.confidence)
                    continue

                # Risk-reward filter: require at least 1:1
                if signal.risk_reward_ratio < 1.0:
                    self._log.info("poor_rr_ratio", strategy=strategy.name,
                                   pair=pair, rr=signal.risk_reward_ratio)
                    continue

                annotated = AnnotatedSignal(
                    signal=signal,
                    strategy=strategy,
                    strategy_name=strategy.name,
                    pair=pair,
                    timestamp=now,
                )
                results.append(annotated)
                self._log.info(
                    "signal_generated",
                    strategy=strategy.name,
                    pair=pair,
                    direction=signal.direction.value,
                    entry=signal.entry_price,
                    sl=signal.stop_loss,
                    tp=signal.take_profit,
                    confidence=signal.confidence,
                    rr=signal.risk_reward_ratio,
                )

        self._log.info("evaluation_complete", strategies=len(strategies),
                       signals=len(results))
        return results

    @staticmethod
    def _evaluate_single(
        strategy: BaseStrategy, df: pd.DataFrame, pair: str
    ) -> Signal:
        """Calculate indicators then generate signal for one strategy+pair."""
        strategy.apply_pair_params(pair)
        df = strategy.calculate_indicators(df)
        signal = strategy.generate_signal(df, pair)
        strategy.reset_params()
        return signal
