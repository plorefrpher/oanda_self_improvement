"""Strategies router — CRUD and lifecycle management for the GUI."""
from __future__ import annotations

import json
import sys
import os

from fastapi import APIRouter, HTTPException

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))
from db import get_session
from db.models import Strategy
from mcp_servers.portfolio_server import (
    get_strategy_status,
    promote_strategy,
    retire_strategy,
    _strategy_to_dict,
)
from api.schemas import StrategyOut, StrategyVersionOut, PromoteRequest, RetireRequest

router = APIRouter(prefix="/api/strategies", tags=["strategies"])


def _full_strategy_dict(s: Strategy) -> dict:
    """Serialise a Strategy with all metrics, pairs, and parameters."""
    return {
        "id": s.id,
        "name": s.name,
        "family": s.family,
        "lifecycle_stage": s.lifecycle_stage,
        "promoted_at": str(s.promoted_at) if s.promoted_at else None,
        "retired_at": str(s.retired_at) if s.retired_at else None,
        "retired_reason": s.retired_reason,
        "backtest_sharpe": s.backtest_sharpe,
        "backtest_pf": s.backtest_pf,
        "backtest_wfe": s.backtest_wfe,
        "backtest_sortino": s.backtest_sortino,
        "live_sharpe": s.live_sharpe,
        "live_pf": s.live_pf,
        "live_sortino": s.live_sortino,
        "mc_prob_profit": s.mc_prob_profit,
        "mc_risk_of_ruin": s.mc_risk_of_ruin,
        "mc_mean_sharpe": s.mc_mean_sharpe,
        "cpcv_deflated_sharpe": s.cpcv_deflated_sharpe,
        "cpcv_prob_of_loss": s.cpcv_prob_of_loss,
        "cpcv_mean_sharpe": s.cpcv_mean_sharpe,
        "best_overlay": s.best_overlay,
        "overlay_results": s.overlay_results,
        "meta_labeling_sharpe": s.meta_labeling_sharpe,
        "pairs": s.get_pairs(),
        "parameters": s.get_parameters(),
        "pair_parameters": s.get_all_pair_parameters(),
        "pair_metrics": s.get_pair_metrics() if hasattr(s, 'get_pair_metrics') else {},
        "fitness_score": s.fitness_score,
        "best_ever_fitness": s.best_ever_fitness,
        "fitness_history": s.get_fitness_history() if hasattr(s, 'get_fitness_history') else [],
        "enhancement_stage": s.enhancement_stage,
        "stagnant_cycles": s.stagnant_cycles,
        "enhancements_applied": s.get_enhancements_applied() if hasattr(s, 'get_enhancements_applied') else [],
        "best_session": s.get_best_session() if hasattr(s, 'get_best_session') else None,
        "best_days": s.get_best_days() if hasattr(s, 'get_best_days') else None,
        "version": s.version,
        "created_at": str(s.created_at) if s.created_at else None,
        "updated_at": str(s.updated_at) if s.updated_at else None,
    }


@router.get("", response_model=list[StrategyOut])
async def list_strategies():
    """All strategies with full metrics."""
    session = get_session()
    try:
        strategies = session.query(Strategy).order_by(Strategy.name).all()
        return [_full_strategy_dict(s) for s in strategies]
    finally:
        session.close()


@router.get("/{strategy_id}", response_model=dict)
async def get_strategy(strategy_id: int):
    """Detailed strategy view with recent trades and performance."""
    data = await get_strategy_status(strategy_id)
    if "error" in data:
        raise HTTPException(status_code=404, detail=data["error"])
    return data


@router.post("/{strategy_id}/promote")
async def promote(strategy_id: int, req: PromoteRequest):
    """Promote a strategy to the next lifecycle stage (human-approved)."""
    # Look up the current stage from DB to determine from_stage
    session = get_session()
    try:
        strategy = session.query(Strategy).filter(Strategy.id == strategy_id).first()
        if not strategy:
            raise HTTPException(status_code=404, detail=f"Strategy {strategy_id} not found")
        from_stage = strategy.lifecycle_stage
    finally:
        session.close()

    result = await promote_strategy(
        strategy_id=strategy_id,
        from_stage=from_stage,
        to_stage=req.to_stage,
        evidence=req.evidence,
        human_approved=True,
    )
    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])
    return result


@router.post("/{strategy_id}/retire")
async def retire(strategy_id: int, req: RetireRequest):
    """Retire a strategy with a reason."""
    result = await retire_strategy(
        strategy_id=strategy_id,
        reason=req.reason,
    )
    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])
    return result


@router.get("/{strategy_id}/versions")
async def get_strategy_versions(strategy_id: int):
    """Get version history for a strategy."""
    session = get_session()
    try:
        strat = session.query(Strategy).get(strategy_id)
        if not strat:
            raise HTTPException(status_code=404, detail="Strategy not found")
        from analysis.strategy_versioner import get_version_history
        return get_version_history(session, strat.name)
    finally:
        session.close()


@router.get("/{strategy_id}/pair-breakdown")
async def get_pair_breakdown(strategy_id: int):
    """Per-pair optimization breakdown: params, session, overlay, ML status."""
    session = get_session()
    try:
        strat = session.query(Strategy).get(strategy_id)
        if not strat:
            raise HTTPException(status_code=404, detail="Strategy not found")

        pairs = strat.get_pairs()
        pair_params = strat.get_all_pair_parameters()
        pair_metrics = strat.get_pair_metrics() if hasattr(strat, 'get_pair_metrics') else {}
        pair_fitness_map = strat.get_pair_fitness_map() if hasattr(strat, 'get_pair_fitness_map') else {}
        pair_wfe = strat.get_pair_wfe_map() if hasattr(strat, 'get_pair_wfe_map') else {}
        pair_mc = strat.get_pair_mc_map() if hasattr(strat, 'get_pair_mc_map') else {}
        pair_cpcv = strat.get_pair_cpcv_map() if hasattr(strat, 'get_pair_cpcv_map') else {}
        best_session = strat.get_best_session()
        overlay_results = strat.overlay_results or {}
        global_params = strat.get_parameters()

        result = []
        for pair in pairs:
            pp = pair_params.get(pair, {})
            overrides = {k: v for k, v in pp.items() if global_params.get(k) != v}

            confluence_overlay = overlay_results.get("confluence", {}).get(pair)
            regime_overlay = overlay_results.get("regime", {}).get(pair)
            overlay = regime_overlay or confluence_overlay or overlay_results.get("best")

            import os
            models_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "models")
            has_ml = os.path.exists(os.path.join(models_dir, f"{strat.name}_{pair}_meta.pkl"))

            metrics = pair_metrics.get(pair, {})
            pf_entry = pair_fitness_map.get(pair, {})
            result.append({
                "pair": pair,
                "parameters": {**global_params, **pp},
                "param_overrides": len(overrides),
                "overridden_params": overrides,
                "session": best_session.get(pair),
                "overlay": overlay,
                "has_ml_model": has_ml,
                "sharpe": metrics.get("sharpe"),
                "pf": metrics.get("pf"),
                "trades": metrics.get("trades"),
                "pnl": metrics.get("pnl"),
                "win_rate": metrics.get("win_rate"),
                "fitness": pf_entry.get("fitness"),
                "fitness_stage": pf_entry.get("stage"),
                "wfe": pair_wfe.get(pair),
                "mc": pair_mc.get(pair),
                "cpcv": pair_cpcv.get(pair),
            })

        return result
    finally:
        session.close()


@router.post("/{strategy_id}/revive")
async def revive_strategy(strategy_id: int):
    """Revive a retired strategy — resets to baseline stage."""
    session = get_session()
    try:
        strat = session.query(Strategy).get(strategy_id)
        if not strat:
            raise HTTPException(status_code=404, detail="Strategy not found")
        if strat.lifecycle_stage != "retired":
            raise HTTPException(status_code=400, detail="Strategy is not retired")

        strat.lifecycle_stage = "backtest"
        strat.enhancement_stage = "baseline"
        strat.stagnant_cycles = 0
        strat.retired_at = None
        strat.retired_reason = None
        from datetime import datetime, timezone
        strat.updated_at = datetime.now(timezone.utc)
        session.commit()

        return {"status": "revived", "name": strat.name}
    finally:
        session.close()
