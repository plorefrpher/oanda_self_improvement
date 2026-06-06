"""Portfolio & strategy lifecycle management MCP server.

Provides tools for managing strategy promotion, retirement, and the
research queue. Enforces promotion gates from config/thresholds.yaml.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from typing import Any

import structlog
import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from log_setup import get_logger
from db import get_session, init_db
from db.models import Strategy, ResearchQueue, Trade, Performance

log: structlog.stdlib.BoundLogger = get_logger("portfolio_server")

# Ensure tables exist
init_db()

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

_CONFIG_PATH = os.path.join(
    os.path.dirname(os.path.dirname(__file__)), "config", "thresholds.yaml"
)


def _load_thresholds() -> dict[str, Any]:
    """Load promotion gate thresholds from YAML config."""
    try:
        with open(_CONFIG_PATH, "r") as f:
            return yaml.safe_load(f) or {}
    except FileNotFoundError:
        log.warning("portfolio.thresholds.missing", path=_CONFIG_PATH)
        return {}


# Lifecycle stage ordering
LIFECYCLE_STAGES = [
    "research",
    "build",
    "backtest",
    "optimise",
    "demo_testing",
    "live_ready",
    "live",
    "retired",
]

# Stages that require human approval to promote INTO
HUMAN_APPROVAL_STAGES = {"demo_testing", "live_ready", "live"}

# Map of promotion gate names in thresholds.yaml to (from_stage, to_stage)
_GATE_MAP = {
    "backtest_to_optimise": ("backtest", "optimise"),
    "optimise_to_demo": ("optimise", "demo_testing"),
    "demo_to_live": ("demo_testing", "live_ready"),
}


def _strategy_to_dict(s: Strategy) -> dict[str, Any]:
    """Serialise a Strategy ORM object to a plain dict."""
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
        "best_overlay": s.best_overlay,
        "overlay_results": s.overlay_results,
        "meta_labeling_sharpe": s.meta_labeling_sharpe,
        "pairs": s.get_pairs(),
        "parameters": s.get_parameters(),
        "pair_parameters": s.get_all_pair_parameters(),
        "created_at": str(s.created_at) if s.created_at else None,
        "updated_at": str(s.updated_at) if s.updated_at else None,
    }


def _research_to_dict(r: ResearchQueue) -> dict[str, Any]:
    """Serialise a ResearchQueue ORM object to a plain dict."""
    return {
        "id": r.id,
        "direction": r.direction,
        "priority": r.priority,
        "status": r.status,
        "strategy_family": r.strategy_family,
        "created_at": str(r.created_at) if r.created_at else None,
        "completed_at": str(r.completed_at) if r.completed_at else None,
        "result_notes": r.result_notes,
    }


# ---------------------------------------------------------------------------
# Tool handlers
# ---------------------------------------------------------------------------


async def get_portfolio() -> dict[str, Any]:
    """List all strategies with their lifecycle status.

    Returns:
        Dict with strategies grouped by lifecycle stage.
    """
    session = get_session()
    try:
        strategies = session.query(Strategy).order_by(Strategy.lifecycle_stage, Strategy.name).all()
        result: dict[str, list[dict[str, Any]]] = {stage: [] for stage in LIFECYCLE_STAGES}

        for s in strategies:
            stage = s.lifecycle_stage or "research"
            if stage not in result:
                result[stage] = []
            result[stage].append(_strategy_to_dict(s))

        # Summary counts
        counts = {stage: len(items) for stage, items in result.items()}
        total = sum(counts.values())
    finally:
        session.close()

    log.info("portfolio.get_portfolio.ok", total=total)
    return {
        "strategies_by_stage": result,
        "counts": counts,
        "total": total,
    }


async def get_strategy_status(strategy_id: int) -> dict[str, Any]:
    """Get detailed status for a single strategy.

    Args:
        strategy_id: Database strategy ID.

    Returns:
        Dict with strategy details, recent trades, and performance.
    """
    session = get_session()
    try:
        strategy = session.query(Strategy).filter(Strategy.id == strategy_id).first()
        if not strategy:
            return {"error": f"Strategy {strategy_id} not found"}

        # Recent trades
        recent_trades = (
            session.query(Trade)
            .filter(Trade.strategy_id == strategy_id)
            .order_by(Trade.timestamp.desc())
            .limit(10)
            .all()
        )

        # Latest performance record
        latest_perf = (
            session.query(Performance)
            .filter(Performance.strategy_id == strategy_id)
            .order_by(Performance.date.desc())
            .first()
        )

        result = _strategy_to_dict(strategy)
        result["recent_trades"] = [
            {
                "id": t.id,
                "pair": t.pair,
                "direction": t.direction,
                "pnl": t.pnl,
                "status": t.status,
                "timestamp": str(t.timestamp),
            }
            for t in recent_trades
        ]
        result["latest_performance"] = (
            {
                "date": str(latest_perf.date),
                "trades_count": latest_perf.trades_count,
                "net_pnl": latest_perf.net_pnl,
                "sharpe_ratio": latest_perf.sharpe_ratio,
                "profit_factor": latest_perf.profit_factor,
                "win_rate": latest_perf.win_rate,
                "max_drawdown": latest_perf.max_drawdown,
            }
            if latest_perf
            else None
        )

    finally:
        session.close()

    log.info("portfolio.get_strategy_status.ok", strategy_id=strategy_id)
    return result


async def promote_strategy(
    strategy_id: int,
    from_stage: str,
    to_stage: str,
    evidence: dict[str, Any] | None = None,
    human_approved: bool = False,
) -> dict[str, Any]:
    """Promote a strategy from one lifecycle stage to the next.

    Validates:
    - The from_stage matches the strategy's current stage.
    - The to_stage is the next valid stage.
    - Promotion gate thresholds are met (from thresholds.yaml).
    - Human approval is provided for demo_testing and live_ready.

    Args:
        strategy_id: Database strategy ID.
        from_stage: Expected current stage.
        to_stage: Target stage.
        evidence: Dict of metrics/evidence supporting the promotion.
        human_approved: Whether a human has explicitly approved this promotion.

    Returns:
        Dict with promotion result or rejection details.
    """
    evidence = evidence or {}

    # Validate stage ordering
    if from_stage not in LIFECYCLE_STAGES or to_stage not in LIFECYCLE_STAGES:
        return {"error": f"Invalid stages. Valid stages: {LIFECYCLE_STAGES}"}

    from_idx = LIFECYCLE_STAGES.index(from_stage)
    to_idx = LIFECYCLE_STAGES.index(to_stage)
    if to_idx != from_idx + 1:
        return {
            "error": f"Can only promote one stage at a time. "
            f"Expected to_stage='{LIFECYCLE_STAGES[from_idx + 1]}', got '{to_stage}'"
        }

    # Block promotions to human-approval stages without approval
    if to_stage in HUMAN_APPROVAL_STAGES and not human_approved:
        return {
            "error": f"BLOCKED: Promotion to '{to_stage}' requires human_approved=True. "
            f"This is a safety gate that cannot be bypassed.",
            "requires_human_approval": True,
        }

    # Load thresholds and check gates
    thresholds = _load_thresholds()
    gates = thresholds.get("promotion_gates", {})

    # Find matching gate
    gate_key = None
    for key, (gs_from, gs_to) in _GATE_MAP.items():
        if gs_from == from_stage and gs_to == to_stage:
            gate_key = key
            break

    gate_failures: list[str] = []
    if gate_key and gate_key in gates:
        gate_config = gates[gate_key]

        for metric, threshold in gate_config.items():
            actual_value = evidence.get(metric)
            if actual_value is None:
                gate_failures.append(
                    f"Missing evidence for '{metric}' (threshold: {threshold})"
                )
                continue

            # Check min_ thresholds (actual must be >= threshold)
            if metric.startswith("min_"):
                if float(actual_value) < float(threshold):
                    gate_failures.append(
                        f"{metric}: {actual_value} < {threshold} (required minimum)"
                    )
            # Check max_ thresholds (actual must be <= threshold)
            elif metric.startswith("max_"):
                if float(actual_value) > float(threshold):
                    gate_failures.append(
                        f"{metric}: {actual_value} > {threshold} (required maximum)"
                    )
            # sensitivity_tolerance_pct is a max check
            elif "tolerance" in metric:
                if float(actual_value) > float(threshold):
                    gate_failures.append(
                        f"{metric}: {actual_value} > {threshold} (tolerance exceeded)"
                    )

    if gate_failures:
        log.warning(
            "portfolio.promote.gate_failed",
            strategy_id=strategy_id,
            from_stage=from_stage,
            to_stage=to_stage,
            failures=gate_failures,
        )
        return {
            "error": "Promotion gate checks failed",
            "failures": gate_failures,
            "from_stage": from_stage,
            "to_stage": to_stage,
        }

    # Perform promotion
    session = get_session()
    try:
        strategy = session.query(Strategy).filter(Strategy.id == strategy_id).first()
        if not strategy:
            return {"error": f"Strategy {strategy_id} not found"}

        if strategy.lifecycle_stage != from_stage:
            return {
                "error": f"Strategy is in stage '{strategy.lifecycle_stage}', "
                f"not '{from_stage}' as expected"
            }

        strategy.lifecycle_stage = to_stage
        strategy.promoted_at = datetime.now(timezone.utc)
        strategy.updated_at = datetime.now(timezone.utc)
        session.commit()

        result = _strategy_to_dict(strategy)
    except Exception as exc:
        session.rollback()
        log.error("portfolio.promote.failed", strategy_id=strategy_id, error=str(exc))
        return {"error": str(exc)}
    finally:
        session.close()

    log.info(
        "portfolio.promote.ok",
        strategy_id=strategy_id,
        from_stage=from_stage,
        to_stage=to_stage,
    )
    return {
        "status": "promoted",
        "from_stage": from_stage,
        "to_stage": to_stage,
        "strategy": result,
    }


async def retire_strategy(
    strategy_id: int,
    reason: str,
) -> dict[str, Any]:
    """Retire a strategy with a reason.

    Strategies in demo_testing or live stages require human approval
    (enforced by the thresholds config).

    Args:
        strategy_id: Database strategy ID.
        reason: Human-readable reason for retirement.

    Returns:
        Dict with retired strategy data or error.
    """
    session = get_session()
    try:
        strategy = session.query(Strategy).filter(Strategy.id == strategy_id).first()
        if not strategy:
            return {"error": f"Strategy {strategy_id} not found"}

        if strategy.lifecycle_stage == "retired":
            return {"error": f"Strategy {strategy_id} is already retired"}

        # Check if human approval needed for late-stage retirements
        thresholds = _load_thresholds()
        human_approval_config = thresholds.get("human_approval_required", {})
        if (
            strategy.lifecycle_stage in ("demo_testing", "live_ready", "live")
            and human_approval_config.get("demo_live_retirements", True)
        ):
            log.warning(
                "portfolio.retire.needs_human_approval",
                strategy_id=strategy_id,
                stage=strategy.lifecycle_stage,
            )
            return {
                "error": (
                    f"BLOCKED: Retiring a strategy in '{strategy.lifecycle_stage}' "
                    "requires human approval. Set demo_live_retirements=false in "
                    "thresholds.yaml or use a manual override."
                ),
                "requires_human_approval": True,
                "current_stage": strategy.lifecycle_stage,
            }

        now = datetime.now(timezone.utc)
        strategy.lifecycle_stage = "retired"
        strategy.retired_at = now
        strategy.retired_reason = reason
        strategy.updated_at = now
        session.commit()

        result = _strategy_to_dict(strategy)
    except Exception as exc:
        session.rollback()
        log.error("portfolio.retire.failed", strategy_id=strategy_id, error=str(exc))
        return {"error": str(exc)}
    finally:
        session.close()

    log.info("portfolio.retire.ok", strategy_id=strategy_id, reason=reason)
    return {"status": "retired", "strategy": result}


async def get_research_queue() -> dict[str, Any]:
    """List all research directions ordered by priority.

    Returns:
        Dict with research items grouped by status.
    """
    session = get_session()
    try:
        items = (
            session.query(ResearchQueue)
            .order_by(ResearchQueue.priority, ResearchQueue.created_at)
            .all()
        )
        by_status: dict[str, list[dict[str, Any]]] = {
            "pending": [],
            "in_progress": [],
            "completed": [],
            "abandoned": [],
        }
        for item in items:
            status = item.status or "pending"
            if status not in by_status:
                by_status[status] = []
            by_status[status].append(_research_to_dict(item))

        counts = {s: len(v) for s, v in by_status.items()}
    finally:
        session.close()

    log.info("portfolio.get_research_queue.ok", total=sum(counts.values()))
    return {"research_queue": by_status, "counts": counts}


async def add_research_direction(
    direction: str,
    priority: int = 5,
    family: str | None = None,
) -> dict[str, Any]:
    """Add a new research direction to the queue.

    Args:
        direction: Description of the research to conduct.
        priority: Priority 1 (highest) to 10 (lowest). Default 5.
        family: Strategy family (trend_following, mean_reversion, breakout).

    Returns:
        Dict with the new research queue entry.
    """
    if not direction.strip():
        return {"error": "Direction cannot be empty"}

    priority = max(1, min(10, priority))

    session = get_session()
    try:
        entry = ResearchQueue(
            direction=direction.strip(),
            priority=priority,
            status="pending",
            strategy_family=family,
        )
        session.add(entry)
        session.commit()
        result = _research_to_dict(entry)
    except Exception as exc:
        session.rollback()
        log.error("portfolio.add_research.failed", error=str(exc))
        return {"error": str(exc)}
    finally:
        session.close()

    log.info("portfolio.add_research.ok", direction=direction[:50], priority=priority)
    return {"status": "created", "entry": result}


async def log_research_result(
    research_id: int,
    result_data: dict[str, Any],
) -> dict[str, Any]:
    """Log the findings/result of a research direction.

    Args:
        research_id: Research queue entry ID.
        result_data: Dict with result details:
            - status: "completed" or "abandoned"
            - notes: Textual findings
            - strategy_name: If a strategy was created (optional)
            - metrics: Any quantitative findings (optional)

    Returns:
        Dict with updated research entry or error.
    """
    session = get_session()
    try:
        entry = session.query(ResearchQueue).filter(ResearchQueue.id == research_id).first()
        if not entry:
            return {"error": f"Research entry {research_id} not found"}

        new_status = result_data.get("status", "completed")
        if new_status not in ("completed", "abandoned"):
            new_status = "completed"

        entry.status = new_status
        entry.completed_at = datetime.now(timezone.utc)

        # Build rich result notes
        notes_parts: list[str] = []
        if result_data.get("notes"):
            notes_parts.append(result_data["notes"])
        if result_data.get("strategy_name"):
            notes_parts.append(f"Strategy created: {result_data['strategy_name']}")
        if result_data.get("metrics"):
            notes_parts.append(f"Metrics: {json.dumps(result_data['metrics'])}")

        entry.result_notes = "\n".join(notes_parts) if notes_parts else "No notes provided"

        session.commit()
        result = _research_to_dict(entry)
    except Exception as exc:
        session.rollback()
        log.error("portfolio.log_research.failed", research_id=research_id, error=str(exc))
        return {"error": str(exc)}
    finally:
        session.close()

    log.info(
        "portfolio.log_research.ok",
        research_id=research_id,
        status=new_status,
    )
    return {"status": "updated", "entry": result}


# ---------------------------------------------------------------------------
# Tool definitions
# ---------------------------------------------------------------------------

TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_portfolio",
        "description": "List all strategies grouped by lifecycle stage with counts.",
        "parameters": {"type": "object", "properties": {}},
        "handler": get_portfolio,
    },
    {
        "name": "get_strategy_status",
        "description": "Get detailed status for a single strategy: config, recent trades, performance.",
        "parameters": {
            "type": "object",
            "properties": {
                "strategy_id": {
                    "type": "integer",
                    "description": "Database strategy ID",
                },
            },
            "required": ["strategy_id"],
        },
        "handler": get_strategy_status,
    },
    {
        "name": "promote_strategy",
        "description": (
            "Promote a strategy to the next lifecycle stage. "
            "Validates promotion gates from thresholds.yaml. "
            "Blocks promotion to demo_testing/live_ready without human_approved=True."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "strategy_id": {
                    "type": "integer",
                    "description": "Database strategy ID",
                },
                "from_stage": {
                    "type": "string",
                    "description": "Current lifecycle stage",
                    "enum": [
                        "research", "build", "backtest", "optimise",
                        "demo_testing", "live_ready", "live",
                    ],
                },
                "to_stage": {
                    "type": "string",
                    "description": "Target lifecycle stage",
                    "enum": [
                        "build", "backtest", "optimise", "demo_testing",
                        "live_ready", "live", "retired",
                    ],
                },
                "evidence": {
                    "type": "object",
                    "description": "Metrics/evidence supporting promotion (min_sharpe, min_wfe, etc.)",
                },
                "human_approved": {
                    "type": "boolean",
                    "description": "Whether a human has explicitly approved this promotion",
                    "default": False,
                },
            },
            "required": ["strategy_id", "from_stage", "to_stage"],
        },
        "handler": promote_strategy,
    },
    {
        "name": "retire_strategy",
        "description": (
            "Retire a strategy with a reason. "
            "Blocks retirement of demo/live strategies without human approval."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "strategy_id": {
                    "type": "integer",
                    "description": "Database strategy ID",
                },
                "reason": {
                    "type": "string",
                    "description": "Reason for retirement",
                },
            },
            "required": ["strategy_id", "reason"],
        },
        "handler": retire_strategy,
    },
    {
        "name": "get_research_queue",
        "description": "List all research directions grouped by status, ordered by priority.",
        "parameters": {"type": "object", "properties": {}},
        "handler": get_research_queue,
    },
    {
        "name": "add_research_direction",
        "description": "Add a new research direction to the queue with priority and optional strategy family.",
        "parameters": {
            "type": "object",
            "properties": {
                "direction": {
                    "type": "string",
                    "description": "Description of the research to conduct",
                },
                "priority": {
                    "type": "integer",
                    "description": "Priority 1 (highest) to 10 (lowest), default 5",
                    "default": 5,
                },
                "family": {
                    "type": "string",
                    "description": "Strategy family: trend_following, mean_reversion, breakout",
                    "enum": ["trend_following", "mean_reversion", "breakout"],
                },
            },
            "required": ["direction"],
        },
        "handler": add_research_direction,
    },
    {
        "name": "log_research_result",
        "description": "Log findings for a research direction: status, notes, strategy created, metrics.",
        "parameters": {
            "type": "object",
            "properties": {
                "research_id": {
                    "type": "integer",
                    "description": "Research queue entry ID",
                },
                "result_data": {
                    "type": "object",
                    "description": (
                        "Result details: status (completed/abandoned), notes, "
                        "strategy_name, metrics"
                    ),
                },
            },
            "required": ["research_id", "result_data"],
        },
        "handler": log_research_result,
    },
]


def create_server() -> dict[str, Any]:
    """Return the server configuration dict."""
    return {
        "name": "portfolio_server",
        "description": "Strategy lifecycle management, promotion gates, and research queue.",
        "tools": TOOLS,
    }
