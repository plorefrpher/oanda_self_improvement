"""Monte Carlo simulation for trading strategy robustness testing.

Three simulation methods:
1. Trade Resampling -- shuffle trade order to test path dependency
2. Returns Bootstrapping -- bootstrap trade returns with replacement
3. Parameter Perturbation -- randomly perturb parameters to test sensitivity
"""
from __future__ import annotations
import os
from dataclasses import dataclass, field
from typing import Any
from concurrent.futures import ProcessPoolExecutor, as_completed

import numpy as np
import pandas as pd
import structlog

log = structlog.get_logger("monte_carlo")

MAX_WORKERS = int(os.environ.get("BACKTEST_MAX_WORKERS", max(1, os.cpu_count() - 2)))

def _in_worker_process() -> bool:
    """Return True if we're already inside a research worker (no nested pools)."""
    return os.environ.get("_RESEARCH_WORKER") == "1"


@dataclass
class MonteCarloResult:
    """Results from Monte Carlo simulation."""
    n_simulations: int = 0

    # Trade resampling results
    resample_mean_sharpe: float = 0.0
    resample_std_sharpe: float = 0.0
    resample_mean_pf: float = 0.0
    resample_mean_max_dd: float = 0.0
    resample_prob_of_loss: float = 1.0  # % of simulations with negative total PnL
    resample_5th_pctile_pnl: float = 0.0  # worst case 5th percentile
    resample_95th_pctile_pnl: float = 0.0  # best case 95th percentile

    # Bootstrap results
    bootstrap_mean_sharpe: float = 0.0
    bootstrap_std_sharpe: float = 0.0
    bootstrap_prob_of_loss: float = 1.0
    bootstrap_confidence_interval: tuple[float, float] = (0.0, 0.0)  # 95% CI for PnL

    # Parameter perturbation results
    param_mean_sharpe: float = 0.0
    param_std_sharpe: float = 0.0
    param_prob_of_loss: float = 1.0
    param_robust: bool = False  # True if >60% of perturbations are profitable

    # Overall assessment
    overall_prob_of_profit: float = 0.0  # combined probability across all methods
    risk_of_ruin: float = 1.0  # probability of hitting max drawdown limit
    expected_max_drawdown: float = 0.0

    # Raw data for plotting
    equity_curves: list[list[float]] = field(default_factory=list)
    pnl_distribution: list[float] = field(default_factory=list)


def _compute_sharpe(pnls: np.ndarray, annualisation: float = 252.0) -> float:
    """Annualised Sharpe from per-trade PnLs."""
    if len(pnls) < 2:
        return 0.0
    std = pnls.std(ddof=1)
    if std == 0:
        return 0.0
    return float((pnls.mean() / std) * np.sqrt(annualisation))


def _compute_profit_factor(pnls: np.ndarray) -> float:
    """Profit factor from PnL array."""
    wins = pnls[pnls > 0].sum()
    losses = abs(pnls[pnls < 0].sum())
    if losses == 0:
        return float("inf") if wins > 0 else 0.0
    return float(wins / losses)


def _compute_max_drawdown(pnls: np.ndarray) -> float:
    """Max drawdown (as a negative number) from PnL array."""
    equity = np.concatenate([[0.0], np.cumsum(pnls)])
    peak = np.maximum.accumulate(equity)
    dd = equity - peak
    return float(dd.min()) if len(dd) > 0 else 0.0


def _mc_worker(args: tuple) -> dict[str, Any]:
    """Module-level worker for parallel parameter perturbation backtests.

    Args is a tuple of (strategy_name, pairs_data, perturbed_params).
    Returns dict with sharpe, pf, total_pnl, trade_count.
    """
    strategy_name, pairs_data, perturbed_params = args
    import warnings
    warnings.filterwarnings("ignore")

    try:
        from strategies.registry import StrategyRegistry
        from analysis.backtester import Backtester

        registry = StrategyRegistry()
        strategy = registry.get_strategy(strategy_name)
        if not strategy:
            return {"sharpe": 0.0, "pf": 0.0, "total_pnl": 0.0, "trade_count": 0}

        # Apply perturbed params
        for k, v in perturbed_params.items():
            if hasattr(strategy, k):
                setattr(strategy, k, v)

        bt = Backtester(account_balance=10000.0, risk_pct=2.0)
        result = bt.run(strategy, pairs_data)

        return {
            "sharpe": result.sharpe_ratio,
            "pf": result.profit_factor,
            "total_pnl": result.total_pnl,
            "trade_count": result.trade_count,
        }
    except Exception:
        return {"sharpe": 0.0, "pf": 0.0, "total_pnl": 0.0, "trade_count": 0}


class MonteCarloSimulator:
    """Monte Carlo simulation engine for strategy validation."""

    def __init__(self, seed: int | None = None):
        self.rng = np.random.default_rng(seed)

    def resample_trades(
        self,
        trades_pnl: list[float],
        n_simulations: int = 1000,
    ) -> dict[str, Any]:
        """Shuffle trade order to test path dependency.

        For each simulation: randomly shuffle the trade order, compute
        equity curve, Sharpe, profit factor, max drawdown.
        """
        pnls = np.array(trades_pnl, dtype=float)
        n_trades = len(pnls)

        if n_trades < 2:
            return {
                "mean_sharpe": 0.0, "std_sharpe": 0.0, "mean_pf": 0.0,
                "mean_max_dd": 0.0, "prob_of_loss": 1.0,
                "pctile_5_pnl": 0.0, "pctile_95_pnl": 0.0,
                "equity_curves": [], "pnl_distribution": [],
                "max_dd_distribution": [],
            }

        sharpes = np.empty(n_simulations)
        pfs = np.empty(n_simulations)
        max_dds = np.empty(n_simulations)
        total_pnls = np.empty(n_simulations)
        equity_curves: list[list[float]] = []

        for i in range(n_simulations):
            shuffled = self.rng.permutation(pnls)
            sharpes[i] = _compute_sharpe(shuffled)
            pfs[i] = _compute_profit_factor(shuffled)
            max_dds[i] = _compute_max_drawdown(shuffled)
            total_pnls[i] = shuffled.sum()

            # Store first 100 equity curves for visualization
            if i < 100:
                eq = np.cumsum(shuffled).tolist()
                equity_curves.append(eq)

        prob_of_loss = float((total_pnls < 0).mean())

        return {
            "mean_sharpe": float(sharpes.mean()),
            "std_sharpe": float(sharpes.std()),
            "mean_pf": float(np.nanmean(np.where(np.isinf(pfs), np.nan, pfs))),
            "mean_max_dd": float(max_dds.mean()),
            "prob_of_loss": prob_of_loss,
            "pctile_5_pnl": float(np.percentile(total_pnls, 5)),
            "pctile_95_pnl": float(np.percentile(total_pnls, 95)),
            "equity_curves": equity_curves,
            "pnl_distribution": total_pnls.tolist(),
            "max_dd_distribution": max_dds.tolist(),
        }

    def bootstrap_returns(
        self,
        trades_pnl: list[float],
        n_simulations: int = 1000,
        sample_size: int | None = None,
    ) -> dict[str, Any]:
        """Bootstrap with replacement from the trade PnL distribution.

        Tests the statistical significance of the backtest results.
        """
        pnls = np.array(trades_pnl, dtype=float)
        n_trades = len(pnls)

        if n_trades < 2:
            return {
                "mean_sharpe": 0.0, "std_sharpe": 0.0,
                "prob_of_loss": 1.0, "confidence_interval": (0.0, 0.0),
                "pnl_distribution": [],
            }

        if sample_size is None:
            sample_size = n_trades

        sharpes = np.empty(n_simulations)
        total_pnls = np.empty(n_simulations)

        for i in range(n_simulations):
            sample = self.rng.choice(pnls, size=sample_size, replace=True)
            sharpes[i] = _compute_sharpe(sample)
            total_pnls[i] = sample.sum()

        prob_of_loss = float((total_pnls < 0).mean())
        ci_low = float(np.percentile(total_pnls, 2.5))
        ci_high = float(np.percentile(total_pnls, 97.5))

        return {
            "mean_sharpe": float(sharpes.mean()),
            "std_sharpe": float(sharpes.std()),
            "prob_of_loss": prob_of_loss,
            "confidence_interval": (round(ci_low, 2), round(ci_high, 2)),
            "pnl_distribution": total_pnls.tolist(),
        }

    def perturb_parameters(
        self,
        strategy_name: str,
        pairs_data: dict[str, pd.DataFrame],
        n_simulations: int = 50,
        perturbation_pct: float = 15.0,
    ) -> dict[str, Any]:
        """Randomly perturb each parameter by +/- perturbation_pct%.

        Tests parameter sensitivity -- a robust strategy degrades gracefully.
        Uses ProcessPoolExecutor for parallel backtests.
        """
        from strategies.registry import StrategyRegistry

        registry = StrategyRegistry()
        strategy = registry.get_strategy(strategy_name)
        if not strategy:
            log.warning("perturb_strategy_not_found", name=strategy_name)
            return {
                "mean_sharpe": 0.0, "std_sharpe": 0.0,
                "prob_of_loss": 1.0, "robust": False,
                "sharpe_distribution": [],
            }

        # Get current parameters
        base_params = {}
        if hasattr(strategy, "get_parameters"):
            base_params = strategy.get_parameters()
        elif hasattr(strategy, "__dict__"):
            # Extract numeric parameters from strategy attributes
            for k, v in strategy.__dict__.items():
                if isinstance(v, (int, float)) and not k.startswith("_"):
                    base_params[k] = v

        if not base_params:
            log.warning("perturb_no_params", strategy=strategy_name)
            return {
                "mean_sharpe": 0.0, "std_sharpe": 0.0,
                "prob_of_loss": 1.0, "robust": False,
                "sharpe_distribution": [],
            }

        # Generate perturbed parameter sets
        worker_args = []
        for _ in range(n_simulations):
            perturbed = {}
            for k, v in base_params.items():
                if isinstance(v, (int, float)) and v != 0:
                    factor = 1.0 + self.rng.uniform(
                        -perturbation_pct / 100.0,
                        perturbation_pct / 100.0,
                    )
                    new_val = v * factor
                    # Preserve type
                    perturbed[k] = int(round(new_val)) if isinstance(v, int) else new_val
                else:
                    perturbed[k] = v
            worker_args.append((strategy_name, pairs_data, perturbed))

        # Run in parallel
        sharpes = []
        total_pnls = []
        workers = min(MAX_WORKERS, n_simulations)

        if _in_worker_process():
            # Already inside a research worker — run sequentially
            for args in worker_args:
                try:
                    result = _mc_worker(args)
                    sharpes.append(result["sharpe"])
                    total_pnls.append(result["total_pnl"])
                except Exception:
                    pass
        else:
            try:
                with ProcessPoolExecutor(max_workers=workers) as executor:
                    futures = {executor.submit(_mc_worker, args): i for i, args in enumerate(worker_args)}
                    for future in as_completed(futures):
                        try:
                            result = future.result(timeout=120)
                            sharpes.append(result["sharpe"])
                            total_pnls.append(result["total_pnl"])
                        except Exception:
                            pass  # Skip failed workers
            except Exception as e:
                log.error("perturb_parallel_error", error=str(e))
                # Fall back to sequential
                for args in worker_args:
                    try:
                        result = _mc_worker(args)
                        sharpes.append(result["sharpe"])
                        total_pnls.append(result["total_pnl"])
                    except Exception:
                        pass  # Skip failed workers

        if not sharpes:
            return {
                "mean_sharpe": 0.0, "std_sharpe": 0.0,
                "prob_of_loss": 1.0, "robust": False,
                "sharpe_distribution": [],
            }

        sharpes_arr = np.array(sharpes)
        pnls_arr = np.array(total_pnls)

        profitable_count = int((pnls_arr > 0).sum())
        prob_of_loss = float((pnls_arr <= 0).mean()) if len(pnls_arr) > 0 else 1.0
        robust = profitable_count > 0.6 * len(pnls_arr)

        return {
            "mean_sharpe": float(sharpes_arr.mean()),
            "std_sharpe": float(sharpes_arr.std()),
            "prob_of_loss": prob_of_loss,
            "robust": robust,
            "sharpe_distribution": sharpes.copy(),
        }

    def risk_of_ruin(
        self,
        trades_pnl: list[float],
        max_drawdown_pct: float = 15.0,
        n_simulations: int = 5000,
        account_balance: float = 10000.0,
    ) -> float:
        """Simulate many trade sequences and count how many hit the max drawdown limit.

        Returns the probability of ruin (hitting max_drawdown_pct).
        """
        pnls = np.array(trades_pnl, dtype=float)
        n_trades = len(pnls)

        if n_trades < 2:
            return 1.0

        ruin_count = 0

        for _ in range(n_simulations):
            shuffled = self.rng.permutation(pnls)
            equity = account_balance + np.cumsum(shuffled)
            peak = np.maximum.accumulate(np.concatenate([[account_balance], equity]))
            # peak has len n_trades+1, equity has len n_trades; align them
            peak = peak[1:]
            drawdown_pct = (peak - equity) / peak
            if drawdown_pct.max() >= (max_drawdown_pct / 100.0):
                ruin_count += 1

        return ruin_count / n_simulations

    def full_monte_carlo(
        self,
        strategy_name: str,
        trades_pnl: list[float],
        pairs_data: dict[str, pd.DataFrame] | None = None,
        n_simulations: int = 1000,
    ) -> MonteCarloResult:
        """Run all MC methods and combine into a single MonteCarloResult.

        Parameters
        ----------
        strategy_name : str
            Name of the strategy (used for parameter perturbation).
        trades_pnl : list[float]
            List of per-trade PnL values from a backtest.
        pairs_data : dict or None
            Pair DataFrames for parameter perturbation backtests.
            If None, parameter perturbation is skipped.
        n_simulations : int
            Number of simulations for resample and bootstrap methods.
        """
        result = MonteCarloResult(n_simulations=n_simulations)

        if len(trades_pnl) < 2:
            log.warning("mc_insufficient_trades", strategy=strategy_name, n=len(trades_pnl))
            return result

        # 1. Trade Resampling
        log.info("mc_resample_start", strategy=strategy_name, n=n_simulations)
        resample = self.resample_trades(trades_pnl, n_simulations=n_simulations)
        result.resample_mean_sharpe = resample["mean_sharpe"]
        result.resample_std_sharpe = resample["std_sharpe"]
        result.resample_mean_pf = resample["mean_pf"]
        result.resample_mean_max_dd = resample["mean_max_dd"]
        result.resample_prob_of_loss = resample["prob_of_loss"]
        result.resample_5th_pctile_pnl = resample["pctile_5_pnl"]
        result.resample_95th_pctile_pnl = resample["pctile_95_pnl"]

        # 2. Bootstrap Returns
        log.info("mc_bootstrap_start", strategy=strategy_name, n=n_simulations)
        bootstrap = self.bootstrap_returns(trades_pnl, n_simulations=n_simulations)
        result.bootstrap_mean_sharpe = bootstrap["mean_sharpe"]
        result.bootstrap_std_sharpe = bootstrap["std_sharpe"]
        result.bootstrap_prob_of_loss = bootstrap["prob_of_loss"]
        result.bootstrap_confidence_interval = bootstrap["confidence_interval"]

        # 3. Parameter Perturbation (if pairs_data provided)
        if pairs_data is not None:
            log.info("mc_perturb_start", strategy=strategy_name, n=min(50, n_simulations))
            perturb = self.perturb_parameters(
                strategy_name=strategy_name,
                pairs_data=pairs_data,
                n_simulations=min(50, n_simulations),
                perturbation_pct=15.0,
            )
            result.param_mean_sharpe = perturb["mean_sharpe"]
            result.param_std_sharpe = perturb["std_sharpe"]
            result.param_prob_of_loss = perturb["prob_of_loss"]
            result.param_robust = perturb["robust"]

        # 4. Risk of Ruin
        log.info("mc_ruin_start", strategy=strategy_name)
        result.risk_of_ruin = self.risk_of_ruin(
            trades_pnl, max_drawdown_pct=15.0, n_simulations=5000
        )

        # Overall assessment
        resample_profit = 1.0 - result.resample_prob_of_loss
        bootstrap_profit = 1.0 - result.bootstrap_prob_of_loss
        if pairs_data is not None:
            param_profit = 1.0 - result.param_prob_of_loss
            result.overall_prob_of_profit = (resample_profit + bootstrap_profit + param_profit) / 3.0
        else:
            result.overall_prob_of_profit = (resample_profit + bootstrap_profit) / 2.0

        result.expected_max_drawdown = result.resample_mean_max_dd

        # Store sample equity curves and PnL distribution
        result.equity_curves = resample.get("equity_curves", [])[:100]
        result.pnl_distribution = resample.get("pnl_distribution", [])

        log.info(
            "mc_complete",
            strategy=strategy_name,
            overall_prob_profit=round(result.overall_prob_of_profit, 3),
            risk_of_ruin=round(result.risk_of_ruin, 3),
            resample_sharpe=round(result.resample_mean_sharpe, 3),
            bootstrap_ci=result.bootstrap_confidence_interval,
        )

        return result
