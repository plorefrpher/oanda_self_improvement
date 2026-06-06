#!/usr/bin/env python3
"""Run Combinatorial Purged Cross-Validation on all 17 strategies.

Iterates through each strategy sequentially (CPCV paths run in parallel
internally via ProcessPoolExecutor). Updates the DB with results and
retires/demotes strategies that fail.
"""
import os
import sys
import warnings
import time

warnings.filterwarnings("ignore")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import datetime, timezone
import pandas as pd
import numpy as np

from db import init_db, get_session
from db.models import Strategy, Candle
from strategies.registry import StrategyRegistry
from analysis.purged_cv import run_cpcv

from log_setup import setup_logging, get_logger
setup_logging()
log = get_logger("cpcv_runner")


def load_pair_data(pairs: list[str]) -> dict[str, pd.DataFrame]:
    """Load all M15 candle data for given pairs."""
    session = get_session()
    result = {}
    try:
        for pair in pairs:
            candles = (session.query(Candle)
                       .filter(Candle.pair == pair, Candle.granularity == "M15")
                       .order_by(Candle.timestamp)
                       .all())
            if not candles:
                log.warning("no_candle_data", pair=pair)
                continue
            data = [{
                "timestamp": c.timestamp,
                "bid_open": c.bid_open, "bid_high": c.bid_high,
                "bid_low": c.bid_low, "bid_close": c.bid_close,
                "ask_open": c.ask_open, "ask_high": c.ask_high,
                "ask_low": c.ask_low, "ask_close": c.ask_close,
                "volume": c.volume,
            } for c in candles]
            df = pd.DataFrame(data)
            df["open"] = (df["bid_open"] + df["ask_open"]) / 2
            df["high"] = (df["bid_high"] + df["ask_high"]) / 2
            df["low"] = (df["bid_low"] + df["ask_low"]) / 2
            df["close"] = (df["bid_close"] + df["ask_close"]) / 2
            result[pair] = df
            log.info("loaded_pair", pair=pair, bars=len(df))
    finally:
        session.close()
    return result


def run_cpcv_for_strategy(strategy_name: str, pairs: list[str]) -> dict:
    """Run CPCV for a single strategy, return results dict."""
    t0 = time.time()
    log.info("cpcv_strategy_start", strategy=strategy_name, pairs=pairs)

    # Verify strategy exists in registry
    registry = StrategyRegistry()
    try:
        registry.get_strategy(strategy_name)
    except KeyError:
        log.error("strategy_not_found", name=strategy_name)
        return {"strategy": strategy_name, "error": "not_found"}

    pairs_data = load_pair_data(pairs)
    if not pairs_data:
        log.error("no_data_for_strategy", strategy=strategy_name)
        return {"strategy": strategy_name, "error": "no_data"}

    try:
        result = run_cpcv(
            strategy_name=strategy_name,
            pairs_data=pairs_data,
            n_splits=6,
            n_test_groups=2,
            purge_bars=4,
            embargo_bars=4,
        )
    except Exception as e:
        log.error("cpcv_error", strategy=strategy_name, error=str(e))
        import traceback
        traceback.print_exc()
        return {"strategy": strategy_name, "error": str(e)}

    elapsed = time.time() - t0
    summary = {
        "strategy": strategy_name,
        "n_paths": result.n_paths,
        "mean_sharpe": result.mean_sharpe,
        "std_sharpe": result.std_sharpe,
        "mean_pf": result.mean_pf,
        "prob_of_loss": result.prob_of_loss,
        "deflated_sharpe": result.deflated_sharpe,
        "elapsed_s": round(elapsed, 1),
        "total_trades": sum(result.path_trade_counts) if result.path_trade_counts else 0,
    }

    log.info("cpcv_strategy_done", **{k: round(v, 4) if isinstance(v, float) else v for k, v in summary.items()})
    return summary


def main():
    init_db()

    session = get_session()
    strategies = session.query(Strategy).filter(Strategy.lifecycle_stage != "retired").all()
    strategy_data = [{"name": s.name, "pairs": s.get_pairs(), "id": s.id} for s in strategies]
    session.close()

    log.info("cpcv_run_start", n_strategies=len(strategy_data))

    all_results = []

    for strat in strategy_data:
        result = run_cpcv_for_strategy(strat["name"], strat["pairs"])
        result["db_id"] = strat["id"]
        all_results.append(result)

    # Print summary table
    print("\n" + "=" * 110)
    print(f"{'Strategy':<30s} {'Paths':>6s} {'Mean SR':>9s} {'Std SR':>9s} {'Mean PF':>9s} {'P(Loss)':>9s} {'DSR':>9s} {'Action':>12s}")
    print("-" * 110)

    for r in all_results:
        if "error" in r:
            print(f"{r['strategy']:<30s} {'ERROR':>6s}  {r.get('error', '')}")
            continue

        # Decide action
        prob_loss = r.get("prob_of_loss", 1.0)
        dsr = r.get("deflated_sharpe", 0.0)

        if prob_loss > 0.80:
            action = "RETIRE"
        elif prob_loss >= 0.50 or dsr <= 0:
            action = "DEMOTE"
        else:
            action = "PASS"

        r["action"] = action
        print(f"{r['strategy']:<30s} {r.get('n_paths', 0):>6d} {r.get('mean_sharpe', 0):>9.4f} "
              f"{r.get('std_sharpe', 0):>9.4f} {r.get('mean_pf', 0):>9.4f} "
              f"{prob_loss:>9.4f} {dsr:>9.4f} {action:>12s}")

    print("=" * 110)

    # Update DB
    session = get_session()
    try:
        for r in all_results:
            if "error" in r:
                continue

            strat = session.query(Strategy).filter_by(name=r["strategy"]).first()
            if not strat:
                continue

            # Store CPCV metrics in backtest fields
            strat.backtest_sharpe = r.get("mean_sharpe", 0.0)
            strat.backtest_pf = r.get("mean_pf", 0.0)
            strat.updated_at = datetime.now(timezone.utc)

            action = r.get("action", "DEMOTE")

            if action == "RETIRE":
                strat.lifecycle_stage = "retired"
                strat.retired_at = datetime.now(timezone.utc)
                strat.retired_reason = (
                    f"CPCV fail: prob_of_loss={r['prob_of_loss']:.2%}, "
                    f"deflated_sharpe={r['deflated_sharpe']:.4f}"
                )
                log.info("cpcv_retired", strategy=strat.name, reason=strat.retired_reason)

            elif action == "DEMOTE":
                # Keep in backtest but don't promote
                if strat.lifecycle_stage in ("optimise", "demo_testing"):
                    strat.lifecycle_stage = "backtest"
                    log.info("cpcv_demoted", strategy=strat.name,
                             prob_loss=r["prob_of_loss"], dsr=r["deflated_sharpe"])

            elif action == "PASS":
                # Strategy passes CPCV -- promote to optimise if in backtest
                if strat.lifecycle_stage == "backtest":
                    strat.lifecycle_stage = "optimise"
                    strat.promoted_at = datetime.now(timezone.utc)
                    log.info("cpcv_promoted", strategy=strat.name, to="optimise")
                log.info("cpcv_passed", strategy=strat.name,
                         prob_loss=r["prob_of_loss"], dsr=r["deflated_sharpe"])

        session.commit()
        log.info("cpcv_db_updated")
    finally:
        session.close()

    # Final state
    session = get_session()
    print("\nFinal strategy states:")
    for s in session.query(Strategy).all():
        print(f"  {s.name:<35s} {s.lifecycle_stage}")
    session.close()


if __name__ == "__main__":
    main()
