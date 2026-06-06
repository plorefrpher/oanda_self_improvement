"""Analysis framework: backtesting, optimisation, regime detection, scoring."""
from analysis.backtester import Backtester, BacktestResult, SimulatedTrade
from analysis.walk_forward import WalkForwardOptimiser, WalkForwardResult
from analysis.regime_detector import RegimeDetector
from analysis.instrument_scorer import InstrumentScorer, PairScore
from analysis.cross_asset import CrossAssetFeatureEngine
from analysis.performance import (
    compute_metrics,
    compute_daily_metrics,
    compare_backtest_live,
    rolling_sharpe,
    rolling_profit_factor,
    equity_curve,
)

__all__ = [
    "Backtester",
    "BacktestResult",
    "SimulatedTrade",
    "WalkForwardOptimiser",
    "WalkForwardResult",
    "RegimeDetector",
    "InstrumentScorer",
    "PairScore",
    "CrossAssetFeatureEngine",
    "compute_metrics",
    "compute_daily_metrics",
    "compare_backtest_live",
    "rolling_sharpe",
    "rolling_profit_factor",
    "equity_curve",
]
