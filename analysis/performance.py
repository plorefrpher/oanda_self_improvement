"""Performance metrics calculation and comparison.

Provides functions to compute Sharpe, Sortino, profit factor, max drawdown,
win rate, expectancy, and more from trade lists.  Also supports
backtest-vs-live divergence detection.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd
import structlog

log = structlog.get_logger(service="performance")


# ---------------------------------------------------------------------------
# Core metric computation
# ---------------------------------------------------------------------------

def compute_metrics(
    trades: list[dict[str, Any]],
    risk_free_rate: float = 0.0,
    annualisation_factor: float = 252.0,
) -> dict[str, Any]:
    """Compute a full suite of performance metrics from a trade list.

    Parameters
    ----------
    trades:
        List of trade dicts, each must have at least ``pnl`` (float).
        Optional keys: ``entry_time``, ``exit_time``, ``direction``,
        ``mfe``, ``mae``.
    risk_free_rate:
        Annual risk-free rate for Sharpe/Sortino (default 0).
    annualisation_factor:
        Trading days per year for annualisation.

    Returns
    -------
    Dict with all computed metrics.
    """
    if not trades:
        return _empty_metrics()

    pnls = np.array([t["pnl"] for t in trades], dtype=float)
    n = len(pnls)

    wins = pnls[pnls > 0]
    losses = pnls[pnls < 0]
    n_wins = len(wins)
    n_losses = len(losses)

    total_pnl = float(pnls.sum())
    win_rate = n_wins / n if n > 0 else 0.0
    avg_win = float(wins.mean()) if n_wins > 0 else 0.0
    avg_loss = float(losses.mean()) if n_losses > 0 else 0.0

    gross_profit = float(wins.sum()) if n_wins > 0 else 0.0
    gross_loss = abs(float(losses.sum())) if n_losses > 0 else 0.0
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else float("inf")
    profit_factor = min(profit_factor, 9999.0)

    expectancy = float(pnls.mean()) if n > 0 else 0.0

    # Equity curve for drawdown — prepend 0 so peak starts at the pre-trade
    # baseline; otherwise an initial loss would never register as drawdown.
    equity = np.concatenate([[0.0], np.cumsum(pnls)])
    peak = np.maximum.accumulate(equity)
    drawdown = equity - peak
    max_drawdown = float(drawdown.min()) if len(drawdown) > 0 else 0.0

    # Sharpe ratio (per-trade, then annualised)
    sharpe = _sharpe_ratio(pnls, risk_free_rate, annualisation_factor)

    # Sortino ratio
    sortino = _sortino_ratio(pnls, risk_free_rate, annualisation_factor)
    sortino = min(sortino, 9999.0)

    # Calmar ratio (annualised)
    time_span_years = n / annualisation_factor if n > 0 else 1.0
    annualised_pnl = total_pnl / time_span_years if time_span_years > 0 else 0.0
    calmar = annualised_pnl / abs(max_drawdown) if max_drawdown != 0 else 0.0

    # MFE / MAE averages
    mfes = [t.get("mfe", 0.0) for t in trades if "mfe" in t]
    maes = [t.get("mae", 0.0) for t in trades if "mae" in t]
    avg_mfe = float(np.mean(mfes)) if mfes else 0.0
    avg_mae = float(np.mean(maes)) if maes else 0.0

    # Consecutive wins/losses
    max_consec_wins, max_consec_losses = _max_consecutive(pnls)

    # Payoff ratio
    payoff_ratio = abs(avg_win / avg_loss) if avg_loss != 0 else float("inf")
    payoff_ratio = min(payoff_ratio, 9999.0)

    return {
        "trade_count": n,
        "wins": n_wins,
        "losses": n_losses,
        "total_pnl": round(total_pnl, 4),
        "win_rate": round(win_rate, 4),
        "avg_win": round(avg_win, 4),
        "avg_loss": round(avg_loss, 4),
        "gross_profit": round(gross_profit, 4),
        "gross_loss": round(gross_loss, 4),
        "profit_factor": round(profit_factor, 4),
        "expectancy": round(expectancy, 4),
        "sharpe_ratio": round(sharpe, 4),
        "sortino_ratio": round(sortino, 4),
        "calmar_ratio": round(calmar, 4),
        "max_drawdown": round(max_drawdown, 4),
        "payoff_ratio": round(payoff_ratio, 4),
        "max_consecutive_wins": max_consec_wins,
        "max_consecutive_losses": max_consec_losses,
        "avg_mfe": round(avg_mfe, 4),
        "avg_mae": round(avg_mae, 4),
    }


def _empty_metrics() -> dict[str, Any]:
    """Return zeroed-out metrics dict."""
    return {
        "trade_count": 0,
        "wins": 0,
        "losses": 0,
        "total_pnl": 0.0,
        "win_rate": 0.0,
        "avg_win": 0.0,
        "avg_loss": 0.0,
        "gross_profit": 0.0,
        "gross_loss": 0.0,
        "profit_factor": 0.0,
        "expectancy": 0.0,
        "sharpe_ratio": 0.0,
        "sortino_ratio": 0.0,
        "calmar_ratio": 0.0,
        "max_drawdown": 0.0,
        "payoff_ratio": 0.0,
        "max_consecutive_wins": 0,
        "max_consecutive_losses": 0,
        "avg_mfe": 0.0,
        "avg_mae": 0.0,
    }


# ---------------------------------------------------------------------------
# Daily metrics (for DB Performance table)
# ---------------------------------------------------------------------------

def compute_daily_metrics(
    trades: list[dict[str, Any]],
    date: datetime,
    strategy_id: int | None = None,
    pair: str | None = None,
) -> dict[str, Any]:
    """Compute a single day's metrics suitable for inserting into the
    ``Performance`` table.

    Parameters
    ----------
    trades:
        Trades closed on ``date``.
    date:
        The date to record.
    strategy_id:
        FK to strategies table.
    pair:
        Optional pair filter.
    """
    metrics = compute_metrics(trades)

    return {
        "date": date,
        "strategy_id": strategy_id,
        "pair": pair,
        "trades_count": metrics["trade_count"],
        "wins": metrics["wins"],
        "losses": metrics["losses"],
        "gross_pnl": metrics["gross_profit"] - metrics["gross_loss"],
        "net_pnl": metrics["total_pnl"],
        "sharpe_ratio": metrics["sharpe_ratio"],
        "profit_factor": metrics["profit_factor"],
        "max_drawdown": metrics["max_drawdown"],
        "win_rate": metrics["win_rate"],
        "avg_win": metrics["avg_win"],
        "avg_loss": metrics["avg_loss"],
        "expectancy": metrics["expectancy"],
    }


# ---------------------------------------------------------------------------
# Backtest vs. live comparison
# ---------------------------------------------------------------------------

def compare_backtest_live(
    backtest_metrics: dict[str, Any],
    live_metrics: dict[str, Any],
    thresholds: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Compare backtest results to live performance and flag divergences.

    Parameters
    ----------
    backtest_metrics / live_metrics:
        Dicts as returned by ``compute_metrics()``.
    thresholds:
        Optional per-metric divergence thresholds (fractional).
        Defaults to 30% for most metrics.

    Returns
    -------
    Dict with divergence report: per-metric deltas, flags, and
    an overall ``divergence_alert`` bool.
    """
    default_thresholds = {
        "sharpe_ratio": 0.30,
        "profit_factor": 0.30,
        "win_rate": 0.20,
        "max_drawdown": 0.50,
        "expectancy": 0.30,
    }
    thresholds = thresholds or default_thresholds

    report: dict[str, Any] = {
        "metrics": {},
        "divergence_alert": False,
        "alerts": [],
    }

    for metric, threshold in thresholds.items():
        bt_val = backtest_metrics.get(metric, 0.0)
        live_val = live_metrics.get(metric, 0.0)

        if bt_val == 0:
            pct_diff = 0.0 if live_val == 0 else 1.0
        else:
            pct_diff = abs(live_val - bt_val) / abs(bt_val)

        flagged = pct_diff > threshold
        direction = "better" if live_val > bt_val else "worse"
        if metric == "max_drawdown":
            # For drawdown, more negative is worse
            direction = "better" if live_val > bt_val else "worse"

        entry = {
            "backtest": round(bt_val, 4),
            "live": round(live_val, 4),
            "pct_difference": round(pct_diff, 4),
            "threshold": threshold,
            "flagged": flagged,
            "direction": direction,
        }
        report["metrics"][metric] = entry

        if flagged:
            report["divergence_alert"] = True
            report["alerts"].append(
                f"{metric}: {direction} by {pct_diff:.1%} "
                f"(bt={bt_val:.4f}, live={live_val:.4f}, threshold={threshold:.0%})"
            )

    log.info(
        "backtest_live_comparison",
        divergence_alert=report["divergence_alert"],
        n_alerts=len(report["alerts"]),
    )
    return report


# ---------------------------------------------------------------------------
# Rolling metrics
# ---------------------------------------------------------------------------

def rolling_sharpe(
    trades: list[dict[str, Any]],
    window: int = 20,
    annualisation_factor: float = 252.0,
) -> pd.Series:
    """Compute rolling Sharpe ratio over the last ``window`` trades.

    Returns a pandas Series indexed by trade number.
    """
    if len(trades) < window:
        return pd.Series(dtype=float)

    pnls = pd.Series([t["pnl"] for t in trades], dtype=float)
    roll_mean = pnls.rolling(window).mean()
    roll_std = pnls.rolling(window).std()

    # Avoid div-by-zero
    roll_std = roll_std.replace(0, np.nan)

    # Annualise
    scale = np.sqrt(annualisation_factor)
    rolling = (roll_mean / roll_std) * scale
    return rolling.dropna()


def rolling_profit_factor(
    trades: list[dict[str, Any]],
    window: int = 20,
) -> pd.Series:
    """Compute rolling profit factor over ``window`` trades."""
    if len(trades) < window:
        return pd.Series(dtype=float)

    pnls = pd.Series([t["pnl"] for t in trades], dtype=float)
    results: list[float] = []

    for i in range(window, len(pnls) + 1):
        chunk = pnls.iloc[i - window: i]
        wins_sum = chunk[chunk > 0].sum()
        losses_sum = abs(chunk[chunk < 0].sum())
        if losses_sum > 0:
            results.append(wins_sum / losses_sum)
        else:
            results.append(float("inf") if wins_sum > 0 else 0.0)

    return pd.Series(results, index=range(window - 1, len(pnls)), dtype=float)


def equity_curve(trades: list[dict[str, Any]], initial_balance: float = 10_000.0) -> pd.Series:
    """Build cumulative equity curve from trade PnLs."""
    if not trades:
        return pd.Series([initial_balance], dtype=float)

    pnls = [t["pnl"] for t in trades]
    equity = np.cumsum(pnls) + initial_balance
    return pd.Series(
        np.concatenate([[initial_balance], equity]),
        dtype=float,
    )


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _sharpe_ratio(
    pnls: np.ndarray,
    risk_free_rate: float = 0.0,
    annualisation_factor: float = 252.0,
) -> float:
    """Annualised Sharpe from per-trade PnLs."""
    if len(pnls) < 2:
        return 0.0
    excess = pnls - (risk_free_rate / annualisation_factor)
    std = excess.std(ddof=1)
    if std == 0:
        return 0.0
    return float((excess.mean() / std) * np.sqrt(annualisation_factor))


def _sortino_ratio(
    pnls: np.ndarray,
    risk_free_rate: float = 0.0,
    annualisation_factor: float = 252.0,
) -> float:
    """Annualised Sortino (only downside deviation in denominator)."""
    if len(pnls) < 2:
        return 0.0
    excess = pnls - (risk_free_rate / annualisation_factor)
    # Standard Sortino: use ALL returns but zero-out positives for the
    # downside deviation.  Using only negative returns inflates the
    # denominator and understates the ratio.
    downside_returns = np.minimum(excess, 0.0)
    if (downside_returns == 0.0).all():
        return float("inf") if excess.mean() > 0 else 0.0
    downside_std = float(np.sqrt(np.mean(downside_returns ** 2)))
    if downside_std == 0:
        return 0.0
    return float((excess.mean() / downside_std) * np.sqrt(annualisation_factor))


def _max_consecutive(pnls: np.ndarray) -> tuple[int, int]:
    """Return (max_consecutive_wins, max_consecutive_losses)."""
    max_wins = 0
    max_losses = 0
    cur_wins = 0
    cur_losses = 0

    for p in pnls:
        if p > 0:
            cur_wins += 1
            cur_losses = 0
            max_wins = max(max_wins, cur_wins)
        elif p < 0:
            cur_losses += 1
            cur_wins = 0
            max_losses = max(max_losses, cur_losses)
        else:
            cur_wins = 0
            cur_losses = 0

    return max_wins, max_losses
