"""Walk-forward optimisation using Optuna with TPE sampler.

Rolling in-sample/out-of-sample windows with WFE computation
and parameter sensitivity analysis.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np
import optuna
import pandas as pd
import structlog

from analysis.backtester import Backtester, BacktestResult
from strategies.base import BaseStrategy

log = structlog.get_logger(service="walk_forward")

MAX_WORKERS = int(os.environ.get("BACKTEST_MAX_WORKERS", max(1, os.cpu_count() - 2)))

# Suppress Optuna info logging (very chatty)
optuna.logging.set_verbosity(optuna.logging.WARNING)

STUDY_DB_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "logs")


# ---------------------------------------------------------------------------
# Result containers
# ---------------------------------------------------------------------------

@dataclass
class WindowResult:
    """Result from a single IS/OOS window."""

    window_index: int
    is_start: datetime
    is_end: datetime
    oos_start: datetime
    oos_end: datetime
    best_params: dict[str, Any]
    is_sharpe: float
    oos_sharpe: float
    is_pf: float
    oos_pf: float
    is_trades: int
    oos_trades: int
    wfe: float  # oos_sharpe / is_sharpe
    sensitivity_pass: bool = True
    sensitivity_detail: dict[str, Any] = field(default_factory=dict)


@dataclass
class WalkForwardResult:
    """Aggregate result of a full walk-forward optimisation."""

    windows: list[WindowResult] = field(default_factory=list)
    overall_wfe: float = 0.0
    overall_oos_sharpe: float = 0.0
    overall_oos_pf: float = 0.0
    best_params_per_window: list[dict[str, Any]] = field(default_factory=list)
    combined_oos_result: BacktestResult | None = None
    sensitivity_pass_rate: float = 0.0
    study_name: str = ""

    def summary(self) -> dict[str, Any]:
        return {
            "windows": len(self.windows),
            "overall_wfe": round(self.overall_wfe, 4),
            "overall_oos_sharpe": round(self.overall_oos_sharpe, 4),
            "overall_oos_pf": round(self.overall_oos_pf, 4),
            "sensitivity_pass_rate": round(self.sensitivity_pass_rate, 4),
        }


# ---------------------------------------------------------------------------
# Walk-Forward Optimiser
# ---------------------------------------------------------------------------

class WalkForwardOptimiser:
    """Rolling walk-forward optimisation with Optuna TPE sampler.

    Usage::

        wfo = WalkForwardOptimiser(account_balance=10_000)
        result = wfo.run(strategy, pairs_data, is_weeks=5, oos_weeks=1)
    """

    def __init__(
        self,
        account_balance: float = 10_000.0,
        risk_pct: float = 2.0,
    ) -> None:
        self.account_balance = account_balance
        self.risk_pct = risk_pct
        self._log = log.bind(component="walk_forward")

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    def run(
        self,
        strategy: BaseStrategy,
        pairs_data: dict[str, pd.DataFrame],
        is_weeks: int = 5,
        oos_weeks: int = 1,
        n_trials: int = 200,
        sensitivity_pct: float = 20.0,
    ) -> WalkForwardResult:
        """Execute rolling walk-forward optimisation.

        Parameters
        ----------
        strategy:
            Strategy with ``parameter_bounds`` defined.
        pairs_data:
            ``{pair: DataFrame}`` – full history for each pair.
        is_weeks / oos_weeks:
            In-sample / out-of-sample window widths.
        n_trials:
            Optuna trials per window.
        sensitivity_pct:
            Perturbation range (%) for sensitivity analysis.
        """
        if not pairs_data:
            self._log.warning("empty_pairs_data")
            return WalkForwardResult()

        windows = self._build_windows(pairs_data, is_weeks, oos_weeks)
        if not windows:
            self._log.error("no_windows", msg="Not enough data for walk-forward")
            return WalkForwardResult()

        self._log.info(
            "walk_forward_start",
            n_windows=len(windows),
            is_weeks=is_weeks,
            oos_weeks=oos_weeks,
            n_trials=n_trials,
        )

        os.makedirs(STUDY_DB_DIR, exist_ok=True)
        study_name = f"wfo_{strategy.name}_{datetime.now(timezone.utc):%Y%m%d_%H%M%S}"
        storage = f"sqlite:///{os.path.join(STUDY_DB_DIR, 'optuna_studies.db')}"

        result = WalkForwardResult(study_name=study_name)

        for idx, (is_start, is_end, oos_start, oos_end) in enumerate(windows):
            self._log.info(
                "window_start",
                window=idx,
                is_range=f"{is_start.date()} -> {is_end.date()}",
                oos_range=f"{oos_start.date()} -> {oos_end.date()}",
            )

            window_result = self._optimise_window(
                strategy=strategy,
                pairs_data=pairs_data,
                is_start=is_start,
                is_end=is_end,
                oos_start=oos_start,
                oos_end=oos_end,
                window_index=idx,
                n_trials=n_trials,
                study_name=f"{study_name}_w{idx}",
                storage=storage,
                sensitivity_pct=sensitivity_pct,
            )
            result.windows.append(window_result)
            result.best_params_per_window.append(window_result.best_params)

        # Aggregate
        if result.windows:
            valid_wfes = [w.wfe for w in result.windows if np.isfinite(w.wfe)]
            result.overall_wfe = float(np.mean(valid_wfes)) if valid_wfes else 0.0

            oos_sharpes = [w.oos_sharpe for w in result.windows]
            result.overall_oos_sharpe = float(np.mean(oos_sharpes))

            oos_pfs = [w.oos_pf for w in result.windows if np.isfinite(w.oos_pf)]
            result.overall_oos_pf = float(np.mean(oos_pfs)) if oos_pfs else 0.0

            sens_passes = sum(1 for w in result.windows if w.sensitivity_pass)
            result.sensitivity_pass_rate = sens_passes / len(result.windows)

        self._log.info("walk_forward_complete", **result.summary())
        return result

    # ------------------------------------------------------------------
    # Window construction
    # ------------------------------------------------------------------

    def _build_windows(
        self,
        pairs_data: dict[str, pd.DataFrame],
        is_weeks: int,
        oos_weeks: int,
    ) -> list[tuple[datetime, datetime, datetime, datetime]]:
        """Build rolling (IS_start, IS_end, OOS_start, OOS_end) tuples."""
        # Find global min/max timestamp across all pairs
        all_min, all_max = [], []
        for df in pairs_data.values():
            ts = pd.to_datetime(df["timestamp"], utc=True)
            all_min.append(ts.min())
            all_max.append(ts.max())

        data_start = min(all_min)
        data_end = max(all_max)

        is_delta = timedelta(weeks=is_weeks)
        oos_delta = timedelta(weeks=oos_weeks)
        step = oos_delta  # roll forward by OOS width

        windows: list[tuple[datetime, datetime, datetime, datetime]] = []
        cursor = data_start

        while cursor + is_delta + oos_delta <= data_end:
            is_start = cursor
            is_end = cursor + is_delta
            # OOS starts one microsecond after IS ends to prevent data leakage.
            # Without this gap, the bar at exactly is_end would appear in both
            # the IS window (backtester uses <=) and the OOS window.
            oos_start = is_end + timedelta(microseconds=1)
            oos_end = is_end + oos_delta
            windows.append((is_start, is_end, oos_start, oos_end))
            cursor += step

        return windows

    # ------------------------------------------------------------------
    # Single window optimisation
    # ------------------------------------------------------------------

    def _optimise_window(
        self,
        strategy: BaseStrategy,
        pairs_data: dict[str, pd.DataFrame],
        is_start: datetime,
        is_end: datetime,
        oos_start: datetime,
        oos_end: datetime,
        window_index: int,
        n_trials: int,
        study_name: str,
        storage: str,
        sensitivity_pct: float,
    ) -> WindowResult:
        backtester = Backtester(
            account_balance=self.account_balance,
            risk_pct=self.risk_pct,
        )

        # --- Create Optuna study ---
        study = optuna.create_study(
            study_name=study_name,
            storage=storage,
            direction="maximize",
            sampler=optuna.samplers.TPESampler(seed=42),
            load_if_exists=True,
        )

        def objective(trial: optuna.Trial) -> float:
            params = self._suggest_params(trial, strategy.parameter_bounds, strategy.parameters)
            try:
                result = backtester.run(
                    strategy=strategy,
                    pairs_data=pairs_data,
                    start_date=is_start,
                    end_date=is_end,
                    params=params,
                )
            except Exception:
                self._log.warning("trial_failed", window=window_index, exc_info=True)
                return -1e6

            if result.trade_count < 5:
                return -1e6

            return result.sharpe_ratio

        # Sequential trials — backtesting inside is already parallelised via ProcessPoolExecutor
        study.optimize(objective, n_trials=n_trials, n_jobs=min(3, MAX_WORKERS), show_progress_bar=False)

        try:
            best_params = self._extract_best_params(study, strategy.parameter_bounds, strategy.parameters)
        except ValueError:
            self._log.warning("no_completed_trials", window=window_index)
            return WindowResult(
                window_index=window_index,
                is_start=is_start,
                is_end=is_end,
                oos_start=oos_start,
                oos_end=oos_end,
                best_params={},
                is_sharpe=0.0,
                oos_sharpe=0.0,
                is_pf=0.0,
                oos_pf=0.0,
                is_trades=0,
                oos_trades=0,
                wfe=0.0,
            )

        # --- Run IS with best params ---
        is_result = backtester.run(
            strategy=strategy,
            pairs_data=pairs_data,
            start_date=is_start,
            end_date=is_end,
            params=best_params,
        )

        # --- Run OOS with best params (true out-of-sample) ---
        oos_result = backtester.run(
            strategy=strategy,
            pairs_data=pairs_data,
            start_date=oos_start,
            end_date=oos_end,
            params=best_params,
        )

        # WFE — only meaningful when IS optimisation found a profitable strategy
        if is_result.sharpe_ratio > 0:
            wfe = oos_result.sharpe_ratio / is_result.sharpe_ratio
        else:
            wfe = 0.0  # IS failed to find profitable params; WFE undefined

        # --- Sensitivity analysis ---
        sens_pass, sens_detail = self._sensitivity_analysis(
            strategy=strategy,
            pairs_data=pairs_data,
            best_params=best_params,
            is_start=is_start,
            is_end=is_end,
            base_sharpe=is_result.sharpe_ratio,
            pct=sensitivity_pct,
            backtester=backtester,
        )

        self._log.info(
            "window_complete",
            window=window_index,
            is_sharpe=round(is_result.sharpe_ratio, 4),
            oos_sharpe=round(oos_result.sharpe_ratio, 4),
            wfe=round(wfe, 4),
            sensitivity_pass=sens_pass,
        )

        return WindowResult(
            window_index=window_index,
            is_start=is_start,
            is_end=is_end,
            oos_start=oos_start,
            oos_end=oos_end,
            best_params=best_params,
            is_sharpe=is_result.sharpe_ratio,
            oos_sharpe=oos_result.sharpe_ratio,
            is_pf=is_result.profit_factor,
            oos_pf=oos_result.profit_factor,
            is_trades=is_result.trade_count,
            oos_trades=oos_result.trade_count,
            wfe=wfe,
            sensitivity_pass=sens_pass,
            sensitivity_detail=sens_detail,
        )

    # ------------------------------------------------------------------
    # Optuna parameter suggestion
    # ------------------------------------------------------------------

    def _suggest_params(
        self,
        trial: optuna.Trial,
        bounds: dict[str, tuple[float, float]],
        default_params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Map strategy parameter_bounds into Optuna trial suggestions."""
        default_params = default_params or {}
        params: dict[str, Any] = {}
        for name, (lo, hi) in bounds.items():
            # Check the strategy's default value type first; fall back to bounds heuristic
            if name in default_params and isinstance(default_params[name], int):
                params[name] = trial.suggest_int(name, int(lo), int(hi))
            elif float(lo) == int(lo) and float(hi) == int(hi) and hi - lo >= 1:
                params[name] = trial.suggest_int(name, int(lo), int(hi))
            else:
                params[name] = trial.suggest_float(name, lo, hi)
        return params

    def _extract_best_params(
        self,
        study: optuna.Study,
        bounds: dict[str, tuple[float, float]],
        default_params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Extract best params, casting ints where appropriate."""
        default_params = default_params or {}
        raw = study.best_params
        params: dict[str, Any] = {}
        for name, val in raw.items():
            if name in bounds:
                lo, hi = bounds[name]
                if name in default_params and isinstance(default_params[name], int):
                    params[name] = int(round(val))
                elif float(lo) == int(lo) and float(hi) == int(hi):
                    params[name] = int(round(val))
                else:
                    params[name] = val
            else:
                params[name] = val
        return params

    # ------------------------------------------------------------------
    # Sensitivity analysis
    # ------------------------------------------------------------------

    def _sensitivity_analysis(
        self,
        strategy: BaseStrategy,
        pairs_data: dict[str, pd.DataFrame],
        best_params: dict[str, Any],
        is_start: datetime,
        is_end: datetime,
        base_sharpe: float,
        pct: float,
        backtester: Backtester,
    ) -> tuple[bool, dict[str, Any]]:
        """Perturb each parameter by ±pct% and check for graceful degradation.

        A parameter *passes* if perturbed Sharpe remains > 50% of base.
        The overall test passes if all parameters pass.
        """
        if base_sharpe <= 0:
            return False, {"reason": "base_sharpe_non_positive"}

        detail: dict[str, Any] = {}
        all_pass = True
        threshold = base_sharpe * 0.5

        for name, value in best_params.items():
            if name not in strategy.parameter_bounds:
                continue

            lo, hi = strategy.parameter_bounds[name]
            perturbations: list[float] = []

            for direction in (-1, 1):
                delta = abs(value) * (pct / 100.0) * direction
                if delta == 0:
                    delta = (hi - lo) * 0.1 * direction
                perturbed = value + delta
                perturbed = max(lo, min(hi, perturbed))
                perturbations.append(perturbed)

            sharpes: list[float] = []
            for pval in perturbations:
                test_params = {**best_params, name: pval}
                try:
                    r = backtester.run(
                        strategy=strategy,
                        pairs_data=pairs_data,
                        start_date=is_start,
                        end_date=is_end,
                        params=test_params,
                    )
                    sharpes.append(r.sharpe_ratio)
                except Exception:
                    sharpes.append(0.0)

            param_pass = all(s > threshold for s in sharpes)
            if not param_pass:
                all_pass = False
            detail[name] = {
                "base_value": value,
                "perturbations": perturbations,
                "sharpes": sharpes,
                "pass": param_pass,
            }

        return all_pass, detail
