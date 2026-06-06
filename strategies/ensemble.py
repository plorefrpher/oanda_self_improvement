"""Voting ensemble strategy -- combines signals from multiple strategies via majority vote."""
from __future__ import annotations

from typing import Any

import pandas as pd
import structlog
import ta

from strategies.base import BaseStrategy, Direction, Signal, HOLD_SIGNAL
from strategies.registry import register

log = structlog.get_logger(__name__)


@register
class VotingEnsemble(BaseStrategy):
    """Combines signals from multiple strategies via majority vote.

    Entry logic
    -----------
    * Collects directional votes (BUY / SELL / HOLD) from each sub-strategy.
    * Only emits a signal when ``min_agreement`` sub-strategies agree on a
      direction (BUY or SELL).
    * SL/TP are ATR-based, computed from the ensemble's own parameters.

    The ensemble is registered in the strategy registry like any other
    strategy and can be backtested, CPCV-validated, and promoted through
    the standard lifecycle.
    """

    name = "voting_ensemble"
    family = "ensemble"
    version = "1.0.0"

    parameters: dict[str, Any] = {
        "atr_period": 14,
        "atr_sl_mult": 1.5,
        "atr_tp_mult": 2.5,
        "min_agreement": 3,
        "sub_strategy_names": [],  # list of strategy names to combine
    }

    parameter_bounds: dict[str, tuple[float, float]] = {
        "atr_period": (7, 21),
        "atr_sl_mult": (0.5, 3.0),
        "atr_tp_mult": (1.0, 5.0),
        "min_agreement": (2, 5),
    }

    pairs: list[str] = [
        "EUR_USD", "GBP_USD", "USD_JPY", "USD_CHF",
        "AUD_USD", "USD_CAD", "NZD_USD",
    ]

    session_hours: list[tuple[int, int]] = [(7, 16), (12, 21)]

    def __init__(
        self,
        sub_strategies: list[BaseStrategy] | None = None,
        parameters: dict[str, Any] | None = None,
        pairs: list[str] | None = None,
    ) -> None:
        super().__init__(parameters=parameters, pairs=pairs)

        self.sub_strategies: list[BaseStrategy] = sub_strategies or []
        self.min_agreement: int = int(self.param("min_agreement"))

        # If sub_strategy_names were passed in parameters but no instances,
        # lazily resolve them from the registry at first use.
        self._lazy_names: list[str] = list(self.parameters.get("sub_strategy_names", []))

    # ------------------------------------------------------------------
    # Lazy resolution of sub-strategies from the registry
    # ------------------------------------------------------------------
    def _ensure_sub_strategies(self) -> None:
        """Instantiate sub-strategies from names if they haven't been set yet."""
        if self.sub_strategies:
            return
        if not self._lazy_names:
            return
        from strategies.registry import StrategyRegistry
        registry = StrategyRegistry()
        for name in self._lazy_names:
            try:
                strat = registry.get_strategy(name)
                self.sub_strategies.append(strat)
            except KeyError:
                self._log.warning("ensemble_sub_strategy_not_found", name=name)

    # ------------------------------------------------------------------
    # Interface
    # ------------------------------------------------------------------
    def required_indicators(self) -> list[str]:
        return ["atr"]

    def calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        atr_p = int(self.param("atr_period"))
        df["atr"] = ta.volatility.AverageTrueRange(
            df["high"], df["low"], df["close"], window=atr_p
        ).average_true_range()

        # Also calculate indicators for each sub-strategy so their
        # generate_signal calls work on the enriched dataframe.
        self._ensure_sub_strategies()
        for strat in self.sub_strategies:
            try:
                df = strat.calculate_indicators(df)
            except Exception:
                self._log.warning("ensemble_sub_indicator_fail",
                                  sub=strat.name, exc_info=True)
        return df

    def generate_signal(
        self,
        df: pd.DataFrame,
        pair: str,
        regime: str | None = None,
        **kwargs,
    ) -> Signal:
        if len(df) < 3:
            return HOLD_SIGNAL

        cur = df.iloc[-1]

        # Session gate
        if "timestamp" in df.columns:
            utc_hour = pd.Timestamp(cur["timestamp"]).hour
        elif hasattr(cur.name, "hour"):
            utc_hour = cur.name.hour
        else:
            utc_hour = 12
        if not self.is_session_active(utc_hour):
            return HOLD_SIGNAL

        # Need ATR
        if pd.isna(cur.get("atr")) or cur["atr"] <= 0:
            return HOLD_SIGNAL

        # Collect votes from all sub-strategies
        self._ensure_sub_strategies()
        if not self.sub_strategies:
            self._log.warning("ensemble_no_sub_strategies")
            return HOLD_SIGNAL

        votes: dict[str, int] = {"BUY": 0, "SELL": 0, "HOLD": 0}
        vote_confidences: dict[str, list[float]] = {"BUY": [], "SELL": []}

        for strat in self.sub_strategies:
            try:
                sig = strat.generate_signal(df, pair, regime=regime)
                if sig is None:
                    votes["HOLD"] += 1
                    continue
                votes[sig.direction.value] += 1
                if sig.direction in (Direction.BUY, Direction.SELL):
                    vote_confidences[sig.direction.value].append(sig.confidence)
            except Exception:
                # Sub-strategy failed -- count as HOLD
                votes["HOLD"] += 1
                self._log.warning("ensemble_sub_signal_fail",
                                  sub=strat.name, exc_info=True)

        # Determine consensus
        min_agree = self.min_agreement
        atr = cur["atr"]
        close = cur["close"]
        sl_mult = float(self.param("atr_sl_mult"))
        tp_mult = float(self.param("atr_tp_mult"))

        if votes["BUY"] >= min_agree:
            sl = close - sl_mult * atr
            tp = close + tp_mult * atr
            confs = vote_confidences["BUY"]
            avg_conf = sum(confs) / len(confs) if confs else 0.5
            voters = [s.name for s in self.sub_strategies]
            self._log.info("ensemble_buy",
                           pair=pair, votes=votes, close=close)
            return Signal(
                direction=Direction.BUY,
                entry_price=close,
                stop_loss=round(sl, 5),
                take_profit=round(tp, 5),
                confidence=min(1.0, avg_conf),
                reason=(f"Ensemble BUY ({votes['BUY']}/{len(self.sub_strategies)}) "
                        f"from {voters}"),
            )

        if votes["SELL"] >= min_agree:
            sl = close + sl_mult * atr
            tp = close - tp_mult * atr
            confs = vote_confidences["SELL"]
            avg_conf = sum(confs) / len(confs) if confs else 0.5
            voters = [s.name for s in self.sub_strategies]
            self._log.info("ensemble_sell",
                           pair=pair, votes=votes, close=close)
            return Signal(
                direction=Direction.SELL,
                entry_price=close,
                stop_loss=round(sl, 5),
                take_profit=round(tp, 5),
                confidence=min(1.0, avg_conf),
                reason=(f"Ensemble SELL ({votes['SELL']}/{len(self.sub_strategies)}) "
                        f"from {voters}"),
            )

        return HOLD_SIGNAL
