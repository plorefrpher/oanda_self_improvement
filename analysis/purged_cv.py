"""Combinatorial Purged Cross-Validation (CPCV).

Based on Marcos López de Prado's methodology from
"Advances in Financial Machine Learning".
"""
from __future__ import annotations
import itertools
import math
from dataclasses import dataclass, field
from typing import Any
import os
from concurrent.futures import ProcessPoolExecutor, as_completed
import numpy as np
import pandas as pd
import structlog

log = structlog.get_logger("purged_cv")

MAX_WORKERS = int(os.environ.get("BACKTEST_MAX_WORKERS", max(1, os.cpu_count() - 2)))

def _in_worker_process() -> bool:
    """Return True if we're already inside a research worker (no nested pools)."""
    return os.environ.get("_RESEARCH_WORKER") == "1"


@dataclass
class CPCVResult:
    """Results from Combinatorial Purged Cross-Validation."""
    n_paths: int = 0
    mean_sharpe: float = 0.0
    std_sharpe: float = 0.0
    mean_pf: float = 0.0
    prob_of_loss: float = 1.0  # % of paths with negative Sharpe
    deflated_sharpe: float = 0.0  # Sharpe adjusted for multiple testing
    path_sharpes: list[float] = field(default_factory=list)
    path_pfs: list[float] = field(default_factory=list)
    path_trade_counts: list[int] = field(default_factory=list)


class PurgedKFold:
    """K-Fold with purging and embargo for time-series data."""

    def __init__(self, n_splits: int = 5, purge_bars: int = 4, embargo_bars: int = 4):
        self.n_splits = n_splits
        self.purge_bars = purge_bars
        self.embargo_bars = embargo_bars

    def split(self, n_samples: int):
        """Yield (train_indices, test_indices) with purge and embargo."""
        fold_size = n_samples // self.n_splits
        indices = np.arange(n_samples)

        for i in range(self.n_splits):
            test_start = i * fold_size
            test_end = n_samples if i == self.n_splits - 1 else min((i + 1) * fold_size, n_samples)

            # Purge: remove bars around test boundaries
            purge_start = max(0, test_start - self.purge_bars)
            # Embargo: remove bars after test end
            embargo_end = min(n_samples, test_end + self.embargo_bars)

            test_idx = indices[test_start:test_end]
            train_idx = np.concatenate([
                indices[:purge_start],
                indices[embargo_end:]
            ])

            if len(train_idx) > 0 and len(test_idx) > 0:
                yield train_idx, test_idx


class CombinatorialPurgedCV:
    """Combinatorial Purged Cross-Validation.

    Generates C(n_splits, n_test_groups) combinations, each using
    n_test_groups folds as test and the rest as train, with purging
    and embargo at boundaries.
    """

    def __init__(self, n_splits: int = 6, n_test_groups: int = 2,
                 purge_bars: int = 4, embargo_bars: int = 4):
        self.n_splits = n_splits
        self.n_test_groups = n_test_groups
        self.purge_bars = purge_bars
        self.embargo_bars = embargo_bars

    def get_combinations(self):
        """Return all C(n_splits, n_test_groups) combinations."""
        return list(itertools.combinations(range(self.n_splits), self.n_test_groups))

    def split(self, n_samples: int):
        """Yield (train_indices, test_indices) for each combination."""
        fold_size = n_samples // self.n_splits
        indices = np.arange(n_samples)

        for combo in self.get_combinations():
            test_folds = set(combo)

            # Build test indices
            test_ranges = []
            for fold_i in sorted(test_folds):
                start = fold_i * fold_size
                end = n_samples if fold_i == self.n_splits - 1 else min((fold_i + 1) * fold_size, n_samples)
                test_ranges.append((start, end))

            test_idx = np.concatenate([indices[s:e] for s, e in test_ranges])

            # Build train indices with purge and embargo
            excluded = set()
            for start, end in test_ranges:
                # Purge before test
                for j in range(max(0, start - self.purge_bars), start):
                    excluded.add(j)
                # Test itself
                for j in range(start, end):
                    excluded.add(j)
                # Embargo after test
                for j in range(end, min(n_samples, end + self.embargo_bars)):
                    excluded.add(j)

            train_idx = np.array([i for i in range(n_samples) if i not in excluded])

            if len(train_idx) > 0 and len(test_idx) > 0:
                yield train_idx, test_idx


def _deflated_sharpe(observed_sharpe: float, n_trials: int,
                     sharpe_std: float, skew: float = 0.0,
                     kurtosis: float = 3.0) -> float:
    """Compute the Deflated Sharpe Ratio (DSR).

    Adjusts the observed Sharpe for the number of trials conducted.
    From Lopez de Prado (2018).
    """
    if sharpe_std <= 0 or n_trials <= 1:
        return 0.0

    # Expected maximum Sharpe under null (all strategies are random)
    from scipy import stats
    e_max_sharpe = sharpe_std * (
        (1 - np.euler_gamma) * stats.norm.ppf(1 - 1.0 / n_trials) +
        np.euler_gamma * stats.norm.ppf(1 - 1.0 / (n_trials * np.e))
    )

    # PSR: probability that true Sharpe > 0 given observed
    # Incorporate skew and kurtosis into the denominator per Lopez de Prado
    SR = observed_sharpe
    inner = max(1e-10, 1 - skew * SR + (kurtosis - 1) / 4 * SR ** 2)
    denom = math.sqrt(inner)
    if denom <= 0:
        denom = 1.0
    adjusted_std = sharpe_std * denom
    if adjusted_std > 0:
        psr = stats.norm.cdf(
            (observed_sharpe - e_max_sharpe) / adjusted_std
        )
    else:
        psr = 0.0

    return float(psr)


def _cpcv_worker(args):
    """Worker for parallel CPCV path backtesting.

    When use_meta_labeling is True (6th element of args), the worker:
    1. Generates signals on train data and labels them via triple-barrier
    2. Trains a MetaLabeler on (features, labels)
    3. Passes the trained meta_labeler into the backtester for test data
    """
    strategy_name, train_idx, test_idx, pairs_data_dict = args[:4]
    use_meta_labeling = args[4] if len(args) > 4 else False
    max_holding_bars = args[5] if len(args) > 5 else 40

    import sys, os
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

    from strategies.registry import StrategyRegistry
    from analysis.backtester import Backtester

    registry = StrategyRegistry()
    strategy = registry.get_strategy(strategy_name)
    if not strategy:
        return None

    # Build train and test data from indices
    train_pairs = {}
    test_pairs = {}
    for pair, df in pairs_data_dict.items():
        if len(df) > max(test_idx):
            test_df = df.iloc[test_idx].reset_index(drop=True)
            if len(test_df) > 50:
                test_pairs[pair] = test_df
        if len(df) > max(train_idx):
            train_df = df.iloc[train_idx].reset_index(drop=True)
            if len(train_df) > 50:
                train_pairs[pair] = train_df

    if not test_pairs:
        return None

    # Train meta-labeler on train fold if requested
    meta_labeler = None
    if use_meta_labeling and train_pairs:
        try:
            from analysis.triple_barrier import label_signals
            from analysis.feature_builder import build_features
            from analysis.meta_labeler import MetaLabeler
            from strategies.base import Direction

            # Generate and label signals per-pair individually, then concatenate
            all_labeled = []
            all_features = []
            for pair, tdf in train_pairs.items():
                tdf_ind = strategy.calculate_indicators(tdf.copy())
                warmup = 50
                pair_signal_rows = []
                for i in range(warmup, len(tdf_ind)):
                    sig = strategy.generate_signal(tdf_ind.iloc[: i + 1], pair)
                    if sig is not None and sig.is_actionable:
                        direction = 1 if sig.direction == Direction.BUY else -1
                        atr_val = tdf_ind["atr"].iloc[i] if "atr" in tdf_ind.columns else 0.0
                        tp_dist = abs(sig.take_profit - sig.entry_price)
                        sl_dist = abs(sig.entry_price - sig.stop_loss)
                        tp_mult = tp_dist / atr_val if atr_val > 0 else 2.0
                        sl_mult = sl_dist / atr_val if atr_val > 0 else 1.0
                        pair_signal_rows.append({
                            "bar_idx": i,
                            "direction": direction,
                            "atr_tp_mult": tp_mult,
                            "atr_sl_mult": sl_mult,
                        })

                if pair_signal_rows:
                    import pandas as _pd
                    pair_sig_df = _pd.DataFrame(pair_signal_rows)
                    pair_labeled = label_signals(tdf_ind, pair_sig_df, max_holding_bars=max_holding_bars)
                    pair_features = build_features(tdf_ind, pair_labeled["bar_idx"].values)
                    all_labeled.append(pair_labeled)
                    all_features.append(pair_features)

            if all_labeled and sum(len(lb) for lb in all_labeled) >= 30:
                import pandas as _pd
                labeled = _pd.concat(all_labeled, ignore_index=True)
                features = _pd.concat(all_features, ignore_index=True)

                meta_labeler = MetaLabeler()
                meta_labeler.train(features, labeled["label"].values)
        except Exception:
            meta_labeler = None  # fall back to no filtering

    bt = Backtester(account_balance=10000.0, risk_pct=2.0)
    result = bt.run(strategy, test_pairs, meta_labeler=meta_labeler)

    return {
        "sharpe": result.sharpe_ratio,
        "pf": result.profit_factor,
        "trades": result.trade_count,
        "pnl": result.total_pnl,
    }


def run_cpcv(strategy_name: str, pairs_data: dict[str, pd.DataFrame],
             n_splits: int = 6, n_test_groups: int = 2,
             purge_bars: int = 4, embargo_bars: int = 4,
             use_meta_labeling: bool = False,
             max_holding_bars: int = 40) -> CPCVResult:
    """Run CPCV on a strategy across its pairs data.

    Parameters
    ----------
    use_meta_labeling : bool
        When True, each fold trains a MetaLabeler on the train split and
        applies it to filter signals on the test split.
    max_holding_bars : int
        Vertical barrier for triple-barrier labeling (default 40 = 10h on M15).

    Returns CPCVResult with distribution of path performance metrics.
    """
    # Use the length of the shortest pair's data
    min_len = min(len(df) for df in pairs_data.values())

    # CRITICAL: when meta-labeling is active, increase purge to prevent
    # label leakage -- labels look forward up to max_holding_bars
    effective_purge = max(purge_bars, max_holding_bars) if use_meta_labeling else purge_bars

    cpcv = CombinatorialPurgedCV(
        n_splits=n_splits,
        n_test_groups=n_test_groups,
        purge_bars=effective_purge,
        embargo_bars=embargo_bars,
    )

    splits = list(cpcv.split(min_len))
    n_paths = len(splits)

    log.info("cpcv_start", strategy=strategy_name, n_paths=n_paths,
             n_splits=n_splits, n_test_groups=n_test_groups,
             data_len=min_len)

    # Truncate all pair DataFrames to min_len to prevent index misalignment
    pairs_data_truncated = {p: df.iloc[:min_len] for p, df in pairs_data.items()}

    # Run paths in parallel
    worker_args = [
        (strategy_name, train_idx, test_idx, pairs_data_truncated, use_meta_labeling, max_holding_bars)
        for train_idx, test_idx in splits
    ]

    max_workers = min(len(worker_args), MAX_WORKERS)
    path_results = []

    if _in_worker_process():
        for args in worker_args:
            try:
                r = _cpcv_worker(args)
                if r and r["trades"] >= 5:
                    path_results.append(r)
            except Exception as e:
                log.warning("cpcv_path_error", error=str(e))
    else:
        with ProcessPoolExecutor(max_workers=max_workers) as executor:
            futures = [executor.submit(_cpcv_worker, args) for args in worker_args]
            for future in as_completed(futures):
                try:
                    r = future.result()
                    if r and r["trades"] >= 5:
                        path_results.append(r)
                except Exception as e:
                    log.warning("cpcv_path_error", error=str(e))

    if not path_results:
        log.warning("cpcv_no_valid_paths", strategy=strategy_name)
        return CPCVResult()

    sharpes = [r["sharpe"] for r in path_results]
    pfs = [r["pf"] for r in path_results]
    trade_counts = [r["trades"] for r in path_results]

    mean_sharpe = float(np.mean(sharpes))
    std_sharpe = float(np.std(sharpes, ddof=1)) if len(sharpes) > 1 else 0.0
    prob_loss = float(sum(1 for s in sharpes if s < 0) / len(sharpes))

    deflated = _deflated_sharpe(
        observed_sharpe=mean_sharpe,
        n_trials=n_paths,
        sharpe_std=std_sharpe,
    )

    result = CPCVResult(
        n_paths=len(path_results),
        mean_sharpe=mean_sharpe,
        std_sharpe=std_sharpe,
        mean_pf=float(np.mean(pfs)),
        prob_of_loss=prob_loss,
        deflated_sharpe=deflated,
        path_sharpes=sharpes,
        path_pfs=pfs,
        path_trade_counts=trade_counts,
    )

    log.info("cpcv_complete", strategy=strategy_name,
             n_paths=result.n_paths,
             mean_sharpe=round(mean_sharpe, 3),
             std_sharpe=round(std_sharpe, 3),
             prob_loss=round(prob_loss, 3),
             deflated_sharpe=round(deflated, 3),
             mean_pf=round(result.mean_pf, 3))

    return result
