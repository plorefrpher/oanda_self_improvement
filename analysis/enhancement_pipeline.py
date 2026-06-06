"""Seven-stage progressive enhancement pipeline for strategy research.

Stages: baseline -> param_optimize -> session_optimize -> add_confluence ->
        regime_filter -> meta_label -> walk_forward -> cpcv_validate -> (loop to param_optimize)

Each research cycle advances one strategy by one stage. All stages except
baseline operate per-pair: the stage method receives a single (pair, pair_df)
and stores per-pair results. After all pairs are processed a combined backtest
produces the overall fitness score.

Stagnant strategies are permanently retired.
"""
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import structlog
from sqlalchemy.orm import Session

from db.models import Strategy, StrategyInsight
from analysis.fitness import compute_fitness
from analysis.strategy_versioner import snapshot_version, rollback_to_version
from analysis.cache import make_cache_key, get_cached, store_cache
from analysis.code_reviewer import BacktestCodeReviewer
from analysis.result_verifier import BacktestResultVerifier

log = structlog.get_logger("enhancement_pipeline")

STAGE_ORDER = [
    "baseline",
    "param_optimize",
    "session_optimize",
    "add_confluence",
    "regime_filter",
    "meta_label",
    "walk_forward",
    "cpcv_validate",
]

RETIREMENT_STAGNANT_CYCLES = 5
RETIREMENT_FITNESS_FLOOR = 0.15
FITNESS_IMPROVEMENT_THRESHOLD = 0.01  # Minimum improvement to count as progress


class EnhancementPipeline:
    """Orchestrate progressive enhancement of a single strategy."""

    def __init__(self, session: Session, strategy_dir: Path | None = None):
        self.session = session
        self.strategy_dir = strategy_dir or Path(__file__).parent.parent / "strategies"

    def _next_stage(self, current: str) -> str:
        """Return the next enhancement stage (loops back after cpcv_validate)."""
        try:
            idx = STAGE_ORDER.index(current)
        except ValueError:
            return STAGE_ORDER[0]
        next_idx = (idx + 1) % len(STAGE_ORDER)
        # After cpcv_validate, loop back to param_optimize (skip baseline)
        if next_idx == 0:
            next_idx = 1
        return STAGE_ORDER[next_idx]

    def check_retirement(self, strat: Strategy) -> tuple[bool, str]:
        """Check if strategy should be permanently retired.

        Stagnation (Rule 1) only fires at cpcv_validate — stagnant_cycles is
        only incremented at stage 8, so this gate is implicit.
        """
        # Rule 1: Stagnation — only meaningful after cpcv_validate passes
        # (stagnant_cycles is only incremented at cpcv_validate in run_stage)
        if (strat.stagnant_cycles >= RETIREMENT_STAGNANT_CYCLES
                and strat.enhancement_stage == "cpcv_validate"):
            enhancements = strat.get_enhancements_applied()
            tried = [e.get("stage", "?") for e in enhancements[-10:]]
            return True, (
                f"Stagnant: {strat.stagnant_cycles} cpcv passes with no improvement. "
                f"Best fitness: {strat.best_ever_fitness:.3f}. "
                f"Tried: {', '.join(tried)}"
            )

        # Rule 2: Fitness floor -- only after completing the full pipeline
        if (strat.enhancement_stage == "cpcv_validate"
                and strat.fitness_score is not None
                and strat.fitness_score < RETIREMENT_FITNESS_FLOOR):
            return True, (
                f"Fitness below floor: {strat.fitness_score:.3f} < "
                f"{RETIREMENT_FITNESS_FLOOR} after full pipeline"
            )

        # Rule 3: Hopeless baseline — negative Sharpe with 100% risk of ruin
        # after at least 2 enhancement attempts (give param_optimize one chance)
        n_enhancements = len(strat.get_enhancements_applied())
        if (n_enhancements >= 2
                and strat.backtest_sharpe is not None
                and strat.backtest_sharpe < -1.0
                and strat.mc_risk_of_ruin is not None
                and strat.mc_risk_of_ruin >= 0.95):
            return True, (
                f"Hopeless baseline: Sharpe {strat.backtest_sharpe:.2f}, "
                f"Risk of Ruin {strat.mc_risk_of_ruin:.0%} after "
                f"{n_enhancements} enhancement attempts"
            )

        # Rule 4: Hopeless optimization — zero fitness despite many version bumps.
        if strat.best_ever_fitness is not None and strat.best_ever_fitness == 0.0:
            try:
                minor = int(strat.version.split(".")[1])
            except (IndexError, ValueError, AttributeError):
                minor = 0
            if minor >= 50:
                return True, (
                    f"Hopeless optimization: {minor} version bumps with "
                    f"best_ever_fitness={strat.best_ever_fitness}. "
                    f"Strategy cannot produce viable signals."
                )

        return False, ""

    def _record_fitness(
        self, strat: Strategy, new_fitness: float, cycle: int,
    ):
        """Update fitness tracking. Reset or increment stagnation."""
        old_fitness = strat.fitness_score or 0.0
        improved = new_fitness > old_fitness + FITNESS_IMPROVEMENT_THRESHOLD

        strat.fitness_score = new_fitness
        strat.append_fitness(cycle, new_fitness)

        if improved:
            strat.stagnant_cycles = 0
            if new_fitness > (strat.best_ever_fitness or 0.0):
                strat.best_ever_fitness = new_fitness
            log.info("fitness_improved", strategy=strat.name,
                     old=round(old_fitness, 4), new=round(new_fitness, 4))
        else:
            strat.stagnant_cycles = (strat.stagnant_cycles or 0) + 1
            log.info("fitness_stagnant", strategy=strat.name,
                     fitness=round(new_fitness, 4),
                     stagnant_cycles=strat.stagnant_cycles)

        strat.updated_at = datetime.now(timezone.utc)
        self.session.commit()
        return improved

    def retire_strategy(self, strat: Strategy, reason: str):
        """Permanently retire a strategy."""
        strat.lifecycle_stage = "retired"
        strat.retired_at = datetime.now(timezone.utc)
        strat.retired_reason = reason
        strat.updated_at = datetime.now(timezone.utc)
        self.session.commit()
        log.info("strategy_retired", strategy=strat.name, reason=reason)

    def _drop_pair(self, strat: Strategy, pair: str, reason: str) -> bool:
        """Drop a failing pair from the strategy instead of retiring entirely.

        Returns True if the strategy was retired (no viable pairs left).
        """
        remaining = [p for p in strat.get_pairs() if p != pair]
        log.warning("dropping_pair", strategy=strat.name, pair=pair,
                    reason=reason, remaining_pairs=len(remaining))

        strat.drop_pair(pair)

        # Delete per-pair ML model if it exists
        model_path = Path(__file__).parent.parent / "models" / f"{strat.name}_{pair}_meta.pkl"
        if model_path.exists():
            model_path.unlink()
            log.info("removed_ml_model", path=str(model_path))

        if len(remaining) < 1:
            self.retire_strategy(
                strat,
                f"All pairs dropped. Last drop: {pair} — {reason}"
            )
            return True

        self.session.commit()
        return False

    # ------------------------------------------------------------------
    # Combined backtest helper
    # ------------------------------------------------------------------

    async def _run_combined_backtest(
        self, strat: Strategy, pairs_data: dict, strategy_obj=None,
    ) -> float:
        """Run a combined backtest across all pairs and return fitness.

        If *strategy_obj* is provided it is used directly (with its current
        pair_params).  Otherwise a fresh instance is loaded from the registry.
        """
        from strategies.registry import StrategyRegistry
        from analysis.backtester import Backtester
        from analysis.performance import compute_metrics
        from analysis.monte_carlo import MonteCarloSimulator

        if strategy_obj is None:
            registry = StrategyRegistry()
            strategy_obj = registry.get_strategy(strat.name)
            if not strategy_obj:
                return 0.0
            strategy_obj.pair_params = strat.get_all_pair_parameters()

        bt = Backtester(account_balance=10000.0, risk_pct=2.0)
        result = bt.run(strategy_obj, pairs_data)

        # No trades = no signal = zero fitness
        if not result.trades:
            strat.backtest_sharpe = 0.0
            strat.backtest_sortino = 0.0
            strat.backtest_pf = 0.0
            strat.mc_prob_profit = None
            strat.mc_risk_of_ruin = None
            log.warning("combined_backtest_no_trades", strategy=strat.name)
            return 0.0

        # Compute sortino
        sortino = 0.0
        if result.trades:
            trade_dicts = [{"pnl": t.pnl, "mfe": t.mfe, "mae": t.mae}
                           for t in result.trades if t.pnl is not None]
            if trade_dicts:
                metrics = compute_metrics(trade_dicts)
                sortino = metrics.get("sortino_ratio", 0.0)

        # Monte Carlo
        mc_prob = None
        mc_ruin = None
        if result.trades and len(result.trades) >= 10:
            try:
                mc = MonteCarloSimulator()
                mc_result = mc.full_monte_carlo(
                    strategy_name=strat.name,
                    trades_pnl=[t.pnl for t in result.trades if t.pnl is not None],
                    pairs_data=pairs_data,
                    n_simulations=200,
                )
                mc_prob = mc_result.overall_prob_of_profit
                mc_ruin = mc_result.risk_of_ruin
            except Exception as e:
                log.error("mc_error", strategy=strat.name, error=str(e))

        # Update DB metrics
        strat.backtest_sharpe = result.sharpe_ratio
        strat.backtest_sortino = sortino
        strat.backtest_pf = result.profit_factor
        strat.mc_prob_profit = mc_prob
        strat.mc_risk_of_ruin = mc_ruin

        fitness = compute_fitness(
            sharpe=result.sharpe_ratio,
            sortino=sortino,
            pf=result.profit_factor,
            mc_prob_profit=mc_prob,
            mc_risk_of_ruin=mc_ruin,
        )

        # Compute per-pair metrics from the trade list
        pair_metrics = {}
        if result.trades:
            import numpy as np
            from collections import defaultdict
            pair_trades = defaultdict(list)
            for t in result.trades:
                if t.pnl is not None:
                    pair_trades[t.pair].append(t.pnl)
            for pair, pnls in pair_trades.items():
                arr = np.array(pnls)
                wins = arr[arr > 0]
                losses = arr[arr < 0]
                gross_profit = float(wins.sum()) if len(wins) else 0.0
                gross_loss = abs(float(losses.sum())) if len(losses) else 0.0
                pair_metrics[pair] = {
                    "sharpe": round(float((arr.mean() / arr.std(ddof=1)) * np.sqrt(252 * 4)) if len(arr) > 1 and arr.std(ddof=1) > 0 else 0.0, 3),
                    "pf": round(gross_profit / gross_loss if gross_loss > 0 else 0.0, 3),
                    "trades": len(pnls),
                    "pnl": round(float(arr.sum()), 2),
                    "win_rate": round(len(wins) / len(arr), 3) if len(arr) else 0.0,
                }
            strat.set_pair_metrics(pair_metrics)

        # Aggregate per-pair validation metrics into scalar columns
        if strat.get_pair_wfe_map():
            strat.backtest_wfe = strat.aggregate_pair_wfe()
        if strat.get_pair_cpcv_map():
            cpcv_agg = strat.aggregate_pair_cpcv()
            strat.cpcv_deflated_sharpe = cpcv_agg["deflated_sharpe"]
            strat.cpcv_prob_of_loss = cpcv_agg["prob_of_loss"]
            strat.cpcv_mean_sharpe = cpcv_agg["mean_sharpe"]

        log.info("combined_backtest_complete", strategy=strat.name,
                 trades=result.trade_count,
                 sharpe=round(result.sharpe_ratio, 3),
                 sortino=round(sortino, 3),
                 pf=round(result.profit_factor, 3),
                 fitness=round(fitness, 4),
                 profitable_pairs=sum(1 for m in pair_metrics.values() if m["pnl"] > 0))

        return fitness

    # ------------------------------------------------------------------
    # Per-pair fitness evaluation & dropout gates
    # ------------------------------------------------------------------

    async def _evaluate_pair_fitness(
        self, strat: Strategy, pair: str, pair_df, strategy_obj,
    ) -> float:
        """Backtest a single pair and return its fitness score."""
        from analysis.backtester import Backtester

        strategy_obj.apply_pair_params(pair)
        try:
            bt = Backtester(account_balance=10000.0, risk_pct=2.0)
            result = bt.run(strategy_obj, {pair: pair_df})
        finally:
            strategy_obj.reset_params()

        if not result.trades or result.trade_count < 5:
            return 0.0

        sortino = 0.0
        trade_dicts = [{"pnl": t.pnl, "mfe": t.mfe, "mae": t.mae}
                       for t in result.trades if t.pnl is not None]
        if trade_dicts:
            from analysis.performance import compute_metrics
            metrics = compute_metrics(trade_dicts)
            sortino = metrics.get("sortino_ratio", 0.0)

        return compute_fitness(
            sharpe=result.sharpe_ratio,
            sortino=sortino,
            pf=result.profit_factor,
        )

    def _should_drop_pair(
        self, stage: str, pair_fitness: float, strat: Strategy, pair: str,
    ) -> bool:
        """Check per-pair dropout gate for the current stage.

        Stages walk_forward and cpcv_validate have their own specialized gates
        inside their stage methods (MC RoR, CPCV PoL), so this only applies
        the fitness-based gate for stages 2-6.
        """
        from config import THRESHOLDS
        gates = THRESHOLDS.get("per_pair_gates", {}).get(stage, {})

        min_fitness = gates.get("min_fitness")
        if min_fitness is not None and pair_fitness < min_fitness:
            log.warning("pair_below_gate", strategy=strat.name, pair=pair,
                        stage=stage, fitness=round(pair_fitness, 4),
                        threshold=min_fitness)
            return True

        return False

    # ------------------------------------------------------------------
    # Per-pair stage dispatcher
    # ------------------------------------------------------------------

    async def _run_stage_for_pair(self, stage, strat, pair, pair_df, strategy_obj):
        """Dispatch to the correct per-pair stage method."""
        dispatch = {
            "param_optimize": self._stage_param_optimize,
            "session_optimize": self._stage_session_optimize,
            "add_confluence": self._stage_add_confluence,
            "regime_filter": self._stage_regime_filter,
            "meta_label": self._stage_meta_label,
            "walk_forward": self._stage_walk_forward,
            "cpcv_validate": self._stage_cpcv_validate,
        }
        handler = dispatch.get(stage)
        if handler:
            await handler(strat, pair, pair_df, strategy_obj)

    # ------------------------------------------------------------------
    # Main entry point
    # ------------------------------------------------------------------

    async def run_stage(self, strat: Strategy, cycle: int, pairs_data: dict):
        """Run the current enhancement stage for a strategy. Returns new fitness.

        Fitness is evaluated per-pair at every stage. Stagnation tracking only
        occurs at cpcv_validate (stage 8). Combined backtest runs at
        cpcv_validate for display/promotion metrics only.
        """
        import time as _time
        stage = strat.enhancement_stage or "baseline"
        log.info("stage_start", strategy=strat.name, stage=stage, cycle=cycle,
                 n_pairs=len(pairs_data))
        _stage_t0 = _time.monotonic()

        fitness_before = strat.fitness_score or 0.0
        fitness_after = fitness_before

        try:
            if stage == "baseline":
                # Baseline runs a combined backtest to establish initial metrics,
                # then also initializes per-pair fitness entries.
                fitness_after = await self._stage_baseline(strat, pairs_data)
            else:
                # Load strategy once, iterate pairs
                from strategies.registry import StrategyRegistry
                registry = StrategyRegistry()
                strategy_obj = registry.get_strategy(strat.name)
                if not strategy_obj:
                    log.error("strategy_not_found", strategy=strat.name)
                    return fitness_before

                strategy_obj.pair_params = strat.get_all_pair_parameters()

                # Run stage per pair with per-pair fitness evaluation + dropout
                prior_fitness_map = strat.get_pair_fitness_map()
                for pair, pair_df in pairs_data.items():
                    if strat.lifecycle_stage == "retired":
                        break

                    # Pre-stage skip: if the prior stage gave this pair 0 fitness
                    # (no trades at all), skip the expensive stage work — the pair
                    # is fundamentally non-viable and will be dropped by the gate.
                    prior_pf = prior_fitness_map.get(pair, {}).get("fitness", -1)
                    if prior_pf == 0.0:
                        log.info("pair_skip_zero_fitness", strategy=strat.name,
                                 pair=pair, stage=stage)
                        strat.set_pair_fitness_entry(pair, 0.0, stage)
                        if stage not in ("walk_forward", "cpcv_validate"):
                            if self._should_drop_pair(stage, 0.0, strat, pair):
                                self._drop_pair(
                                    strat, pair,
                                    f"Below {stage} gate: fitness=0.000 (skipped)")
                        continue

                    strategy_obj.apply_pair_params(pair)
                    try:
                        await self._run_stage_for_pair(stage, strat, pair, pair_df, strategy_obj)
                    except Exception as e:
                        log.error("stage_pair_error", strategy=strat.name,
                                  pair=pair, stage=stage, error=str(e))
                    finally:
                        strategy_obj.reset_params()

                    # Skip fitness eval if pair was already dropped by the stage
                    # (walk_forward/cpcv_validate have their own dropout gates)
                    if pair not in set(strat.get_pairs()):
                        continue

                    # Per-pair fitness evaluation
                    pair_fitness = await self._evaluate_pair_fitness(
                        strat, pair, pair_df, strategy_obj)
                    strat.set_pair_fitness_entry(pair, pair_fitness, stage)
                    log.info("pair_fitness_evaluated", strategy=strat.name,
                             pair=pair, stage=stage, fitness=round(pair_fitness, 4))

                    # Per-pair dropout gate (stages 2-6)
                    if stage not in ("walk_forward", "cpcv_validate"):
                        if self._should_drop_pair(stage, pair_fitness, strat, pair):
                            self._drop_pair(
                                strat, pair,
                                f"Below {stage} gate: fitness={pair_fitness:.3f}")

                # Check if all pairs were dropped
                surviving_pairs = set(strat.get_pairs())
                if not surviving_pairs or strat.lifecycle_stage == "retired":
                    strat.append_enhancement({
                        "stage": stage,
                        "cycle": cycle,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "fitness_before": round(fitness_before, 4),
                        "fitness_after": round(fitness_before, 4),
                        "kept": False,
                        "version": strat.version,
                        "retired_by_pair_drop": True,
                    })
                    self.session.commit()
                    return fitness_before

                # Aggregate per-pair fitness for display
                fitness_after = strat.aggregate_pair_fitness()

                # At cpcv_validate: run combined backtest for display/promotion
                # metrics and reset stagnation counter for next pass
                if stage == "cpcv_validate":
                    active_pairs_data = {p: df for p, df in pairs_data.items()
                                         if p in surviving_pairs}
                    strategy_obj.pair_params = strat.get_all_pair_parameters()
                    await self._run_combined_backtest(
                        strat, active_pairs_data, strategy_obj)

        except Exception as e:
            log.error("stage_error", strategy=strat.name, stage=stage, error=str(e))

        # Stagnation tracking: only at cpcv_validate
        if stage == "cpcv_validate":
            improved = self._record_fitness(strat, fitness_after, cycle)
        else:
            # Update fitness for display without touching stagnant_cycles
            strat.fitness_score = fitness_after
            strat.append_fitness(cycle, fitness_after)
            if fitness_after > (strat.best_ever_fitness or 0.0):
                strat.best_ever_fitness = fitness_after
            improved = fitness_after > fitness_before + FITNESS_IMPROVEMENT_THRESHOLD

        # Run verification agents -- block advancement on critical failures
        verification_blocked = False
        try:
            code_report = BacktestCodeReviewer(strat.name).run_all_checks()
            if code_report.overall_verdict == "FAIL":
                log.warning("code_review_failed", strategy=strat.name,
                            findings=len(code_report.findings),
                            verdict=code_report.overall_verdict)
                verification_blocked = True
            else:
                result_report = BacktestResultVerifier(strat.name, self.session).verify_all_from_db(strat)
                if result_report.overall_verdict == "FAILED":
                    log.warning("result_verification_failed", strategy=strat.name,
                                findings=len(result_report.findings),
                                verdict=result_report.overall_verdict)
                    verification_blocked = True
        except Exception as exc:
            log.debug("verification_skipped", strategy=strat.name, error=str(exc))

        # Log the enhancement
        strat.append_enhancement({
            "stage": stage,
            "cycle": cycle,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "fitness_before": round(fitness_before, 4),
            "fitness_after": round(fitness_after, 4),
            "kept": improved or fitness_after >= fitness_before,
            "version": strat.version,
            "verification_blocked": verification_blocked,
            "pair_fitness": strat.get_pair_fitness_map(),
        })

        # Advance to next stage only if verification passes
        if not verification_blocked:
            next_stage = self._next_stage(stage)
            strat.enhancement_stage = next_stage
            # Reset stagnation on pipeline loop-back (cpcv → param_optimize)
            if stage == "cpcv_validate" and next_stage == "param_optimize":
                strat.stagnant_cycles = 0
                log.info("stagnation_reset_new_pass", strategy=strat.name)
        else:
            log.warning("stage_blocked", strategy=strat.name, stage=stage,
                        reason="verification failure")
        self.session.commit()

        _stage_elapsed = round(_time.monotonic() - _stage_t0, 1)
        log.info("stage_complete", strategy=strat.name, stage=stage,
                 fitness_before=round(fitness_before, 4),
                 fitness_after=round(fitness_after, 4),
                 improved=improved, next_stage=strat.enhancement_stage,
                 elapsed_sec=_stage_elapsed)

        return fitness_after

    # ------------------------------------------------------------------
    # Individual stage implementations (per-pair signatures)
    # ------------------------------------------------------------------

    async def _stage_baseline(self, strat: Strategy, pairs_data: dict) -> float:
        """Stage 1: Baseline backtest to establish initial metrics.

        Runs a combined backtest for display metrics, then evaluates each pair
        individually to initialize per-pair fitness tracking.
        """
        snapshot_version(self.session, strat.name, "minor",
                        "Before baseline backtest", self.strategy_dir)

        # Combined backtest sets scalar display columns (sharpe, pf, etc.)
        await self._run_combined_backtest(strat, pairs_data)

        # Initialize per-pair fitness from individual pair backtests
        from strategies.registry import StrategyRegistry
        registry = StrategyRegistry()
        strategy_obj = registry.get_strategy(strat.name)
        if strategy_obj:
            strategy_obj.pair_params = strat.get_all_pair_parameters()
            for pair, pair_df in pairs_data.items():
                pair_fitness = await self._evaluate_pair_fitness(
                    strat, pair, pair_df, strategy_obj)
                strat.set_pair_fitness_entry(pair, pair_fitness, "baseline")
                log.info("baseline_pair_fitness", strategy=strat.name,
                         pair=pair, fitness=round(pair_fitness, 4))

        fitness = strat.aggregate_pair_fitness()

        log.info("baseline_complete", strategy=strat.name,
                 sharpe=round(strat.backtest_sharpe or 0, 3),
                 sortino=round(strat.backtest_sortino or 0, 3),
                 pf=round(strat.backtest_pf or 0, 3),
                 aggregate_pair_fitness=round(fitness, 4))

        return fitness

    async def _stage_param_optimize(self, strat: Strategy, pair: str,
                                     pair_df, strategy_obj) -> None:
        """Stage 2: Per-pair parameter optimization.

        Optimizes parameters independently for a single pair, storing results
        in strat.pair_parameters via set_pair_parameters.
        """
        from analysis.parameter_explorer import ParameterExplorer
        from analysis.backtester import Backtester

        snapshot_version(self.session, strat.name, "minor",
                        f"Before per-pair param optimization ({pair})", self.strategy_dir)

        explorer = ParameterExplorer()
        current_pair_params = strat.get_pair_parameters(pair)

        try:
            results = explorer.explore(
                strategy_name=strat.name,
                pairs_data={pair: pair_df},
                n_variations=10,
                best_params=current_pair_params,
                min_trades=10,
            )

            if results:
                top = results[0]
                # Only keep pair-specific params if they beat current
                bt_default = Backtester(account_balance=10000.0, risk_pct=2.0)
                from strategies.registry import StrategyRegistry
                default_strategy = StrategyRegistry().get_strategy(strat.name)
                if default_strategy:
                    default_strategy.apply_pair_params(pair)
                    default_result = bt_default.run(default_strategy, {pair: pair_df})
                    default_strategy.reset_params()

                    default_fitness = compute_fitness(
                        sharpe=default_result.sharpe_ratio,
                        pf=default_result.profit_factor,
                    )
                    optimized_fitness = compute_fitness(
                        sharpe=top.get("sharpe_ratio", 0),
                        pf=top.get("profit_factor", 0),
                    )

                    if optimized_fitness > default_fitness + FITNESS_IMPROVEMENT_THRESHOLD:
                        strat.set_pair_parameters(pair, top["params"])
                        log.info("pair_param_improved", strategy=strat.name,
                                 pair=pair, fitness=round(optimized_fitness, 4),
                                 default_fitness=round(default_fitness, 4))

        except Exception as e:
            log.error("pair_param_error", strategy=strat.name,
                      pair=pair, error=str(e))

    async def _stage_session_optimize(self, strat: Strategy, pair: str,
                                       pair_df, strategy_obj) -> None:
        """Stage 3: Test session windows for a single pair."""
        from analysis.backtester import Backtester

        SESSION_WINDOWS = {
            "london_only": [(7, 16)],
            "ny_only": [(12, 21)],
            "overlap_only": [(12, 16)],
            "asian_only": [(0, 9)],
            "full_day": [(0, 24)],
            "london_ny": [(7, 16), (12, 21)],
        }

        snapshot_version(self.session, strat.name, "patch",
                        f"Before session optimization ({pair})", self.strategy_dir)

        pair_best_session = None
        pair_best_fitness = 0.0

        for session_name, hours in SESSION_WINDOWS.items():
            try:
                # Temporarily override session hours
                original_hours = strategy_obj.session_hours
                strategy_obj.session_hours = hours

                bt = Backtester(account_balance=10000.0, risk_pct=2.0)
                result = bt.run(strategy_obj, {pair: pair_df})

                strategy_obj.session_hours = original_hours

                if result.trade_count >= 15:
                    fitness = compute_fitness(
                        sharpe=result.sharpe_ratio,
                        sortino=0.0,
                        pf=result.profit_factor,
                    )
                    if fitness > pair_best_fitness:
                        pair_best_fitness = fitness
                        pair_best_session = session_name

            except Exception as e:
                log.error("session_test_error", strategy=strat.name,
                          pair=pair, session=session_name, error=str(e))

        if pair_best_session:
            # Store per-pair session in strat.best_session as JSON {pair: session}
            current_sessions = strat.get_best_session()
            current_sessions[pair] = pair_best_session
            strat.best_session = current_sessions
            log.info("session_optimized", strategy=strat.name, pair=pair,
                     session=pair_best_session, fitness=round(pair_best_fitness, 4))

    async def _stage_add_confluence(self, strat: Strategy, pair: str,
                                     pair_df, strategy_obj) -> None:
        """Stage 4: Add confluence indicators for a single pair."""
        # Query strategy insights for top indicators on this pair
        top_indicators = (
            self.session.query(StrategyInsight)
            .filter(
                StrategyInsight.pair == pair,
                StrategyInsight.avg_fitness_contribution > 0.1,
            )
            .order_by(StrategyInsight.avg_fitness_contribution.desc())
            .limit(5)
            .all()
        )

        if not top_indicators:
            log.info("add_confluence_skip", strategy=strat.name, pair=pair,
                     reason="no insights available yet")
            return

        existing = set(strategy_obj.required_indicators())
        candidates = [
            ins for ins in top_indicators
            if ins.indicator.upper() not in {i.upper() for i in existing}
        ]

        if not candidates:
            log.info("add_confluence_skip", strategy=strat.name, pair=pair,
                     reason="already uses top indicators")
            return

        # Snapshot before code modification
        snapshot_version(self.session, strat.name, "major",
                        f"Before adding confluence: {candidates[0].indicator} ({pair})",
                        self.strategy_dir)

        # Test overlay indicators from the backtester
        from analysis.backtester import Backtester
        best_fitness = strat.fitness_score or 0.0
        best_overlay = None

        overlay_configs = [
            ("adx_filter", {"adx_filter_threshold": 25}),
            ("volume_filter", {"volume_filter": True}),
            ("bb_filter", {"bb_filter": True}),
        ]

        for overlay_name, overlay_kwargs in overlay_configs:
            try:
                bt = Backtester(account_balance=10000.0, risk_pct=2.0)
                result = bt.run(strategy_obj, {pair: pair_df}, params=overlay_kwargs)
                if result.trade_count >= 15:
                    fitness = compute_fitness(
                        sharpe=result.sharpe_ratio,
                        pf=result.profit_factor,
                    )
                    if fitness > best_fitness + FITNESS_IMPROVEMENT_THRESHOLD:
                        best_fitness = fitness
                        best_overlay = overlay_name
                        log.info("confluence_improved", strategy=strat.name,
                                 pair=pair, overlay=overlay_name,
                                 fitness=round(fitness, 4))
            except Exception as e:
                log.error("confluence_test_error", strategy=strat.name,
                          pair=pair, overlay=overlay_name, error=str(e))

        # Store per-pair overlay config
        if best_overlay:
            current_overlays = dict(strat.overlay_results) if strat.overlay_results else {}
            if "confluence" not in current_overlays:
                current_overlays["confluence"] = {}
            current_overlays["confluence"][pair] = best_overlay
            strat.overlay_results = current_overlays
            log.info("confluence_stored", strategy=strat.name, pair=pair,
                     overlay=best_overlay)
        else:
            # No improvement -- rollback snapshot
            rollback_to_version(self.session, strat.name, strat.version,
                              self.strategy_dir)

    async def _stage_regime_filter(self, strat: Strategy, pair: str,
                                    pair_df, strategy_obj) -> None:
        """Stage 5: Test regime filtering and HTF bias for a single pair."""
        from analysis.backtester import Backtester

        snapshot_version(self.session, strat.name, "patch",
                        f"Before regime filter testing ({pair})", self.strategy_dir)

        best_fitness = strat.fitness_score or 0.0
        best_overlay = "raw"

        overlay_configs = [
            ("regime", {"enforce_regime_filter": True, "enable_htf_bias": False}),
            ("htf_bias", {"enforce_regime_filter": False, "enable_htf_bias": True}),
            ("regime+htf", {"enforce_regime_filter": True, "enable_htf_bias": True}),
        ]

        for overlay_name, overlay_kwargs in overlay_configs:
            try:
                bt = Backtester(account_balance=10000.0, risk_pct=2.0)
                result = bt.run(strategy_obj, {pair: pair_df}, **overlay_kwargs)
                if result.trade_count >= 15:
                    fitness = compute_fitness(
                        sharpe=result.sharpe_ratio,
                        pf=result.profit_factor,
                    )
                    if fitness > best_fitness + FITNESS_IMPROVEMENT_THRESHOLD:
                        best_fitness = fitness
                        best_overlay = overlay_name
                        log.info("regime_improved", strategy=strat.name,
                                 pair=pair, overlay=overlay_name,
                                 fitness=round(fitness, 4))
            except Exception as e:
                log.error("regime_test_error", strategy=strat.name,
                          pair=pair, overlay=overlay_name, error=str(e))

        # Store per-pair overlay result
        current_overlays = dict(strat.overlay_results) if strat.overlay_results else {}
        if "regime" not in current_overlays:
            current_overlays["regime"] = {}
        current_overlays["regime"][pair] = best_overlay
        strat.overlay_results = current_overlays

        if best_overlay != "raw":
            strat.best_overlay = best_overlay
            log.info("regime_stored", strategy=strat.name, pair=pair,
                     overlay=best_overlay)

    async def _stage_meta_label(self, strat: Strategy, pair: str,
                                 pair_df, strategy_obj) -> None:
        """Stage 6: Train and test meta-labeler ML signal filter for a single pair."""
        from analysis.backtester import Backtester
        from analysis.meta_labeler import MetaLabeler
        from analysis.feature_builder import build_features
        from analysis.triple_barrier import label_signals

        bt = Backtester(account_balance=10000.0, risk_pct=2.0)

        try:
            df_prep = bt._prepare_df(pair_df, pair, None, None)
            if len(df_prep) < 200:
                log.info("meta_label_skip", strategy=strat.name, pair=pair,
                         reason="insufficient data", rows=len(df_prep))
                return

            df_prep = strategy_obj.calculate_indicators(df_prep)

            # Find signal bars
            signal_bars = []
            for i in range(50, len(df_prep)):
                sig = strategy_obj.generate_signal(df_prep.iloc[:i+1], pair)
                if sig and sig.is_actionable:
                    signal_bars.append(i)
                if len(signal_bars) >= 200:
                    break

            if len(signal_bars) < 30:
                log.info("meta_label_skip", strategy=strat.name, pair=pair,
                         reason="insufficient signals", signals=len(signal_bars))
                return

            features = build_features(df_prep, signal_bars)
            tp_mult = strategy_obj.param("atr_tp_mult") if hasattr(strategy_obj, "param") else 2.0
            sl_mult = strategy_obj.param("atr_sl_mult") if hasattr(strategy_obj, "param") else 1.5
            labels = label_signals(df_prep, signal_bars,
                                  tp_atr_mult=tp_mult, sl_atr_mult=sl_mult)

            if len(features) < 30 or len(labels) < 30:
                log.info("meta_label_skip", strategy=strat.name, pair=pair,
                         reason="insufficient features/labels",
                         features=len(features), labels=len(labels))
                return

            # Train/test split
            split = int(len(features) * 0.7)
            ml = MetaLabeler()
            ml.train(features.iloc[:split], labels[:split])

            # Test with different thresholds
            best_threshold = None
            best_ml_fitness = strat.fitness_score or 0.0

            for threshold in [0.50, 0.55, 0.60, 0.65]:
                bt_meta = Backtester(account_balance=10000.0, risk_pct=2.0)
                meta_result = bt_meta.run(
                    strategy_obj, {pair: pair_df},
                    meta_labeler=ml, meta_threshold=threshold,
                )
                if meta_result.trade_count >= 10:
                    fitness = compute_fitness(
                        sharpe=meta_result.sharpe_ratio,
                        pf=meta_result.profit_factor,
                    )
                    if fitness > best_ml_fitness + FITNESS_IMPROVEMENT_THRESHOLD:
                        best_ml_fitness = fitness
                        best_threshold = threshold

            if best_threshold is not None:
                # Persist per-pair model
                models_dir = Path(__file__).parent.parent / "models"
                models_dir.mkdir(exist_ok=True)
                model_path = models_dir / f"{strat.name}_{pair}_meta.pkl"
                ml.save(str(model_path))
                strat.ml_model_path = str(model_path)
                strat.ml_threshold = best_threshold
                strat.meta_labeling_sharpe = best_ml_fitness
                log.info("meta_label_improved", strategy=strat.name,
                         pair=pair, threshold=best_threshold,
                         fitness=round(best_ml_fitness, 4))

        except Exception as e:
            log.error("meta_label_error", strategy=strat.name,
                      pair=pair, error=str(e))

    async def _stage_walk_forward(self, strat: Strategy, pair: str,
                                   pair_df, strategy_obj) -> None:
        """Stage 7: Walk-forward validation and Monte Carlo for a single pair."""
        from analysis.walk_forward import WalkForwardOptimiser
        from analysis.monte_carlo import MonteCarloSimulator
        from analysis.backtester import Backtester

        # Walk-forward validation on single pair — store per-pair
        try:
            wfo = WalkForwardOptimiser()
            wfo_result = wfo.run(
                strategy=strategy_obj,
                pairs_data={pair: pair_df},
                is_weeks=5,
                oos_weeks=1,
                n_trials=15,
            )
            strat.set_pair_wfe_entry(pair, wfo_result.overall_wfe)
            log.info("wfo_complete", strategy=strat.name, pair=pair,
                     wfe=round(wfo_result.overall_wfe, 3))
        except Exception as e:
            log.error("wfo_error", strategy=strat.name, pair=pair, error=str(e))

        # Monte Carlo on single pair — store per-pair, drop pair on failure
        bt = Backtester(account_balance=10000.0, risk_pct=2.0)
        result = bt.run(strategy_obj, {pair: pair_df})

        if result.trades and len(result.trades) >= 10:
            try:
                mc = MonteCarloSimulator()
                mc_result = mc.full_monte_carlo(
                    strategy_name=strat.name,
                    trades_pnl=[t.pnl for t in result.trades if t.pnl is not None],
                    pairs_data={pair: pair_df},
                    n_simulations=200,
                )
                strat.set_pair_mc_entry(pair, {
                    "prob_profit": round(mc_result.overall_prob_of_profit, 4),
                    "risk_of_ruin": round(mc_result.risk_of_ruin, 4),
                    "mean_sharpe": round(mc_result.resample_mean_sharpe, 4),
                })

                # Risk gate: drop this pair if risk of ruin too high
                if mc_result.risk_of_ruin > 0.30:
                    self._drop_pair(
                        strat, pair,
                        f"MC Risk of Ruin too high: {mc_result.risk_of_ruin:.1%}"
                    )
                    return

                log.info("mc_complete", strategy=strat.name, pair=pair,
                         prob_profit=round(mc_result.overall_prob_of_profit, 3),
                         risk_of_ruin=round(mc_result.risk_of_ruin, 3))

            except Exception as e:
                log.error("mc_error", strategy=strat.name, pair=pair, error=str(e))

    async def _stage_cpcv_validate(self, strat: Strategy, pair: str,
                                    pair_df, strategy_obj) -> None:
        """Stage 8: Combinatorial Purged Cross-Validation for a single pair."""
        from analysis.purged_cv import run_cpcv
        from config import THRESHOLDS

        cpcv_gates = THRESHOLDS.get("promotion_gates", {}).get("optimise_to_demo", {})
        max_prob_loss = cpcv_gates.get("max_cpcv_prob_of_loss", 0.50)
        min_deflated_sharpe = cpcv_gates.get("min_cpcv_deflated_sharpe", 0.0)

        try:
            result = run_cpcv(
                strategy_name=strat.name,
                pairs_data={pair: pair_df},
                n_splits=4,
                n_test_groups=2,
                use_meta_labeling=strat.ml_model_path is not None,
            )

            strat.set_pair_cpcv_entry(pair, {
                "deflated_sharpe": round(result.deflated_sharpe, 4),
                "prob_of_loss": round(result.prob_of_loss, 4),
                "mean_sharpe": round(result.mean_sharpe, 4),
            })

            log.info("cpcv_validate_complete", strategy=strat.name, pair=pair,
                     deflated_sharpe=round(result.deflated_sharpe, 3),
                     prob_of_loss=round(result.prob_of_loss, 3),
                     mean_sharpe=round(result.mean_sharpe, 3),
                     n_paths=result.n_paths)

            # Risk gate: drop this pair if too many losing paths
            if result.prob_of_loss > 0.70:
                self._drop_pair(
                    strat, pair,
                    f"CPCV: {result.prob_of_loss:.0%} of paths unprofitable "
                    f"(deflated Sharpe {result.deflated_sharpe:.3f})"
                )
                return

            # Warn but don't drop if borderline
            if result.prob_of_loss > max_prob_loss or result.deflated_sharpe < min_deflated_sharpe:
                log.warning("cpcv_below_threshold", strategy=strat.name, pair=pair,
                            prob_of_loss=round(result.prob_of_loss, 3),
                            deflated_sharpe=round(result.deflated_sharpe, 3))

        except Exception as e:
            log.error("cpcv_error", strategy=strat.name, pair=pair, error=str(e))

    # ------------------------------------------------------------------
    # Cross-strategy learning
    # ------------------------------------------------------------------

    def update_strategy_insights(self, strat: Strategy, fitness: float):
        """Update cross-strategy learning table."""
        from strategies.registry import StrategyRegistry
        registry = StrategyRegistry()
        strategy_obj = registry.get_strategy(strat.name)
        if not strategy_obj:
            return

        indicators = strategy_obj.required_indicators()
        pairs = strat.get_pairs() or []

        for pair in pairs:
            for indicator in indicators:
                existing = (
                    self.session.query(StrategyInsight)
                    .filter_by(pair=pair, indicator=indicator,
                              strategy_family=strat.family)
                    .first()
                )
                if existing:
                    # Running average
                    n = existing.sample_count
                    existing.avg_fitness_contribution = (
                        (existing.avg_fitness_contribution * n + fitness) / (n + 1)
                    )
                    existing.sample_count = n + 1
                    existing.updated_at = datetime.now(timezone.utc)
                else:
                    self.session.add(StrategyInsight(
                        pair=pair,
                        indicator=indicator,
                        strategy_family=strat.family,
                        avg_fitness_contribution=fitness,
                        sample_count=1,
                    ))
        self.session.commit()
