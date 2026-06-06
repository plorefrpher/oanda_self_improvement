"""Systematic parameter exploration for trading strategies.

Generates smart parameter variations using multiple sampling strategies
(random, Latin hypercube, perturbation, literature configs) and evaluates
them via backtesting to discover high-performing parameter sets.

Extended to support broad exploration across:
- Session windows (London, NY, Asian, overlap, full day)
- Pair groupings (single pairs, EUR group, JPY group, commodity, all majors)
- Indicator overlay flags (ADX filter, BB filter, trend filter)
- Timeframe proxies via different lookback periods
"""
from __future__ import annotations

import copy
import itertools
import os
import random
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Any

def _in_worker_process() -> bool:
    """Return True if we're already inside a research worker (no nested pools)."""
    return os.environ.get("_RESEARCH_WORKER") == "1"

import numpy as np
import pandas as pd
import structlog

# Global cap on worker processes — configurable via env, defaults to cpu_count - 2
MAX_WORKERS = int(os.environ.get("BACKTEST_MAX_WORKERS", max(1, os.cpu_count() - 2)))

from analysis.backtester import Backtester, BacktestResult
from strategies.registry import StrategyRegistry

log = structlog.get_logger(service="parameter_explorer")


# ---------------------------------------------------------------------------
# Module-level worker functions for parallel backtesting
# ---------------------------------------------------------------------------

def _backtest_worker(args):
    """Worker function for parallel backtesting. Runs in a separate process."""
    strategy_name, params, pairs_data_serialised, account_balance, risk_pct, max_open_trades, session_override, source, label = args
    from strategies.registry import StrategyRegistry as _SR
    from analysis.backtester import Backtester as _BT

    registry = _SR()
    core_params = {k: v for k, v in params.items() if not k.startswith("_")}
    strategy = registry.get_strategy(strategy_name, parameters=core_params)
    if not strategy:
        return None

    if session_override is not None:
        strategy.session_hours = session_override

    bt = _BT(account_balance=account_balance, risk_pct=risk_pct, max_open_trades=max_open_trades)
    try:
        result = bt.run(strategy, pairs_data_serialised)
    except Exception:
        return None

    return {
        "params": params,
        "source": source,
        "label": label,
        "trade_count": result.trade_count,
        "profit_factor": result.profit_factor,
        "sharpe_ratio": result.sharpe_ratio,
        "win_rate": result.win_rate,
        "max_drawdown": result.max_drawdown,
        "total_pnl": result.total_pnl,
        "expectancy": result.expectancy,
        "strategy": strategy_name,
    }


def _broad_backtest_worker(args):
    """Worker for broad_exploration phases. Runs in a separate process."""
    strategy_name, params, pairs_data, account_balance, risk_pct, max_open_trades, session_override, source, label = args
    from strategies.registry import StrategyRegistry as _SR
    from analysis.backtester import Backtester as _BT

    registry = _SR()
    strategy = registry.get_strategy(strategy_name, parameters=params)
    if not strategy:
        return None

    if session_override is not None:
        strategy.session_hours = session_override

    bt = _BT(account_balance=account_balance, risk_pct=risk_pct, max_open_trades=max_open_trades)
    try:
        bt_result = bt.run(strategy, pairs_data)
    except Exception:
        return None

    return {
        "strategy": strategy_name,
        "source": source,
        "label": label,
        "params": params,
        "trade_count": bt_result.trade_count,
        "profit_factor": bt_result.profit_factor,
        "sharpe_ratio": bt_result.sharpe_ratio,
        "win_rate": bt_result.win_rate,
        "max_drawdown": bt_result.max_drawdown,
        "total_pnl": bt_result.total_pnl,
        "expectancy": bt_result.expectancy,
    }

# ---------------------------------------------------------------------------
# Session window definitions (UTC hours)
# ---------------------------------------------------------------------------

SESSION_WINDOWS: dict[str, list[tuple[int, int]]] = {
    "london_only": [(7, 16)],
    "ny_only": [(12, 21)],
    "overlap_only": [(12, 16)],
    "asian_only": [(0, 9)],
    "full_day": [(0, 24)],
    "london_ny": [(7, 16), (12, 21)],  # default
}

# ---------------------------------------------------------------------------
# Pair group definitions
# ---------------------------------------------------------------------------

PAIR_GROUPS: dict[str, list[str]] = {
    "eur_usd": ["EUR_USD"],
    "gbp_usd": ["GBP_USD"],
    "usd_jpy": ["USD_JPY"],
    "aud_usd": ["AUD_USD"],
    "nzd_usd": ["NZD_USD"],
    "usd_cad": ["USD_CAD"],
    "gbp_jpy": ["GBP_JPY"],
    "eur_group": ["EUR_USD", "EUR_GBP"],
    "jpy_group": ["USD_JPY", "GBP_JPY"],
    "commodity": ["AUD_USD", "NZD_USD", "USD_CAD"],
    "all_majors": [
        "EUR_USD", "GBP_USD", "USD_JPY", "AUD_USD",
        "NZD_USD", "USD_CAD", "GBP_JPY", "EUR_GBP",
    ],
}

# ---------------------------------------------------------------------------
# Indicator overlay configs per strategy family
# ---------------------------------------------------------------------------

INDICATOR_OVERLAYS: dict[str, list[dict[str, Any]]] = {
    "trend_following": [
        # ADX filter -- only trade strong trends
        {"adx_filter_enabled": 1, "adx_threshold": 25,
         "bb_filter_enabled": 0, "trend_filter_enabled": 0,
         "label": "adx_25"},
        {"adx_filter_enabled": 1, "adx_threshold": 20,
         "bb_filter_enabled": 0, "trend_filter_enabled": 0,
         "label": "adx_20"},
        {"adx_filter_enabled": 1, "adx_threshold": 30,
         "bb_filter_enabled": 0, "trend_filter_enabled": 0,
         "label": "adx_30"},
        {"adx_filter_enabled": 1, "adx_threshold": 35,
         "bb_filter_enabled": 0, "trend_filter_enabled": 0,
         "label": "adx_35"},
        # BB filter -- only trade when price is outside bands
        {"adx_filter_enabled": 0, "adx_threshold": 25,
         "bb_filter_enabled": 1, "trend_filter_enabled": 0,
         "label": "bb_filter"},
        # ADX + BB combined
        {"adx_filter_enabled": 1, "adx_threshold": 25,
         "bb_filter_enabled": 1, "trend_filter_enabled": 0,
         "label": "adx25_bb"},
    ],
    "mean_reversion": [
        # EMA trend filter -- only revert in direction of trend
        {"adx_filter_enabled": 0, "adx_threshold": 25,
         "bb_filter_enabled": 0, "trend_filter_enabled": 1,
         "label": "trend_filter"},
        # ADX filter -- only mean-revert in low-ADX (ranging) conditions
        {"adx_filter_enabled": 1, "adx_threshold": 20,
         "bb_filter_enabled": 0, "trend_filter_enabled": 0,
         "label": "adx_below_20_range"},
        # Trend + ADX combined
        {"adx_filter_enabled": 1, "adx_threshold": 25,
         "bb_filter_enabled": 0, "trend_filter_enabled": 1,
         "label": "trend_adx25"},
    ],
    "breakout": [
        # ADX expansion filter -- only breakout when ADX rising
        {"adx_filter_enabled": 1, "adx_threshold": 20,
         "bb_filter_enabled": 0, "trend_filter_enabled": 0,
         "label": "adx_expansion_20"},
        {"adx_filter_enabled": 1, "adx_threshold": 25,
         "bb_filter_enabled": 0, "trend_filter_enabled": 0,
         "label": "adx_expansion_25"},
        # BB squeeze filter -- breakout when BBs are tight
        {"adx_filter_enabled": 0, "adx_threshold": 25,
         "bb_filter_enabled": 1, "trend_filter_enabled": 0,
         "label": "bb_squeeze"},
        # ADX + BB combined for confirmed breakouts
        {"adx_filter_enabled": 1, "adx_threshold": 25,
         "bb_filter_enabled": 1, "trend_filter_enabled": 0,
         "label": "adx25_bb_squeeze"},
    ],
}

# ---------------------------------------------------------------------------
# Timeframe proxy lookback configs
# ---------------------------------------------------------------------------

TIMEFRAME_PROXY_LOOKBACKS: list[dict[str, Any]] = [
    # H1 proxy: 4 M15 bars
    {"lookback_h1_bars": 4, "lookback_h4_bars": 16, "label": "tf_h1_h4_standard"},
    # Faster H1 proxy: 2 M15 bars
    {"lookback_h1_bars": 2, "lookback_h4_bars": 8, "label": "tf_h1_h4_fast"},
    # Slower H1 proxy: 8 M15 bars (2 hours)
    {"lookback_h1_bars": 8, "lookback_h4_bars": 32, "label": "tf_h1_h4_slow"},
    # Very slow: 12 M15 bars for H1, 48 for H4 (full day)
    {"lookback_h1_bars": 12, "lookback_h4_bars": 48, "label": "tf_h1_h4_day"},
    # Ultra-fast scalp proxy
    {"lookback_h1_bars": 2, "lookback_h4_bars": 4, "label": "tf_scalp"},
]

# ---------------------------------------------------------------------------
# Literature-backed M15 configurations for each strategy family
# ---------------------------------------------------------------------------

LITERATURE_CONFIGS: dict[str, list[dict[str, Any]]] = {
    "ema_crossover": [
        # Classic fast/slow EMA pairs adapted for M15
        {
            "fast_ema": 5, "mid_ema": 21, "slow_ema": 55,
            "rsi_period": 14, "atr_period": 14,
            "atr_sl_mult": 1.5, "atr_tp_mult": 2.5,
        },
        {
            "fast_ema": 8, "mid_ema": 21, "slow_ema": 50,
            "rsi_period": 14, "atr_period": 14,
            "atr_sl_mult": 1.0, "atr_tp_mult": 2.0,
        },
        {
            "fast_ema": 9, "mid_ema": 21, "slow_ema": 55,
            "rsi_period": 9, "atr_period": 14,
            "atr_sl_mult": 1.5, "atr_tp_mult": 3.0,
        },
        {
            "fast_ema": 12, "mid_ema": 26, "slow_ema": 50,
            "rsi_period": 14, "atr_period": 14,
            "atr_sl_mult": 1.0, "atr_tp_mult": 2.0,
        },
        # Aggressive short-term
        {
            "fast_ema": 5, "mid_ema": 15, "slow_ema": 30,
            "rsi_period": 7, "atr_period": 10,
            "atr_sl_mult": 0.8, "atr_tp_mult": 1.6,
        },
        # Conservative longer-term
        {
            "fast_ema": 10, "mid_ema": 30, "slow_ema": 60,
            "rsi_period": 21, "atr_period": 14,
            "atr_sl_mult": 1.5, "atr_tp_mult": 3.0,
        },
        # Fibonacci-inspired EMAs
        {
            "fast_ema": 8, "mid_ema": 21, "slow_ema": 55,
            "rsi_period": 14, "atr_period": 14,
            "atr_sl_mult": 1.2, "atr_tp_mult": 2.4,
        },
    ],
    "london_breakout": [
        # Standard London breakout config
        {
            "atr_period": 14, "atr_sl_mult": 1.5, "atr_tp_mult": 2.5,
            "rsi_period": 14, "rsi_threshold": 50, "range_buffer_pips": 3.0,
        },
        # Tight stops, wide targets
        {
            "atr_period": 14, "atr_sl_mult": 0.8, "atr_tp_mult": 3.0,
            "rsi_period": 14, "rsi_threshold": 50, "range_buffer_pips": 5.0,
        },
        # Conservative with large buffer
        {
            "atr_period": 14, "atr_sl_mult": 1.5, "atr_tp_mult": 2.0,
            "rsi_period": 14, "rsi_threshold": 55, "range_buffer_pips": 5.0,
        },
        # Aggressive, minimal buffer
        {
            "atr_period": 10, "atr_sl_mult": 1.0, "atr_tp_mult": 2.0,
            "rsi_period": 9, "rsi_threshold": 45, "range_buffer_pips": 1.0,
        },
        # Wider ATR with momentum filter
        {
            "atr_period": 21, "atr_sl_mult": 1.2, "atr_tp_mult": 2.5,
            "rsi_period": 7, "rsi_threshold": 50, "range_buffer_pips": 3.0,
        },
    ],
    "mean_reversion": [
        # Classic BB mean reversion
        {
            "rsi_period": 14, "rsi_oversold": 30, "rsi_overbought": 70,
            "bb_period": 20, "bb_std": 2.0,
            "atr_period": 14, "atr_sl_mult": 1.5, "atr_tp_mult": 2.0,
        },
        # Tighter RSI bands for more signals
        {
            "rsi_period": 14, "rsi_oversold": 35, "rsi_overbought": 65,
            "bb_period": 20, "bb_std": 2.0,
            "atr_period": 14, "atr_sl_mult": 1.0, "atr_tp_mult": 1.5,
        },
        # Wider BB with extreme RSI
        {
            "rsi_period": 14, "rsi_oversold": 25, "rsi_overbought": 75,
            "bb_period": 20, "bb_std": 2.5,
            "atr_period": 14, "atr_sl_mult": 1.5, "atr_tp_mult": 2.5,
        },
        # Short-period RSI for faster signals
        {
            "rsi_period": 7, "rsi_oversold": 25, "rsi_overbought": 75,
            "bb_period": 20, "bb_std": 2.0,
            "atr_period": 14, "atr_sl_mult": 1.0, "atr_tp_mult": 2.0,
        },
        # Long BB period for smoother bands
        {
            "rsi_period": 14, "rsi_oversold": 30, "rsi_overbought": 70,
            "bb_period": 30, "bb_std": 2.0,
            "atr_period": 21, "atr_sl_mult": 1.5, "atr_tp_mult": 2.5,
        },
        # Connors RSI-style tight threshold
        {
            "rsi_period": 9, "rsi_oversold": 20, "rsi_overbought": 80,
            "bb_period": 20, "bb_std": 2.5,
            "atr_period": 14, "atr_sl_mult": 1.0, "atr_tp_mult": 2.0,
        },
    ],
}

# ---------------------------------------------------------------------------
# Composite variation templates -- mix elements across strategy families
# ---------------------------------------------------------------------------

COMPOSITE_TEMPLATES: list[dict[str, Any]] = [
    # EMA crossover with BB-inspired stops (wider std => wider SL)
    {
        "base_strategy": "ema_crossover",
        "label": "ema_wide_stops",
        "params": {
            "fast_ema": 8, "mid_ema": 21, "slow_ema": 55,
            "rsi_period": 14, "atr_period": 14,
            "atr_sl_mult": 2.0, "atr_tp_mult": 3.0,
        },
    },
    # EMA crossover with tight scalp-style R:R from breakout family
    {
        "base_strategy": "ema_crossover",
        "label": "ema_scalp_rr",
        "params": {
            "fast_ema": 5, "mid_ema": 15, "slow_ema": 30,
            "rsi_period": 7, "atr_period": 10,
            "atr_sl_mult": 0.5, "atr_tp_mult": 1.0,
        },
    },
    # Mean reversion with tighter BB from aggressive breakout risk params
    {
        "base_strategy": "mean_reversion",
        "label": "mr_tight_bb_aggressive",
        "params": {
            "rsi_period": 7, "rsi_oversold": 25, "rsi_overbought": 75,
            "bb_period": 14, "bb_std": 1.5,
            "atr_period": 10, "atr_sl_mult": 0.8, "atr_tp_mult": 1.6,
        },
    },
    # Mean reversion with conservative EMA-style risk management
    {
        "base_strategy": "mean_reversion",
        "label": "mr_conservative_risk",
        "params": {
            "rsi_period": 21, "rsi_oversold": 30, "rsi_overbought": 70,
            "bb_period": 30, "bb_std": 2.5,
            "atr_period": 21, "atr_sl_mult": 2.0, "atr_tp_mult": 3.5,
        },
    },
    # London breakout with momentum-style RSI from EMA family
    {
        "base_strategy": "london_breakout",
        "label": "london_momentum_filter",
        "params": {
            "atr_period": 14, "atr_sl_mult": 1.5, "atr_tp_mult": 3.0,
            "rsi_period": 9, "rsi_threshold": 55, "range_buffer_pips": 2.0,
        },
    },
    # London breakout with wide stops from mean reversion risk profile
    {
        "base_strategy": "london_breakout",
        "label": "london_wide_risk",
        "params": {
            "atr_period": 21, "atr_sl_mult": 2.0, "atr_tp_mult": 4.0,
            "rsi_period": 14, "rsi_threshold": 50, "range_buffer_pips": 5.0,
        },
    },
]


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class ExplorationResult:
    """Single parameter variation result with its backtest metrics."""

    strategy_name: str
    params: dict[str, Any]
    source: str  # "random" | "lhs" | "perturbation" | "literature" | "composite"
    label: str = ""
    backtest_result: BacktestResult | None = None

    # Convenience accessors for sorting
    @property
    def sharpe(self) -> float:
        return self.backtest_result.sharpe_ratio if self.backtest_result else 0.0

    @property
    def profit_factor(self) -> float:
        return self.backtest_result.profit_factor if self.backtest_result else 0.0

    @property
    def total_pnl(self) -> float:
        return self.backtest_result.total_pnl if self.backtest_result else 0.0

    def summary(self) -> dict[str, Any]:
        metrics = self.backtest_result.summary() if self.backtest_result else {}
        return {
            "strategy": self.strategy_name,
            "source": self.source,
            "label": self.label,
            "params": self.params,
            **metrics,
        }


# ---------------------------------------------------------------------------
# Sampling helpers
# ---------------------------------------------------------------------------

def _latin_hypercube_sample(
    bounds: dict[str, tuple[float, float]],
    n_samples: int,
    integer_params: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Generate parameter sets via Latin Hypercube Sampling for better
    coverage of the parameter space than pure random sampling.

    Each dimension is divided into *n_samples* equal strata, and exactly
    one sample is drawn from each stratum per dimension.
    """
    integer_params = integer_params or set()
    param_names = sorted(bounds.keys())
    n_dims = len(param_names)

    if n_samples < 1 or n_dims == 0:
        return []

    # Build the LHS grid: for each dimension, create n_samples strata
    # and randomly permute which stratum is used for each sample.
    rng = np.random.default_rng()
    samples: list[dict[str, Any]] = []

    # Matrix of shape (n_dims, n_samples) -- each row is a permutation
    perms = np.zeros((n_dims, n_samples), dtype=float)
    for d in range(n_dims):
        perm = rng.permutation(n_samples)
        # Uniform random within each stratum
        perms[d] = (perm + rng.uniform(size=n_samples)) / n_samples

    for i in range(n_samples):
        param_set: dict[str, Any] = {}
        for d, name in enumerate(param_names):
            lo, hi = bounds[name]
            val = lo + perms[d, i] * (hi - lo)
            if name in integer_params:
                val = int(round(val))
            else:
                val = round(val, 4)
            param_set[name] = val
        samples.append(param_set)

    return samples


def _random_sample(
    bounds: dict[str, tuple[float, float]],
    n_samples: int,
    integer_params: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Generate purely random parameter sets within bounds."""
    integer_params = integer_params or set()
    rng = np.random.default_rng()
    samples: list[dict[str, Any]] = []

    for _ in range(n_samples):
        param_set: dict[str, Any] = {}
        for name, (lo, hi) in bounds.items():
            val = rng.uniform(lo, hi)
            if name in integer_params:
                val = int(round(val))
            else:
                val = round(val, 4)
            param_set[name] = val
        samples.append(param_set)

    return samples


def _perturb_params(
    base_params: dict[str, Any],
    bounds: dict[str, tuple[float, float]],
    n_samples: int,
    pct_range: tuple[float, float] = (0.10, 0.20),
    integer_params: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Generate parameter sets by perturbing a base config by +/- 10-20%.

    Values are clamped to their defined bounds.
    """
    integer_params = integer_params or set()
    rng = np.random.default_rng()
    samples: list[dict[str, Any]] = []

    for _ in range(n_samples):
        param_set: dict[str, Any] = {}
        for name, value in base_params.items():
            if name not in bounds:
                param_set[name] = value
                continue
            lo, hi = bounds[name]
            # Choose a perturbation magnitude between pct_range[0] and [1]
            magnitude = rng.uniform(pct_range[0], pct_range[1])
            direction = rng.choice([-1, 1])
            perturbed = value * (1.0 + direction * magnitude)
            perturbed = max(lo, min(hi, perturbed))
            if name in integer_params:
                perturbed = int(round(perturbed))
            else:
                perturbed = round(perturbed, 4)
            param_set[name] = perturbed
        samples.append(param_set)

    return samples


def _infer_integer_params(
    parameters: dict[str, Any],
    bounds: dict[str, tuple[float, float]],
) -> set[str]:
    """Infer which parameters should be integers based on their default
    values and bound definitions."""
    int_params: set[str] = set()
    for name in bounds:
        default_val = parameters.get(name)
        lo, hi = bounds[name]
        # Only treat as integer if the default value is actually an int
        if isinstance(default_val, int):
            int_params.add(name)
    return int_params


# ---------------------------------------------------------------------------
# Main explorer class
# ---------------------------------------------------------------------------

class ParameterExplorer:
    """Systematically explores parameter variations for registered strategies.

    Combines multiple sampling strategies to cover the parameter space
    efficiently:
    - Latin Hypercube Sampling for uniform coverage
    - Random sampling for diversity
    - Perturbation of best-known params for local refinement
    - Literature-backed configurations from forex trading research

    Usage::

        explorer = ParameterExplorer(account_balance=10_000, risk_pct=2.0)
        results = explorer.explore("ema_crossover", pairs_data, n_variations=20)
        best = explorer.find_best_variant("ema_crossover", pairs_data)
    """

    def __init__(
        self,
        account_balance: float = 10_000.0,
        risk_pct: float = 2.0,
        max_open_trades: int = 3,
    ) -> None:
        self.account_balance = account_balance
        self.risk_pct = risk_pct
        self.max_open_trades = max_open_trades
        self._registry = StrategyRegistry()
        self._log = log.bind(component="parameter_explorer")

    # ------------------------------------------------------------------
    # Core: generate parameter variations
    # ------------------------------------------------------------------

    def generate_variations(
        self,
        strategy_name: str,
        n_variations: int = 10,
        best_params: dict[str, Any] | None = None,
    ) -> list[ExplorationResult]:
        """Generate smart parameter variations for a strategy.

        The budget *n_variations* is split across sampling methods:
        - ~30% Latin Hypercube Sampling
        - ~20% random sampling
        - ~25% perturbation of best/default params
        - ~25% literature configs (if available, otherwise more LHS)

        Parameters
        ----------
        strategy_name : str
            Registered strategy name (e.g. ``"ema_crossover"``).
        n_variations : int
            Total number of variations to generate.
        best_params : dict, optional
            Current best parameters to perturb around. Falls back to
            strategy defaults if not provided.

        Returns
        -------
        list[ExplorationResult]
            Unsorted list of parameter variations (without backtest results).
        """
        strategy = self._registry.get_strategy(strategy_name)
        bounds = strategy.parameter_bounds
        defaults = strategy.parameters
        integer_params = _infer_integer_params(defaults, bounds)

        base_params = best_params if best_params else defaults
        variations: list[ExplorationResult] = []

        # Determine allocation per method
        lit_configs = LITERATURE_CONFIGS.get(strategy_name, [])
        n_literature = min(len(lit_configs), max(1, int(n_variations * 0.25)))
        n_perturb = max(1, int(n_variations * 0.25))
        n_lhs = max(1, int(n_variations * 0.30))
        n_random = max(1, n_variations - n_literature - n_perturb - n_lhs)

        self._log.info(
            "generating_variations",
            strategy=strategy_name,
            total=n_variations,
            n_lhs=n_lhs,
            n_random=n_random,
            n_perturb=n_perturb,
            n_literature=n_literature,
        )

        # 1) Literature configs
        for cfg in lit_configs[:n_literature]:
            variations.append(ExplorationResult(
                strategy_name=strategy_name,
                params=dict(cfg),
                source="literature",
                label=f"lit_{len(variations)}",
            ))

        # 2) Latin Hypercube Sampling
        lhs_samples = _latin_hypercube_sample(bounds, n_lhs, integer_params)
        for i, params in enumerate(lhs_samples):
            # Enforce ordering constraints (e.g., fast_ema < mid_ema < slow_ema)
            params = self._enforce_constraints(strategy_name, params)
            variations.append(ExplorationResult(
                strategy_name=strategy_name,
                params=params,
                source="lhs",
                label=f"lhs_{i}",
            ))

        # 3) Random sampling
        rand_samples = _random_sample(bounds, n_random, integer_params)
        for i, params in enumerate(rand_samples):
            params = self._enforce_constraints(strategy_name, params)
            variations.append(ExplorationResult(
                strategy_name=strategy_name,
                params=params,
                source="random",
                label=f"rand_{i}",
            ))

        # 4) Perturbation of best/default params
        perturb_samples = _perturb_params(
            base_params, bounds, n_perturb, integer_params=integer_params,
        )
        for i, params in enumerate(perturb_samples):
            params = self._enforce_constraints(strategy_name, params)
            variations.append(ExplorationResult(
                strategy_name=strategy_name,
                params=params,
                source="perturbation",
                label=f"perturb_{i}",
            ))

        self._log.info(
            "variations_generated",
            strategy=strategy_name,
            total=len(variations),
        )
        return variations

    # ------------------------------------------------------------------
    # Convenience: find best variant
    # ------------------------------------------------------------------

    def find_best_variant(
        self,
        strategy_name: str,
        pairs_data: dict[str, pd.DataFrame],
        n_variations: int = 20,
        best_params: dict[str, Any] | None = None,
        min_trades: int = 5,
    ) -> dict[str, Any]:
        """Find the best parameter set for a strategy.

        Runs a full exploration and returns the top result.

        Parameters
        ----------
        strategy_name : str
            Registered strategy name.
        pairs_data : dict[str, DataFrame]
            Historical candle data per pair.
        n_variations : int
            Number of variations to test.
        best_params : dict, optional
            Current best params as perturbation base.
        min_trades : int
            Minimum trades for validity.

        Returns
        -------
        dict
            ``{"params": {...}, "backtest_result": BacktestResult, ...}``
            or empty dict if no valid results found.
        """
        results = self.explore(
            strategy_name, pairs_data, n_variations, best_params, min_trades,
        )

        if not results:
            self._log.warning(
                "no_valid_results",
                strategy=strategy_name,
                n_variations=n_variations,
            )
            return {}

        best = results[0]
        self._log.info(
            "best_variant_found",
            strategy=strategy_name,
            source=best["source"],
            label=best["label"],
            sharpe=best.get("sharpe_ratio", 0),
            profit_factor=best.get("profit_factor", 0),
            total_pnl=best.get("total_pnl", 0),
            trade_count=best.get("trade_count", 0),
            params=best["params"],
        )

        return best

    # ------------------------------------------------------------------
    # Composite variations: cross-family parameter mixing
    # ------------------------------------------------------------------

    def generate_composite_variations(self) -> list[dict[str, Any]]:
        """Create parameter combos by mixing elements across strategy families.

        Draws from predefined composite templates that combine risk
        management approaches and indicator settings from different
        strategy families (e.g., EMA trend params with breakout-style
        risk/reward, mean reversion with EMA-inspired stop widths).

        Returns
        -------
        list[dict]
            Each dict has ``base_strategy``, ``label``, ``params``, and
            ``source`` keys. These can be backtested by passing ``params``
            to the corresponding ``base_strategy``.
        """
        composites: list[dict[str, Any]] = []

        for template in COMPOSITE_TEMPLATES:
            strategy_name = template["base_strategy"]
            try:
                strategy = self._registry.get_strategy(strategy_name)
            except KeyError:
                self._log.warning(
                    "composite_strategy_not_found",
                    strategy=strategy_name,
                )
                continue

            # Validate params against bounds
            bounds = strategy.parameter_bounds
            validated_params: dict[str, Any] = {}
            integer_params = _infer_integer_params(strategy.parameters, bounds)

            for name, value in template["params"].items():
                if name in bounds:
                    lo, hi = bounds[name]
                    clamped = max(lo, min(hi, value))
                    if name in integer_params:
                        clamped = int(round(clamped))
                    validated_params[name] = clamped
                else:
                    validated_params[name] = value

            # Enforce ordering constraints
            validated_params = self._enforce_constraints(
                strategy_name, validated_params,
            )

            composites.append({
                "base_strategy": strategy_name,
                "label": template["label"],
                "params": validated_params,
                "source": "composite",
            })

        self._log.info(
            "composite_variations_generated",
            count=len(composites),
        )
        return composites

    def explore_composites(
        self,
        pairs_data: dict[str, pd.DataFrame],
        min_trades: int = 5,
    ) -> list[dict[str, Any]]:
        """Backtest all composite variations and return sorted results.

        Parameters
        ----------
        pairs_data : dict[str, DataFrame]
            Historical candle data per pair.
        min_trades : int
            Minimum trades for validity.

        Returns
        -------
        list[dict]
            Results sorted by Sharpe ratio descending.
        """
        composites = self.generate_composite_variations()
        results: list[ExplorationResult] = []

        for comp in composites:
            strategy_name = comp["base_strategy"]
            label = comp["label"]
            params = comp["params"]

            self._log.info(
                "backtesting_composite",
                strategy=strategy_name,
                label=label,
            )

            try:
                bt = Backtester(
                    account_balance=self.account_balance,
                    risk_pct=self.risk_pct,
                    max_open_trades=self.max_open_trades,
                )
                strategy = self._registry.get_strategy(
                    strategy_name, parameters=params,
                )
                bt_result = bt.run(strategy, pairs_data)

                result = ExplorationResult(
                    strategy_name=strategy_name,
                    params=params,
                    source="composite",
                    label=label,
                    backtest_result=bt_result,
                )

                self._log.info(
                    "composite_result",
                    label=label,
                    trades=bt_result.trade_count,
                    sharpe=round(bt_result.sharpe_ratio, 4),
                    pf=round(bt_result.profit_factor, 4),
                    pnl=round(bt_result.total_pnl, 2),
                )
                results.append(result)

            except Exception:
                self._log.exception(
                    "composite_backtest_failed",
                    label=label,
                    params=params,
                )

        valid = [
            r for r in results
            if r.backtest_result and r.backtest_result.trade_count >= min_trades
        ]
        valid.sort(key=lambda r: (r.sharpe, r.profit_factor), reverse=True)

        return [r.summary() for r in valid]

    # ------------------------------------------------------------------
    # Constraint enforcement
    # ------------------------------------------------------------------

    @staticmethod
    def _enforce_constraints(
        strategy_name: str,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        """Enforce logical ordering and relationship constraints on params.

        For example, EMA crossover requires fast_ema < mid_ema < slow_ema,
        and mean reversion needs rsi_oversold < rsi_overbought.
        """
        p = dict(params)

        if strategy_name == "ema_crossover":
            # Ensure fast < mid < slow with minimum gaps
            if "fast_ema" in p and "mid_ema" in p and "slow_ema" in p:
                fast = int(p["fast_ema"])
                mid = int(p["mid_ema"])
                slow = int(p["slow_ema"])
                # Sort and enforce minimum separation of 3 periods
                vals = sorted([fast, mid, slow])
                vals[1] = max(vals[1], vals[0] + 3)
                vals[2] = max(vals[2], vals[1] + 5)
                p["fast_ema"] = vals[0]
                p["mid_ema"] = vals[1]
                p["slow_ema"] = vals[2]

        elif strategy_name == "mean_reversion":
            # Ensure oversold < overbought with minimum gap of 20
            if "rsi_oversold" in p and "rsi_overbought" in p:
                oversold = p["rsi_oversold"]
                overbought = p["rsi_overbought"]
                if overbought - oversold < 20:
                    midpoint = (oversold + overbought) / 2
                    p["rsi_oversold"] = round(midpoint - 10, 4)
                    p["rsi_overbought"] = round(midpoint + 10, 4)

        # Universal: ensure TP multiplier > SL multiplier (positive expectancy)
        if "atr_sl_mult" in p and "atr_tp_mult" in p:
            if p["atr_tp_mult"] <= p["atr_sl_mult"]:
                p["atr_tp_mult"] = round(p["atr_sl_mult"] * 1.5, 4)

        return p

    # ------------------------------------------------------------------
    # Session window variations
    # ------------------------------------------------------------------

    def generate_session_variations(
        self,
        strategy_name: str,
    ) -> list[dict[str, Any]]:
        """Generate parameter override dicts for each session window.

        Since ``session_hours`` is a class attribute on the strategy rather
        than a tuneable parameter, we return dicts with a special
        ``_session_override`` key that ``explore()`` applies directly to
        the strategy instance before backtesting.

        Parameters
        ----------
        strategy_name : str
            Registered strategy name.

        Returns
        -------
        list[dict]
            Each dict has ``_session_override`` (the window list) and
            ``label`` (human-readable session name).
        """
        variations: list[dict[str, Any]] = []
        for label, hours in SESSION_WINDOWS.items():
            variations.append({
                "_session_override": hours,
                "label": f"session_{label}",
            })
        self._log.info(
            "session_variations_generated",
            strategy=strategy_name,
            count=len(variations),
        )
        return variations

    # ------------------------------------------------------------------
    # Indicator overlay variations
    # ------------------------------------------------------------------

    def generate_indicator_overlay_variations(
        self,
        strategy_name: str,
    ) -> list[dict[str, Any]]:
        """Generate parameter dicts that add indicator overlay flags.

        Overlay flags are wrapper parameters that strategies can check
        to apply additional filtering logic on top of their core signals:

        - ``adx_filter_enabled`` / ``adx_threshold``: ADX trend strength
        - ``bb_filter_enabled``: Bollinger Band position filter
        - ``trend_filter_enabled``: EMA trend direction filter

        The overlays are selected based on the strategy's ``family``
        attribute (trend_following, mean_reversion, breakout).

        Parameters
        ----------
        strategy_name : str
            Registered strategy name.

        Returns
        -------
        list[dict]
            Parameter dicts with overlay flags merged in.  Each dict
            also has a ``label`` key.
        """
        try:
            strategy = self._registry.get_strategy(strategy_name)
        except KeyError:
            self._log.warning(
                "overlay_strategy_not_found",
                strategy=strategy_name,
            )
            return []

        family = getattr(strategy, "family", "undefined")
        overlays = INDICATOR_OVERLAYS.get(family, [])

        # Also include a "no overlay" baseline for comparison
        variations: list[dict[str, Any]] = [
            {
                "adx_filter_enabled": 0,
                "adx_threshold": 25,
                "bb_filter_enabled": 0,
                "trend_filter_enabled": 0,
                "label": "no_overlay",
            },
        ]

        for overlay in overlays:
            variations.append(dict(overlay))

        self._log.info(
            "indicator_overlay_variations_generated",
            strategy=strategy_name,
            family=family,
            count=len(variations),
        )
        return variations

    # ------------------------------------------------------------------
    # Pair group tests
    # ------------------------------------------------------------------

    def generate_pair_group_tests(
        self,
        strategy_name: str,
    ) -> list[dict[str, Any]]:
        """Generate test configurations for different pair groupings.

        Returns configs that specify which subset of pairs to test a
        strategy against.  The ``_pair_group`` key holds the pair list,
        and ``label`` identifies the group.

        Parameters
        ----------
        strategy_name : str
            Registered strategy name (for logging).

        Returns
        -------
        list[dict]
            Each dict has ``_pair_group`` (list of pair names) and
            ``label``.
        """
        variations: list[dict[str, Any]] = []
        for label, pairs in PAIR_GROUPS.items():
            variations.append({
                "_pair_group": pairs,
                "label": f"pairs_{label}",
            })
        self._log.info(
            "pair_group_tests_generated",
            strategy=strategy_name,
            count=len(variations),
        )
        return variations

    # ------------------------------------------------------------------
    # Timeframe proxy variations
    # ------------------------------------------------------------------

    def generate_timeframe_proxy_variations(
        self,
        strategy_name: str,
    ) -> list[dict[str, Any]]:
        """Generate parameter dicts that vary lookback periods as H1/H4
        timeframe proxies.

        Since we trade on M15, different lookback windows simulate
        different higher-timeframe perspectives without needing actual
        H1/H4 candle data.

        Parameters
        ----------
        strategy_name : str
            Registered strategy name (for logging).

        Returns
        -------
        list[dict]
            Parameter dicts with ``lookback_h1_bars``,
            ``lookback_h4_bars``, and ``label``.
        """
        variations = [dict(cfg) for cfg in TIMEFRAME_PROXY_LOOKBACKS]
        self._log.info(
            "timeframe_proxy_variations_generated",
            strategy=strategy_name,
            count=len(variations),
        )
        return variations

    # ------------------------------------------------------------------
    # Extended explore() -- session & pair override support
    # ------------------------------------------------------------------

    def explore(
        self,
        strategy_name: str,
        pairs_data: dict[str, pd.DataFrame],
        n_variations: int = 10,
        best_params: dict[str, Any] | None = None,
        min_trades: int = 5,
        session_override: list[tuple[int, int]] | None = None,
        pair_group: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Generate parameter variations, backtest them, and return sorted results.

        Parameters
        ----------
        strategy_name : str
            Registered strategy name.
        pairs_data : dict[str, DataFrame]
            Historical candle data per pair.
        n_variations : int
            Number of parameter sets to test.
        best_params : dict, optional
            Current best params to perturb around.
        min_trades : int
            Minimum trade count to consider a result valid.
        session_override : list[tuple[int, int]], optional
            If provided, overrides the strategy's ``session_hours``
            attribute before each backtest run.
        pair_group : list[str], optional
            If provided, filters ``pairs_data`` to only include these
            pairs for backtesting.

        Returns
        -------
        list[dict]
            Results sorted by Sharpe ratio (descending), each dict contains
            ``params``, ``source``, ``label``, and all backtest metrics.
        """
        variations = self.generate_variations(
            strategy_name, n_variations, best_params,
        )

        # Filter pairs_data if a pair group is specified
        effective_pairs_data = pairs_data
        if pair_group:
            effective_pairs_data = {
                p: df for p, df in pairs_data.items() if p in pair_group
            }
            if not effective_pairs_data:
                self._log.warning(
                    "pair_group_no_data",
                    strategy=strategy_name,
                    requested=pair_group,
                    available=list(pairs_data.keys()),
                )
                return []

        results: list[dict[str, Any]] = []
        if not variations:
            return []

        max_workers = min(len(variations), MAX_WORKERS)

        self._log.info(
            "parallel_backtesting_start",
            strategy=strategy_name,
            total_variations=len(variations),
            max_workers=max_workers,
        )

        # Build worker args for each variation
        worker_args = [
            (
                strategy_name,
                v.params,
                effective_pairs_data,
                self.account_balance,
                self.risk_pct,
                self.max_open_trades,
                session_override,
                v.source,
                v.label,
            )
            for v in variations
        ]

        if _in_worker_process():
            # Already inside a research worker — run sequentially to avoid nested pools
            for args in worker_args:
                try:
                    result = _backtest_worker(args)
                    if result:
                        self._log.info(
                            "variation_result",
                            label=result["label"],
                            source=result["source"],
                            trades=result["trade_count"],
                            sharpe=round(result["sharpe_ratio"], 4),
                            pf=round(result["profit_factor"], 4),
                            pnl=round(result["total_pnl"], 2),
                        )
                        if result["trade_count"] >= min_trades:
                            results.append(result)
                except Exception:
                    self._log.exception("variation_backtest_failed")
        else:
            with ProcessPoolExecutor(max_workers=max_workers) as executor:
                futures = {
                    executor.submit(_backtest_worker, args): args
                    for args in worker_args
                }
                for future in as_completed(futures):
                    try:
                        result = future.result()
                        if result:
                            self._log.info(
                                "variation_result",
                                label=result["label"],
                                source=result["source"],
                                trades=result["trade_count"],
                                sharpe=round(result["sharpe_ratio"], 4),
                                pf=round(result["profit_factor"], 4),
                                pnl=round(result["total_pnl"], 2),
                            )
                            if result["trade_count"] >= min_trades:
                                results.append(result)
                    except Exception:
                        self._log.exception("variation_backtest_failed")

        # Sort by Sharpe ratio descending (primary), profit factor (secondary)
        results.sort(
            key=lambda r: (r.get("sharpe_ratio", 0), r.get("profit_factor", 0)),
            reverse=True,
        )

        self._log.info(
            "exploration_complete",
            strategy=strategy_name,
            total_tested=len(variations),
            valid_results=len(results),
            best_sharpe=results[0].get("sharpe_ratio", 0) if results else 0.0,
        )

        return results

    # ------------------------------------------------------------------
    # Broad exploration: all variation types combined
    # ------------------------------------------------------------------

    def broad_exploration(
        self,
        strategy_name: str,
        pairs_data: dict[str, pd.DataFrame],
        n_param_variations: int = 10,
        best_params: dict[str, Any] | None = None,
        min_trades: int = 5,
    ) -> list[dict[str, Any]]:
        """Run a comprehensive exploration across ALL variation dimensions.

        Combines:
        1. **Parameter variations** -- existing numeric parameter sampling
        2. **Session window variations** -- test each session window with
           default parameters
        3. **Pair group tests** -- test subsets of pairs
        4. **Indicator overlay variations** -- test overlay filter flags
        5. **Timeframe proxy variations** -- test different lookback periods

        All results are collected, tagged with their variation source,
        and returned sorted by Sharpe ratio.

        Parameters
        ----------
        strategy_name : str
            Registered strategy name.
        pairs_data : dict[str, DataFrame]
            Historical candle data per pair (full set).
        n_param_variations : int
            Number of numeric parameter variations to generate.
        best_params : dict, optional
            Current best params for perturbation-based sampling.
        min_trades : int
            Minimum trade count for a result to be considered valid.

        Returns
        -------
        list[dict]
            All valid results sorted by Sharpe ratio descending.
            Each dict includes ``params``, ``source``, ``label``,
            and all backtest metrics.
        """
        all_results: list[dict[str, Any]] = []

        # ---- 1. Standard parameter exploration (default session + all pairs) ----
        self._log.info(
            "broad_exploration_phase",
            strategy=strategy_name,
            phase="parameter_variations",
        )
        param_results = self.explore(
            strategy_name, pairs_data,
            n_variations=n_param_variations,
            best_params=best_params,
            min_trades=min_trades,
        )
        for r in param_results:
            r["exploration_type"] = "parameter_variation"
        all_results.extend(param_results)

        # ---- Phases 2-8: Collect all jobs then run in parallel ----
        broad_jobs: list[tuple] = []  # (strategy_name, params, data, balance, risk, max_trades, session, source, label)

        # ---- 2. Session window variations (default params, all pairs) ----
        self._log.info(
            "broad_exploration_phase",
            strategy=strategy_name,
            phase="session_variations",
        )
        session_variations = self.generate_session_variations(strategy_name)
        for sv in session_variations:
            session_hours = sv["_session_override"]
            session_label = sv["label"]
            sv_params = best_params or None
            broad_jobs.append((
                strategy_name, sv_params, pairs_data,
                self.account_balance, self.risk_pct, self.max_open_trades,
                session_hours, "session_variation", session_label,
            ))

        # ---- 3. Pair group tests (default params, default session) ----
        self._log.info(
            "broad_exploration_phase",
            strategy=strategy_name,
            phase="pair_group_tests",
        )
        pair_group_tests = self.generate_pair_group_tests(strategy_name)
        for pg in pair_group_tests:
            pair_group = pg["_pair_group"]
            pair_label = pg["label"]
            filtered_data = {
                p: df for p, df in pairs_data.items() if p in pair_group
            }
            if not filtered_data:
                self._log.debug(
                    "pair_group_no_data_skipped",
                    label=pair_label,
                    requested=pair_group,
                )
                continue
            broad_jobs.append((
                strategy_name, best_params or None, filtered_data,
                self.account_balance, self.risk_pct, self.max_open_trades,
                None, "pair_group", pair_label,
            ))

        # ---- 4. Indicator overlay variations (default params, all pairs) ----
        self._log.info(
            "broad_exploration_phase",
            strategy=strategy_name,
            phase="indicator_overlays",
        )
        overlay_variations = self.generate_indicator_overlay_variations(
            strategy_name,
        )
        for ov in overlay_variations:
            overlay_label = ov.pop("label", "overlay")
            overlay_params = {
                **(best_params or {}),
                **ov,
            }
            broad_jobs.append((
                strategy_name, overlay_params, pairs_data,
                self.account_balance, self.risk_pct, self.max_open_trades,
                None, "indicator_overlay", f"overlay_{overlay_label}",
            ))

        # ---- 5. Timeframe proxy variations (default params, all pairs) ----
        self._log.info(
            "broad_exploration_phase",
            strategy=strategy_name,
            phase="timeframe_proxies",
        )
        tf_variations = self.generate_timeframe_proxy_variations(strategy_name)
        for tv in tf_variations:
            tf_label = tv.pop("label", "tf_proxy")
            tf_params = {
                **(best_params or {}),
                **tv,
            }
            broad_jobs.append((
                strategy_name, tf_params, pairs_data,
                self.account_balance, self.risk_pct, self.max_open_trades,
                None, "timeframe_proxy", tf_label,
            ))

        # ---- 6. Exit / SL-TP variations (default params, all pairs) ----
        self._log.info(
            "broad_exploration_phase",
            strategy=strategy_name,
            phase="exit_variations",
        )
        exit_variations = self.generate_exit_variations(strategy_name)
        for ev in exit_variations:
            exit_label = ev.pop("label", "exit")
            exit_params = {
                **(best_params or {}),
                "atr_sl_mult": ev["atr_sl_mult"],
                "atr_tp_mult": ev["atr_tp_mult"],
            }
            broad_jobs.append((
                strategy_name, exit_params, pairs_data,
                self.account_balance, self.risk_pct, self.max_open_trades,
                None, "exit_variation", exit_label,
            ))

        # ---- 7. Day-of-week filter variations (default params, all pairs) ----
        self._log.info(
            "broad_exploration_phase",
            strategy=strategy_name,
            phase="day_of_week_filters",
        )
        day_variations = self.generate_day_of_week_filters(strategy_name)
        for dv in day_variations:
            day_label = dv["label"]
            day_filter = dv["_day_filter"]
            day_params = {
                **(best_params or {}),
                "_day_filter": day_filter,
            }
            broad_jobs.append((
                strategy_name, day_params, pairs_data,
                self.account_balance, self.risk_pct, self.max_open_trades,
                None, "day_of_week_filter", day_label,
            ))

        # ---- 8. Risk-reward matrix (default params, all pairs) ----
        self._log.info(
            "broad_exploration_phase",
            strategy=strategy_name,
            phase="risk_reward_matrix",
        )
        rr_variations = self.generate_risk_reward_matrix(strategy_name)
        for rv in rr_variations:
            rr_label = rv["label"]
            rr_params = {
                **(best_params or {}),
                "atr_sl_mult": rv["atr_sl_mult"],
                "atr_tp_mult": rv["atr_tp_mult"],
            }
            broad_jobs.append((
                strategy_name, rr_params, pairs_data,
                self.account_balance, self.risk_pct, self.max_open_trades,
                None, "risk_reward_matrix", rr_label,
            ))

        # ---- Run all broad jobs in parallel ----
        if not broad_jobs:
            return all_results

        max_workers = min(len(broad_jobs), MAX_WORKERS)
        self._log.info(
            "broad_parallel_backtesting_start",
            strategy=strategy_name,
            total_jobs=len(broad_jobs),
            max_workers=max_workers,
        )

        if _in_worker_process():
            for job in broad_jobs:
                source = job[7]
                label = job[8]
                try:
                    result = _broad_backtest_worker(job)
                    if result and result["trade_count"] >= min_trades:
                        result["exploration_type"] = source
                        all_results.append(result)
                        self._log.info(
                            "broad_variation_result",
                            source=source,
                            label=label,
                            trades=result["trade_count"],
                            sharpe=round(result["sharpe_ratio"], 4),
                        )
                except Exception:
                    self._log.exception(
                        "broad_variation_failed",
                        source=source,
                        label=label,
                    )
        else:
            with ProcessPoolExecutor(max_workers=max_workers) as executor:
                futures = {
                    executor.submit(_broad_backtest_worker, job): job
                    for job in broad_jobs
                }
                for future in as_completed(futures):
                    job = futures[future]
                    source = job[7]
                    label = job[8]
                    try:
                        result = future.result()
                        if result and result["trade_count"] >= min_trades:
                            result["exploration_type"] = source
                            all_results.append(result)
                            self._log.info(
                                "broad_variation_result",
                                source=source,
                                label=label,
                                trades=result["trade_count"],
                                sharpe=round(result["sharpe_ratio"], 4),
                            )
                    except Exception:
                        self._log.exception(
                            "broad_variation_failed",
                            source=source,
                            label=label,
                        )

        # ---- Sort all results by Sharpe ratio descending ----
        all_results.sort(
            key=lambda r: (r.get("sharpe_ratio", 0), r.get("profit_factor", 0)),
            reverse=True,
        )

        self._log.info(
            "broad_exploration_complete",
            strategy=strategy_name,
            total_results=len(all_results),
            best_sharpe=all_results[0].get("sharpe_ratio", 0) if all_results else 0,
            breakdown={
                etype: sum(1 for r in all_results if r.get("exploration_type") == etype)
                for etype in [
                    "parameter_variation", "session_variation",
                    "pair_group", "indicator_overlay", "timeframe_proxy",
                    "exit_variation", "day_of_week_filter", "risk_reward_matrix",
                ]
            },
        )

        return all_results

    # ------------------------------------------------------------------
    # Exit / SL-TP variations
    # ------------------------------------------------------------------

    def generate_exit_variations(
        self,
        strategy_name: str,
    ) -> list[dict[str, Any]]:
        """Generate parameter dicts testing different SL/TP configurations.

        Each variation overrides ``atr_sl_mult`` and ``atr_tp_mult`` to
        explore different risk/reward profiles ranging from tight scalping
        stops to wide swing-trade targets.

        Parameters
        ----------
        strategy_name : str
            Registered strategy name (for logging).

        Returns
        -------
        list[dict]
            Parameter dicts with ``atr_sl_mult``, ``atr_tp_mult``, and
            ``label`` keys.
        """
        configs = [
            {"atr_sl_mult": 0.5, "atr_tp_mult": 1.0, "label": "exit_tight_scalp"},
            {"atr_sl_mult": 1.0, "atr_tp_mult": 2.0, "label": "exit_standard_1to2"},
            {"atr_sl_mult": 1.5, "atr_tp_mult": 4.5, "label": "exit_wide_1to3"},
            {"atr_sl_mult": 1.0, "atr_tp_mult": 1.0, "label": "exit_tight_1to1"},
            {"atr_sl_mult": 0.8, "atr_tp_mult": 3.0, "label": "exit_aggressive"},
            {"atr_sl_mult": 2.0, "atr_tp_mult": 2.5, "label": "exit_conservative"},
            {"atr_sl_mult": 2.5, "atr_tp_mult": 5.0, "label": "exit_very_wide"},
        ]
        variations: list[dict[str, Any]] = []
        for cfg in configs:
            variations.append(dict(cfg))
        self._log.info(
            "exit_variations_generated",
            strategy=strategy_name,
            count=len(variations),
        )
        return variations

    # ------------------------------------------------------------------
    # Day-of-week filter variations
    # ------------------------------------------------------------------

    def generate_day_of_week_filters(
        self,
        strategy_name: str,
    ) -> list[dict[str, Any]]:
        """Generate parameter dicts testing day-of-week trading filters.

        Tests individual trading days as well as multi-day combinations
        to discover weekly seasonality effects.  Monday=0, Friday=4.

        Parameters
        ----------
        strategy_name : str
            Registered strategy name (for logging).

        Returns
        -------
        list[dict]
            Each dict has ``_day_filter`` (list of allowed weekday ints)
            and ``label``.
        """
        configs = [
            {"_day_filter": [0], "label": "day_monday_only"},
            {"_day_filter": [1], "label": "day_tuesday_only"},
            {"_day_filter": [2], "label": "day_wednesday_only"},
            {"_day_filter": [3], "label": "day_thursday_only"},
            {"_day_filter": [4], "label": "day_friday_only"},
            {"_day_filter": [0, 1, 2], "label": "day_early_week"},
            {"_day_filter": [2, 3, 4], "label": "day_late_week"},
            {"_day_filter": [0, 1, 2, 3], "label": "day_no_friday"},
            {"_day_filter": [1, 2, 3], "label": "day_mid_week"},
        ]
        variations: list[dict[str, Any]] = []
        for cfg in configs:
            variations.append(dict(cfg))
        self._log.info(
            "day_of_week_filters_generated",
            strategy=strategy_name,
            count=len(variations),
        )
        return variations

    # ------------------------------------------------------------------
    # Risk-reward matrix
    # ------------------------------------------------------------------

    def generate_risk_reward_matrix(
        self,
        strategy_name: str,
    ) -> list[dict[str, Any]]:
        """Systematic R:R exploration across SL and TP multiplier grids.

        Generates all combinations of ATR-based stop-loss and take-profit
        multipliers, filtering to only those with R:R >= 1.0 (i.e.
        ``atr_tp_mult >= atr_sl_mult``).

        Parameters
        ----------
        strategy_name : str
            Registered strategy name (for logging).

        Returns
        -------
        list[dict]
            Parameter dicts with ``atr_sl_mult``, ``atr_tp_mult``, and
            ``label``.  Typically ~20 combinations.
        """
        sl_values = [0.5, 0.8, 1.0, 1.5, 2.0]
        tp_values = [1.0, 1.5, 2.0, 2.5, 3.0, 4.0]

        variations: list[dict[str, Any]] = []
        for sl, tp in itertools.product(sl_values, tp_values):
            if tp >= sl:  # R:R >= 1.0
                rr = round(tp / sl, 1)
                variations.append({
                    "atr_sl_mult": sl,
                    "atr_tp_mult": tp,
                    "label": f"rr_sl{sl}_tp{tp}_rr{rr}",
                })

        self._log.info(
            "risk_reward_matrix_generated",
            strategy=strategy_name,
            count=len(variations),
        )
        return variations

    # ------------------------------------------------------------------
    # Combined random variations
    # ------------------------------------------------------------------

    def generate_combined_variations(
        self,
        strategy_name: str,
        n: int = 20,
    ) -> list[dict[str, Any]]:
        """Generate novel parameter combinations by randomly mixing elements
        from ALL variation types.

        Each combination randomly selects:
        - A session window
        - An R:R ratio (SL/TP multipliers)
        - A day-of-week filter
        - An indicator overlay configuration

        This creates diverse combinations that systematic single-dimension
        exploration would miss.

        Parameters
        ----------
        strategy_name : str
            Registered strategy name.
        n : int
            Number of combined variations to generate (default 20).

        Returns
        -------
        list[dict]
            Parameter dicts combining elements from multiple variation
            dimensions, each with a ``label``.
        """
        rng = random.Random()

        # Gather building blocks
        sessions = self.generate_session_variations(strategy_name)
        rr_matrix = self.generate_risk_reward_matrix(strategy_name)
        day_filters = self.generate_day_of_week_filters(strategy_name)
        overlays = self.generate_indicator_overlay_variations(strategy_name)

        variations: list[dict[str, Any]] = []
        for i in range(n):
            combined: dict[str, Any] = {}

            # Pick a random session window
            session = rng.choice(sessions)
            combined["_session_override"] = session["_session_override"]

            # Pick a random R:R ratio
            rr = rng.choice(rr_matrix)
            combined["atr_sl_mult"] = rr["atr_sl_mult"]
            combined["atr_tp_mult"] = rr["atr_tp_mult"]

            # Pick a random day filter
            day = rng.choice(day_filters)
            combined["_day_filter"] = day["_day_filter"]

            # Pick a random indicator overlay
            overlay = dict(rng.choice(overlays))
            overlay_label = overlay.pop("label", "overlay")
            combined.update(overlay)

            # Build descriptive label
            session_tag = session["label"].replace("session_", "")
            rr_tag = f"sl{rr['atr_sl_mult']}_tp{rr['atr_tp_mult']}"
            day_tag = day["label"].replace("day_", "")
            combined["label"] = f"combined_{i}_{session_tag}_{rr_tag}_{day_tag}_{overlay_label}"

            variations.append(combined)

        self._log.info(
            "combined_variations_generated",
            strategy=strategy_name,
            count=len(variations),
        )
        return variations
