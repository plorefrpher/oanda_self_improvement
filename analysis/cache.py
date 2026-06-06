"""Backtest result caching to eliminate redundant computation."""
import hashlib
import json
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from db.models import BacktestCache

import structlog

log = structlog.get_logger("backtest_cache")


def make_cache_key(
    strategy_name: str,
    params: dict,
    data_hash: str,
    overlays: dict,
) -> str:
    """Deterministic hash for a backtest configuration."""
    payload = json.dumps({
        "strategy": strategy_name,
        "params": params,
        "data": data_hash,
        "overlays": overlays,
    }, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()[:32]


def get_cached(session: Session, key: str) -> dict | None:
    """Return cached backtest result or None."""
    entry = session.query(BacktestCache).filter_by(cache_key=key).first()
    if not entry:
        return None
    return {
        "sharpe": entry.sharpe,
        "sortino": entry.sortino,
        "profit_factor": entry.profit_factor,
        "win_rate": entry.win_rate,
        "trade_count": entry.trade_count,
        "max_drawdown": entry.max_drawdown,
        "mc_prob_profit": entry.mc_prob_profit,
        "mc_risk_of_ruin": entry.mc_risk_of_ruin,
        "fitness_score": entry.fitness_score,
    }


def store_cache(
    session: Session,
    key: str,
    strategy_name: str,
    result: dict,
):
    """Store backtest result in cache."""
    existing = session.query(BacktestCache).filter_by(cache_key=key).first()
    if existing:
        return  # Already cached

    entry = BacktestCache(
        cache_key=key,
        strategy_name=strategy_name,
        fitness_score=result.get("fitness_score"),
        sharpe=result.get("sharpe"),
        sortino=result.get("sortino"),
        profit_factor=result.get("profit_factor"),
        win_rate=result.get("win_rate"),
        trade_count=result.get("trade_count"),
        max_drawdown=result.get("max_drawdown"),
        mc_prob_profit=result.get("mc_prob_profit"),
        mc_risk_of_ruin=result.get("mc_risk_of_ruin"),
        data_timestamp=datetime.now(timezone.utc),
    )
    session.add(entry)
    session.commit()
    log.debug("cache_stored", key=key[:12], strategy=strategy_name)


def invalidate_stale(session: Session, cutoff: datetime):
    """Remove cache entries with data older than cutoff."""
    deleted = (session.query(BacktestCache)
               .filter(BacktestCache.data_timestamp < cutoff)
               .delete())
    if deleted:
        session.commit()
        log.info("cache_invalidated", deleted=deleted)
