"""Pydantic schemas for API request/response types."""
from __future__ import annotations

from datetime import datetime
from pydantic import BaseModel


# ── Account ──────────────────────────────────────────────────────────────────

class AccountSummary(BaseModel):
    account_id: str | None = None
    balance: float = 0.0
    nav: float = 0.0
    unrealised_pnl: float = 0.0
    margin_used: float = 0.0
    margin_available: float = 0.0
    open_trade_count: int = 0
    currency: str = "GBP"
    drawdown_pct: float = 0.0


class Position(BaseModel):
    instrument: str
    long_units: int = 0
    short_units: int = 0
    net_units: int = 0
    unrealised_pnl: float = 0.0
    pl: float = 0.0


class OpenTrade(BaseModel):
    trade_id: str
    instrument: str
    units: int
    open_time: str
    price: float
    unrealised_pnl: float
    stop_loss: float | None = None
    take_profit: float | None = None


# ── Strategy ─────────────────────────────────────────────────────────────────

class StrategyOut(BaseModel):
    id: int
    name: str
    family: str
    lifecycle_stage: str
    promoted_at: str | None = None
    retired_at: str | None = None
    retired_reason: str | None = None
    backtest_sharpe: float | None = None
    backtest_pf: float | None = None
    backtest_wfe: float | None = None
    backtest_sortino: float | None = None
    live_sharpe: float | None = None
    live_pf: float | None = None
    live_sortino: float | None = None
    mc_prob_profit: float | None = None
    mc_risk_of_ruin: float | None = None
    mc_mean_sharpe: float | None = None
    pairs: list[str] = []
    parameters: dict = {}
    pair_parameters: dict = {}
    fitness_score: float | None = None
    best_ever_fitness: float | None = None
    fitness_history: list | None = None
    enhancement_stage: str | None = None
    stagnant_cycles: int | None = None
    enhancements_applied: list | None = None
    best_session: dict | None = None
    best_days: dict | None = None
    version: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class StrategyVersionOut(BaseModel):
    version: str
    fitness_score: float | None = None
    enhancement_stage: str | None = None
    change_description: str | None = None
    created_at: str | None = None


class PromoteRequest(BaseModel):
    to_stage: str
    evidence: dict | None = None


class RetireRequest(BaseModel):
    reason: str


# ── Trade ────────────────────────────────────────────────────────────────────

class TradeOut(BaseModel):
    id: int
    timestamp: str | None = None
    pair: str
    direction: str
    entry_price: float
    exit_price: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None
    units: float | None = None
    pnl: float | None = None
    spread_at_entry: float | None = None
    strategy_id: int | None = None
    strategy_name: str | None = None
    regime: str | None = None
    mfe: float | None = None
    mae: float | None = None
    status: str = "open"
    oanda_trade_id: str | None = None
    closed_at: str | None = None


# ── Performance ──────────────────────────────────────────────────────────────

class PerformanceOut(BaseModel):
    id: int
    date: str | None = None
    strategy_id: int | None = None
    pair: str | None = None
    trades_count: int = 0
    wins: int = 0
    losses: int = 0
    gross_pnl: float = 0.0
    net_pnl: float = 0.0
    sharpe_ratio: float | None = None
    profit_factor: float | None = None
    max_drawdown: float | None = None
    win_rate: float | None = None
    avg_win: float | None = None
    avg_loss: float | None = None
    expectancy: float | None = None


# ── Research ─────────────────────────────────────────────────────────────────

class ResearchItemOut(BaseModel):
    id: int
    direction: str
    priority: int = 5
    status: str = "pending"
    strategy_family: str | None = None
    created_at: str | None = None
    completed_at: str | None = None
    result_notes: str | None = None


class AddResearchRequest(BaseModel):
    direction: str
    priority: int = 5
    family: str | None = None


# ── Risk ─────────────────────────────────────────────────────────────────────

class RiskMetrics(BaseModel):
    balance: float = 0.0
    nav: float = 0.0
    drawdown_pct: float = 0.0
    margin_used: float = 0.0
    margin_available: float = 0.0
    margin_utilization_pct: float = 0.0
    open_trade_count: int = 0
    pair_exposures: list[dict] = []
    total_unrealised_pnl: float = 0.0
    is_paused: bool = False


# ── Services ─────────────────────────────────────────────────────────────────

class ServiceStatus(BaseModel):
    name: str
    display_name: str
    unit_type: str  # "service" or "timer"
    active_state: str = "unknown"
    sub_state: str = "unknown"
    uptime: str | None = None
    memory_bytes: int | None = None


class ServiceAction(BaseModel):
    action: str  # start, stop, restart


# ── Notifications ────────────────────────────────────────────────────────────

class NotificationOut(BaseModel):
    id: int
    title: str
    body: str
    priority: str = "normal"
    category: str
    read: bool = False
    created_at: str | None = None


# ── Approvals ────────────────────────────────────────────────────────────────

class ApprovalRequestOut(BaseModel):
    id: int
    action_type: str
    strategy_id: int | None = None
    strategy_name: str | None = None
    from_stage: str | None = None
    to_stage: str | None = None
    context_json: dict | None = None
    status: str = "pending"
    created_at: str | None = None
    resolved_at: str | None = None
    resolved_by: str | None = None


class ApprovalAction(BaseModel):
    action: str  # "approve" or "reject"


# ── Trading Control ──────────────────────────────────────────────────────────

class TradingStatus(BaseModel):
    is_paused: bool
    paused_since: str | None = None
