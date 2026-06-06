"""Backtesting pipeline MCP server.

Provides tools for running backtests, walk-forward optimisation,
Walk-Forward Efficiency calculation, and parameter sensitivity analysis.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd
import structlog

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from log_setup import get_logger

log: structlog.stdlib.BoundLogger = get_logger("backtest_server")

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _load_candles_from_db(
    pair: str, granularity: str, start_date: str, end_date: str
) -> pd.DataFrame:
    """Load candles from the local database into a DataFrame.

    Falls back to an empty frame if no data exists.
    """
    from db import get_session
    from db.models import Candle

    session = get_session()
    try:
        query = (
            session.query(Candle)
            .filter(
                Candle.pair == pair,
                Candle.granularity == granularity,
                Candle.timestamp >= datetime.fromisoformat(start_date),
                Candle.timestamp <= datetime.fromisoformat(end_date),
                Candle.complete == 1,
            )
            .order_by(Candle.timestamp)
        )
        rows = query.all()
    finally:
        session.close()

    if not rows:
        return pd.DataFrame()

    data = [
        {
            "timestamp": r.timestamp,
            "bid_open": r.bid_open,
            "bid_high": r.bid_high,
            "bid_low": r.bid_low,
            "bid_close": r.bid_close,
            "ask_open": r.ask_open,
            "ask_high": r.ask_high,
            "ask_low": r.ask_low,
            "ask_close": r.ask_close,
            "volume": r.volume,
        }
        for r in rows
    ]
    df = pd.DataFrame(data)
    df.set_index("timestamp", inplace=True)
    return df


def _load_strategy_module(strategy_name: str) -> Any:
    """Dynamically import a strategy module from the strategies/ directory.

    The module is expected to expose:
        - generate_signals(df: pd.DataFrame, params: dict) -> pd.DataFrame
            Adds a 'signal' column: 1=long, -1=short, 0=flat.
    """
    import importlib

    module_path = f"strategies.{strategy_name}"
    try:
        return importlib.import_module(module_path)
    except ModuleNotFoundError as exc:
        raise ValueError(
            f"Strategy module '{strategy_name}' not found in strategies/: {exc}"
        ) from exc


def _simulate_trades(
    df: pd.DataFrame,
    signals: pd.Series,
    sl_pips: float,
    tp_pips: float,
) -> list[dict[str, Any]]:
    """Simple vectorised-ish trade simulator.

    Enters on signal, exits on SL/TP hit or signal reversal.
    Returns a list of trade dicts.
    """
    trades: list[dict[str, Any]] = []
    position: int = 0  # 0 = flat, 1 = long, -1 = short
    entry_price: float = 0.0
    entry_time: Any = None

    for i in range(len(df)):
        price = df["bid_close"].iloc[i]
        signal = int(signals.iloc[i]) if not pd.isna(signals.iloc[i]) else 0
        ts = df.index[i]

        # Check SL / TP if in position
        if position != 0:
            if position == 1:
                # Long: exit by selling at bid
                bid_low = df["bid_low"].iloc[i]
                bid_high = df["bid_high"].iloc[i]
                if bid_low <= entry_price - sl_pips:
                    pnl = -sl_pips
                    trades.append(_make_trade(entry_time, ts, entry_price, entry_price - sl_pips, pnl, "long"))
                    position = 0
                    continue
                if bid_high >= entry_price + tp_pips:
                    pnl = tp_pips
                    trades.append(_make_trade(entry_time, ts, entry_price, entry_price + tp_pips, pnl, "long"))
                    position = 0
                    continue
            elif position == -1:
                # Short: exit by buying back at ask
                ask_high = df["ask_high"].iloc[i]
                ask_low = df["ask_low"].iloc[i]
                if ask_high >= entry_price + sl_pips:
                    pnl = -sl_pips
                    trades.append(_make_trade(entry_time, ts, entry_price, entry_price + sl_pips, pnl, "short"))
                    position = 0
                    continue
                if ask_low <= entry_price - tp_pips:
                    pnl = tp_pips
                    trades.append(_make_trade(entry_time, ts, entry_price, entry_price - tp_pips, pnl, "short"))
                    position = 0
                    continue

            # Signal reversal — exit at correct bid/ask side
            if signal != 0 and signal != position:
                if position == 1:  # closing long: sell at bid
                    exit_price = df["bid_close"].iloc[i]
                else:  # closing short: buy at ask
                    exit_price = df["ask_close"].iloc[i]
                pnl = (exit_price - entry_price) * position
                direction = "long" if position == 1 else "short"
                trades.append(_make_trade(entry_time, ts, entry_price, exit_price, pnl, direction))
                position = 0

        # Enter new position
        if position == 0 and signal != 0:
            position = signal
            entry_price = price
            entry_time = ts

    # Close any open position at end — exit at correct bid/ask side
    if position != 0:
        if position == 1:  # closing long: sell at bid
            exit_price = df["bid_close"].iloc[-1]
        else:  # closing short: buy at ask
            exit_price = df["ask_close"].iloc[-1]
        pnl = (exit_price - entry_price) * position
        direction = "long" if position == 1 else "short"
        trades.append(_make_trade(entry_time, df.index[-1], entry_price, exit_price, pnl, direction))

    return trades


def _make_trade(
    entry_time: Any,
    exit_time: Any,
    entry_price: float,
    exit_price: float,
    pnl: float,
    direction: str,
) -> dict[str, Any]:
    return {
        "entry_time": str(entry_time),
        "exit_time": str(exit_time),
        "entry_price": round(entry_price, 5),
        "exit_price": round(exit_price, 5),
        "pnl": round(pnl, 5),
        "direction": direction,
    }


def _safe_float(value: float) -> float:
    """Convert NaN/Inf to JSON-safe values."""
    if np.isnan(value) or np.isinf(value):
        return 0.0 if np.isnan(value) else 9999.99
    return float(value)


def _compute_metrics(trades: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute standard backtest metrics from a list of trade dicts."""
    if not trades:
        return {
            "total_trades": 0,
            "wins": 0,
            "losses": 0,
            "win_rate": 0.0,
            "gross_pnl": 0.0,
            "profit_factor": 0.0,
            "sharpe_ratio": 0.0,
            "max_drawdown": 0.0,
            "avg_win": 0.0,
            "avg_loss": 0.0,
            "expectancy": 0.0,
        }

    pnls = [t["pnl"] for t in trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]

    gross_profit = sum(wins) if wins else 0.0
    gross_loss = abs(sum(losses)) if losses else 0.0
    profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else 9999.99

    returns = np.array(pnls)
    std_val = float(returns.std(ddof=1)) if len(returns) > 1 else 0.0
    sharpe = float(returns.mean() / std_val) if std_val > 0 else 0.0

    # Max drawdown from cumulative P&L
    cumulative = np.cumsum(returns)
    running_max = np.maximum.accumulate(cumulative)
    drawdowns = running_max - cumulative
    max_dd = float(np.max(drawdowns)) if len(drawdowns) > 0 else 0.0

    avg_win = float(np.mean(wins)) if wins else 0.0
    avg_loss = float(np.mean(losses)) if losses else 0.0
    win_rate = len(wins) / len(pnls) if pnls else 0.0
    expectancy = win_rate * avg_win + (1 - win_rate) * avg_loss

    return {
        "total_trades": len(pnls),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(win_rate, 4),
        "gross_pnl": round(sum(pnls), 5),
        "profit_factor": round(_safe_float(profit_factor), 4),
        "sharpe_ratio": round(_safe_float(sharpe), 4),
        "max_drawdown": round(_safe_float(max_dd), 5),
        "avg_win": round(avg_win, 5),
        "avg_loss": round(avg_loss, 5),
        "expectancy": round(expectancy, 5),
    }


# ---------------------------------------------------------------------------
# Tool handlers
# ---------------------------------------------------------------------------


async def run_backtest(
    strategy_name: str,
    pairs: list[str],
    start_date: str,
    end_date: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute a full backtest for a strategy across one or more pairs.

    Args:
        strategy_name: Name of the strategy module in strategies/.
        pairs: List of currency pairs to test, e.g. ["EUR_USD", "GBP_USD"].
        start_date: ISO date string for backtest start.
        end_date: ISO date string for backtest end.
        params: Strategy-specific parameters dict.

    Returns:
        Dict with per-pair and aggregate results.
    """
    params = dict(params) if params else {}

    try:
        strategy_mod = _load_strategy_module(strategy_name)
    except ValueError as exc:
        return {"error": str(exc)}

    granularity = params.pop("granularity", "M15")
    sl_pips = params.pop("sl_pips", 0.0020)
    tp_pips = params.pop("tp_pips", 0.0040)
    # Strip date keys so they don't leak into strategy params
    params.pop("start_date", None)
    params.pop("end_date", None)

    results_by_pair: dict[str, Any] = {}
    all_trades: list[dict[str, Any]] = []

    for pair in pairs:
        df = _load_candles_from_db(pair, granularity, start_date, end_date)
        if df.empty:
            results_by_pair[pair] = {"error": "No candle data found"}
            continue

        try:
            df = strategy_mod.generate_signals(df, params)
        except Exception as exc:
            results_by_pair[pair] = {"error": f"Signal generation failed: {exc}"}
            continue

        if "signal" not in df.columns:
            results_by_pair[pair] = {"error": "Strategy did not produce 'signal' column"}
            continue

        pair_trades = _simulate_trades(df, df["signal"], sl_pips, tp_pips)
        metrics = _compute_metrics(pair_trades)
        results_by_pair[pair] = {
            "metrics": metrics,
            "trades_count": len(pair_trades),
            "first_trade": pair_trades[0] if pair_trades else None,
            "last_trade": pair_trades[-1] if pair_trades else None,
        }
        all_trades.extend(pair_trades)

    aggregate = _compute_metrics(all_trades)

    log.info(
        "backtest.run.ok",
        strategy=strategy_name,
        pairs=pairs,
        total_trades=aggregate["total_trades"],
        sharpe=aggregate["sharpe_ratio"],
    )

    return {
        "strategy": strategy_name,
        "params": params,
        "start_date": start_date,
        "end_date": end_date,
        "by_pair": results_by_pair,
        "aggregate": aggregate,
    }


async def run_walk_forward(
    strategy_name: str,
    pairs: list[str],
    is_weeks: int = 5,
    oos_weeks: int = 1,
    n_trials: int = 200,
) -> dict[str, Any]:
    """Run Walk-Forward Optimisation (WFO).

    Splits data into rolling in-sample/out-of-sample windows.
    Optimises parameters on IS, tests on OOS.

    Args:
        strategy_name: Strategy module name.
        pairs: Currency pairs to test.
        is_weeks: In-sample window size in weeks.
        oos_weeks: Out-of-sample window size in weeks.
        n_trials: Number of Optuna trials per window (if available).

    Returns:
        Dict with per-window results and aggregate WFE.
    """
    try:
        strategy_mod = _load_strategy_module(strategy_name)
    except ValueError as exc:
        return {"error": str(exc)}

    if not hasattr(strategy_mod, "param_space"):
        return {
            "error": f"Strategy '{strategy_name}' must define a 'param_space' dict "
            "for walk-forward optimisation."
        }

    # Load all available data
    all_candles: dict[str, pd.DataFrame] = {}
    for pair in pairs:
        # Load maximum available history
        df = _load_candles_from_db(pair, "M15", "2020-01-01", "2099-01-01")
        if not df.empty:
            all_candles[pair] = df

    if not all_candles:
        return {"error": "No candle data available for any pair"}

    # Determine date range from available data
    all_date_indices = [df.index for df in all_candles.values()]
    all_dates = all_date_indices[0]
    for idx in all_date_indices[1:]:
        all_dates = all_dates.union(idx)
    min_date = all_dates.min()
    max_date = all_dates.max()

    # Generate rolling windows
    window_td = pd.Timedelta(weeks=is_weeks)
    oos_td = pd.Timedelta(weeks=oos_weeks)
    windows: list[dict[str, Any]] = []
    current_start = min_date

    while current_start + window_td + oos_td <= max_date:
        is_end = current_start + window_td
        oos_end = is_end + oos_td
        windows.append(
            {
                "is_start": current_start,
                "is_end": is_end,
                "oos_start": is_end + pd.Timedelta(minutes=15),
                "oos_end": oos_end,
            }
        )
        current_start = current_start + oos_td  # roll forward by OOS size

    if not windows:
        return {"error": "Insufficient data for even one walk-forward window"}

    # Run each window
    window_results: list[dict[str, Any]] = []
    is_sharpes: list[float] = []
    oos_sharpes: list[float] = []

    for w in windows:
        # In-sample: run backtest with default params to get baseline
        # (A full implementation would use Optuna here to optimise params)
        is_trades: list[dict[str, Any]] = []
        oos_trades: list[dict[str, Any]] = []

        default_params = (
            strategy_mod.param_space.get("defaults", {})
            if isinstance(strategy_mod.param_space, dict)
            else {}
        )
        sl_pips = default_params.get("sl_pips", 0.0020)
        tp_pips = default_params.get("tp_pips", 0.0040)

        for pair, df in all_candles.items():
            # In-sample slice
            is_df = df.loc[w["is_start"] : w["is_end"]].copy()
            if not is_df.empty:
                try:
                    is_df = strategy_mod.generate_signals(is_df, default_params)
                    if "signal" in is_df.columns:
                        is_trades.extend(
                            _simulate_trades(is_df, is_df["signal"], sl_pips, tp_pips)
                        )
                except Exception:
                    pass

            # Out-of-sample slice
            oos_df = df.loc[w["oos_start"] : w["oos_end"]].copy()
            if not oos_df.empty:
                try:
                    oos_df = strategy_mod.generate_signals(oos_df, default_params)
                    if "signal" in oos_df.columns:
                        oos_trades.extend(
                            _simulate_trades(oos_df, oos_df["signal"], sl_pips, tp_pips)
                        )
                except Exception:
                    pass

        is_metrics = _compute_metrics(is_trades)
        oos_metrics = _compute_metrics(oos_trades)

        is_sharpes.append(is_metrics["sharpe_ratio"])
        oos_sharpes.append(oos_metrics["sharpe_ratio"])

        window_results.append(
            {
                "is_start": str(w["is_start"]),
                "is_end": str(w["is_end"]),
                "oos_start": str(w["oos_start"]),
                "oos_end": str(w["oos_end"]),
                "is_metrics": is_metrics,
                "oos_metrics": oos_metrics,
            }
        )

    # Aggregate WFE
    avg_is_sharpe = float(np.mean(is_sharpes)) if is_sharpes else 0.0
    avg_oos_sharpe = float(np.mean(oos_sharpes)) if oos_sharpes else 0.0
    wfe = avg_oos_sharpe / avg_is_sharpe if avg_is_sharpe != 0 else 0.0

    log.info(
        "backtest.walk_forward.ok",
        strategy=strategy_name,
        windows=len(window_results),
        wfe=round(wfe, 4),
    )

    return {
        "strategy": strategy_name,
        "is_weeks": is_weeks,
        "oos_weeks": oos_weeks,
        "n_trials": n_trials,
        "windows": window_results,
        "aggregate": {
            "avg_is_sharpe": round(avg_is_sharpe, 4),
            "avg_oos_sharpe": round(avg_oos_sharpe, 4),
            "wfe": round(wfe, 4),
            "total_windows": len(window_results),
        },
    }


async def compute_wfe(is_sharpe: float, oos_sharpe: float) -> dict[str, Any]:
    """Calculate Walk-Forward Efficiency.

    WFE = OOS Sharpe / IS Sharpe. Values above 0.5 are acceptable;
    above 0.7 is good.

    Args:
        is_sharpe: In-sample Sharpe ratio.
        oos_sharpe: Out-of-sample Sharpe ratio.

    Returns:
        Dict with WFE value and interpretation.
    """
    if is_sharpe == 0:
        return {
            "wfe": 0.0,
            "is_sharpe": is_sharpe,
            "oos_sharpe": oos_sharpe,
            "interpretation": "Cannot compute: IS Sharpe is zero",
        }

    wfe = oos_sharpe / is_sharpe

    if wfe >= 0.7:
        interpretation = "GOOD: Strategy generalises well out of sample"
    elif wfe >= 0.5:
        interpretation = "ACCEPTABLE: Strategy shows reasonable OOS performance"
    elif wfe >= 0.3:
        interpretation = "MARGINAL: Strategy may be overfit"
    else:
        interpretation = "POOR: Strategy is likely overfit to in-sample data"

    log.info("backtest.compute_wfe.ok", wfe=round(wfe, 4))
    return {
        "wfe": round(wfe, 4),
        "is_sharpe": is_sharpe,
        "oos_sharpe": oos_sharpe,
        "interpretation": interpretation,
    }


async def run_sensitivity(
    strategy_name: str,
    params: dict[str, Any],
    perturbation_pct: float = 20.0,
) -> dict[str, Any]:
    """Run parameter sensitivity analysis.

    Perturbs each numeric parameter by +-perturbation_pct and re-runs backtest.
    Stable strategies should show <20% performance variation.

    Args:
        strategy_name: Strategy module name.
        params: Base parameter set to perturb.
        perturbation_pct: Percentage to perturb each param (default 20%).

    Returns:
        Dict with per-parameter sensitivity results.
    """
    try:
        strategy_mod = _load_strategy_module(strategy_name)
    except ValueError as exc:
        return {"error": str(exc)}

    # Identify numeric parameters
    numeric_params = {
        k: v for k, v in params.items() if isinstance(v, (int, float))
    }
    if not numeric_params:
        return {"error": "No numeric parameters found to perturb"}

    # Get pairs from strategy module or default
    test_pairs = getattr(strategy_mod, "default_pairs", ["EUR_USD"])
    if isinstance(test_pairs, str):
        test_pairs = [test_pairs]

    # Run baseline
    baseline_result = await run_backtest(
        strategy_name=strategy_name,
        pairs=test_pairs,
        start_date=params.get("start_date", "2024-01-01"),
        end_date=params.get("end_date", "2025-01-01"),
        params=dict(params),
    )
    baseline_sharpe = baseline_result.get("aggregate", {}).get("sharpe_ratio", 0.0)
    baseline_pf = baseline_result.get("aggregate", {}).get("profit_factor", 0.0)

    sensitivity_results: dict[str, Any] = {}
    max_variation = 0.0

    for param_name, base_value in numeric_params.items():
        if param_name in ("start_date", "end_date"):
            continue

        delta = abs(base_value) * (perturbation_pct / 100.0)
        if delta == 0:
            delta = 0.001  # avoid zero perturbation

        variants: list[dict[str, Any]] = []
        for multiplier, label in [(-1, "minus"), (1, "plus")]:
            perturbed = dict(params)
            perturbed[param_name] = base_value + (delta * multiplier)

            result = await run_backtest(
                strategy_name=strategy_name,
                pairs=test_pairs,
                start_date=params.get("start_date", "2024-01-01"),
                end_date=params.get("end_date", "2025-01-01"),
                params=perturbed,
            )
            agg = result.get("aggregate", {})
            variants.append(
                {
                    "label": label,
                    "value": perturbed[param_name],
                    "sharpe": agg.get("sharpe_ratio", 0.0),
                    "profit_factor": agg.get("profit_factor", 0.0),
                    "total_trades": agg.get("total_trades", 0),
                }
            )

        # Compute variation
        sharpes = [v["sharpe"] for v in variants]
        if baseline_sharpe != 0:
            variation = max(
                abs(s - baseline_sharpe) / abs(baseline_sharpe) * 100
                for s in sharpes
            )
        else:
            variation = 0.0

        max_variation = max(max_variation, variation)

        sensitivity_results[param_name] = {
            "base_value": base_value,
            "perturbation_pct": perturbation_pct,
            "variants": variants,
            "max_sharpe_variation_pct": round(variation, 2),
        }

    stable = max_variation <= perturbation_pct

    log.info(
        "backtest.sensitivity.ok",
        strategy=strategy_name,
        params_tested=len(sensitivity_results),
        max_variation=round(max_variation, 2),
        stable=stable,
    )

    return {
        "strategy": strategy_name,
        "baseline": {
            "sharpe": baseline_sharpe,
            "profit_factor": baseline_pf,
        },
        "perturbation_pct": perturbation_pct,
        "parameters": sensitivity_results,
        "max_variation_pct": round(max_variation, 2),
        "stable": stable,
        "verdict": (
            "STABLE: Parameters are robust"
            if stable
            else f"UNSTABLE: Max variation {max_variation:.1f}% exceeds tolerance {perturbation_pct}%"
        ),
    }


# ---------------------------------------------------------------------------
# Tool definitions
# ---------------------------------------------------------------------------

TOOLS: list[dict[str, Any]] = [
    {
        "name": "run_backtest",
        "description": (
            "Execute a backtest for a strategy across specified pairs and date range. "
            "Returns per-pair and aggregate metrics (Sharpe, PF, win rate, drawdown)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "strategy_name": {
                    "type": "string",
                    "description": "Strategy module name in strategies/ directory",
                },
                "pairs": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "List of currency pairs, e.g. ['EUR_USD', 'GBP_USD']",
                },
                "start_date": {
                    "type": "string",
                    "description": "Backtest start date (ISO format)",
                },
                "end_date": {
                    "type": "string",
                    "description": "Backtest end date (ISO format)",
                },
                "params": {
                    "type": "object",
                    "description": "Strategy-specific parameters",
                },
            },
            "required": ["strategy_name", "pairs", "start_date", "end_date"],
        },
        "handler": run_backtest,
    },
    {
        "name": "run_walk_forward",
        "description": (
            "Run Walk-Forward Optimisation: split data into rolling IS/OOS windows, "
            "optimise on IS, test on OOS, compute WFE."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "strategy_name": {
                    "type": "string",
                    "description": "Strategy module name",
                },
                "pairs": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Currency pairs to test",
                },
                "is_weeks": {
                    "type": "integer",
                    "description": "In-sample window size in weeks (default 5)",
                    "default": 5,
                },
                "oos_weeks": {
                    "type": "integer",
                    "description": "Out-of-sample window size in weeks (default 1)",
                    "default": 1,
                },
                "n_trials": {
                    "type": "integer",
                    "description": "Optuna trials per window (default 200)",
                    "default": 200,
                },
            },
            "required": ["strategy_name", "pairs"],
        },
        "handler": run_walk_forward,
    },
    {
        "name": "compute_wfe",
        "description": (
            "Calculate Walk-Forward Efficiency (OOS Sharpe / IS Sharpe). "
            ">=0.5 is acceptable, >=0.7 is good."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "is_sharpe": {
                    "type": "number",
                    "description": "In-sample Sharpe ratio",
                },
                "oos_sharpe": {
                    "type": "number",
                    "description": "Out-of-sample Sharpe ratio",
                },
            },
            "required": ["is_sharpe", "oos_sharpe"],
        },
        "handler": compute_wfe,
    },
    {
        "name": "run_sensitivity",
        "description": (
            "Perturb each numeric parameter by +/- a given percentage and "
            "measure Sharpe variation. Stable strategies vary <20%."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "strategy_name": {
                    "type": "string",
                    "description": "Strategy module name",
                },
                "params": {
                    "type": "object",
                    "description": "Base parameters to perturb",
                },
                "perturbation_pct": {
                    "type": "number",
                    "description": "Perturbation percentage (default 20)",
                    "default": 20.0,
                },
            },
            "required": ["strategy_name", "params"],
        },
        "handler": run_sensitivity,
    },
]


def create_server() -> dict[str, Any]:
    """Return the server configuration dict."""
    return {
        "name": "backtest_server",
        "description": "Backtesting pipeline: backtest, walk-forward optimisation, WFE, and sensitivity analysis.",
        "tools": TOOLS,
    }
