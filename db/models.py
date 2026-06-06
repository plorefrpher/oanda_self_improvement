"""SQLAlchemy models for the trading system (TimescaleDB/PostgreSQL)."""
import json
from datetime import datetime, timezone
from sqlalchemy import (
    Column, Integer, Float, Text, DateTime, ForeignKey, Index, Boolean, BigInteger
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, relationship


class Base(DeclarativeBase):
    pass


class Strategy(Base):
    __tablename__ = "strategies"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(Text, nullable=False, unique=True)
    family = Column(Text, nullable=False)  # trend_following, mean_reversion, breakout
    lifecycle_stage = Column(Text, nullable=False, default="research")
    promoted_at = Column(DateTime(timezone=True))
    retired_at = Column(DateTime(timezone=True))
    retired_reason = Column(Text)
    backtest_sharpe = Column(Float)
    backtest_pf = Column(Float)
    backtest_wfe = Column(Float)
    backtest_sortino = Column(Float)
    live_sharpe = Column(Float)
    live_pf = Column(Float)
    live_sortino = Column(Float)
    mc_prob_profit = Column(Float)
    mc_risk_of_ruin = Column(Float)
    mc_mean_sharpe = Column(Float)
    cpcv_deflated_sharpe = Column(Float)
    cpcv_prob_of_loss = Column(Float)
    cpcv_mean_sharpe = Column(Float)
    best_overlay = Column(Text)
    overlay_results = Column(JSONB)
    meta_labeling_sharpe = Column(Float)
    pairs = Column(JSONB)  # ["EUR_USD", "GBP_USD", ...]
    parameters = Column(JSONB)  # {param: value}
    pair_parameters = Column(JSONB)  # {pair: {param: value}}
    pair_metrics = Column(JSONB)  # {pair: {sharpe, pf, trades, pnl}}
    pair_wfe = Column(JSONB)      # {pair: wfe_float}
    pair_mc = Column(JSONB)       # {pair: {prob_profit, risk_of_ruin, mean_sharpe}}
    pair_cpcv = Column(JSONB)     # {pair: {deflated_sharpe, prob_of_loss, mean_sharpe}}
    pair_fitness = Column(JSONB)  # {pair: {fitness, stage, updated_at}}

    # --- Fitness tracking ---
    fitness_score = Column(Float, default=0.0)
    best_ever_fitness = Column(Float, default=0.0)
    fitness_history = Column(JSONB, default=[])  # [{cycle, score, timestamp}]

    # --- Enhancement pipeline ---
    enhancement_stage = Column(Text, default="baseline")
    stagnant_cycles = Column(Integer, default=0)
    enhancements_applied = Column(JSONB, default=[])  # JSON log

    # --- Session/day optimisation ---
    best_session = Column(JSONB)   # {pair: session_window_name}
    best_days = Column(JSONB)      # {pair: [0,1,2,3,4]}

    # --- ML persistence ---
    ml_model_path = Column(Text)
    ml_threshold = Column(Float)

    # --- Versioning ---
    version = Column(Text, default="1.0.0")

    created_at = Column(DateTime(timezone=True), nullable=False,
                        default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime(timezone=True), nullable=False,
                        default=lambda: datetime.now(timezone.utc),
                        onupdate=lambda: datetime.now(timezone.utc))

    trades = relationship("Trade", back_populates="strategy")

    # --- JSON accessor methods ---
    # These maintain backward compatibility: callers use the same API,
    # but JSONB columns return native Python dicts/lists directly.

    def get_pairs(self) -> list[str]:
        return self.pairs if self.pairs else []

    def set_pairs(self, pairs: list[str]):
        self.pairs = pairs

    def get_parameters(self) -> dict:
        return self.parameters if self.parameters else {}

    def set_parameters(self, params: dict):
        self.parameters = params

    def get_pair_parameters(self, pair: str) -> dict:
        """Return params for a specific pair, falling back to global parameters."""
        all_pp = self.get_all_pair_parameters()
        if pair in all_pp:
            return {**self.get_parameters(), **all_pp[pair]}
        return self.get_parameters()

    def set_pair_parameters(self, pair: str, params: dict):
        """Set optimised parameters for a specific pair."""
        all_pp = self.get_all_pair_parameters()
        all_pp[pair] = params
        self.pair_parameters = all_pp

    def get_all_pair_parameters(self) -> dict:
        """Return full {pair: params} dict."""
        return dict(self.pair_parameters) if self.pair_parameters else {}

    def get_pair_metrics(self) -> dict:
        """Return {pair: {sharpe, pf, trades, pnl}} dict."""
        return dict(self.pair_metrics) if self.pair_metrics else {}

    def set_pair_metrics(self, metrics: dict):
        self.pair_metrics = metrics

    # --- Per-pair validation helpers ---

    def get_pair_wfe_map(self) -> dict[str, float]:
        """Return {pair: wfe_float} dict."""
        return dict(self.pair_wfe) if self.pair_wfe else {}

    def set_pair_wfe_entry(self, pair: str, wfe: float):
        """Set WFE for a specific pair."""
        m = self.get_pair_wfe_map()
        m[pair] = round(wfe, 4)
        self.pair_wfe = m

    def aggregate_pair_wfe(self) -> float:
        """Return mean WFE across all pairs (for scalar column)."""
        m = self.get_pair_wfe_map()
        return round(sum(m.values()) / len(m), 4) if m else 0.0

    def get_pair_mc_map(self) -> dict[str, dict]:
        """Return {pair: {prob_profit, risk_of_ruin, mean_sharpe}} dict."""
        return dict(self.pair_mc) if self.pair_mc else {}

    def set_pair_mc_entry(self, pair: str, mc_data: dict):
        """Set Monte Carlo results for a specific pair."""
        m = self.get_pair_mc_map()
        m[pair] = mc_data
        self.pair_mc = m

    def get_pair_cpcv_map(self) -> dict[str, dict]:
        """Return {pair: {deflated_sharpe, prob_of_loss, mean_sharpe}} dict."""
        return dict(self.pair_cpcv) if self.pair_cpcv else {}

    def set_pair_cpcv_entry(self, pair: str, cpcv_data: dict):
        """Set CPCV results for a specific pair."""
        m = self.get_pair_cpcv_map()
        m[pair] = cpcv_data
        self.pair_cpcv = m

    def aggregate_pair_cpcv(self) -> dict[str, float]:
        """Return aggregated CPCV metrics (mean across pairs)."""
        m = self.get_pair_cpcv_map()
        if not m:
            return {"deflated_sharpe": 0.0, "prob_of_loss": 1.0, "mean_sharpe": 0.0}
        n = len(m)
        return {
            "deflated_sharpe": round(sum(v.get("deflated_sharpe", 0.0) for v in m.values()) / n, 4),
            "prob_of_loss": round(sum(v.get("prob_of_loss", 1.0) for v in m.values()) / n, 4),
            "mean_sharpe": round(sum(v.get("mean_sharpe", 0.0) for v in m.values()) / n, 4),
        }

    # --- Per-pair fitness tracking ---

    def get_pair_fitness_map(self) -> dict[str, dict]:
        """Return {pair: {fitness, stage, updated_at}} dict."""
        return dict(self.pair_fitness) if self.pair_fitness else {}

    def set_pair_fitness_entry(self, pair: str, fitness: float, stage: str):
        """Store per-pair fitness after a stage evaluation."""
        m = self.get_pair_fitness_map()
        m[pair] = {
            "fitness": round(fitness, 4),
            "stage": stage,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        self.pair_fitness = m

    def aggregate_pair_fitness(self) -> float:
        """Return mean fitness across all pairs."""
        m = self.get_pair_fitness_map()
        if not m:
            return 0.0
        return round(sum(v["fitness"] for v in m.values()) / len(m), 4)

    def drop_pair(self, pair: str):
        """Remove a pair and all its per-pair data.

        Uses new objects (not in-place mutation) so SQLAlchemy reliably
        detects the change regardless of backend (JSONB vs JSON).
        """
        self.pairs = [p for p in self.get_pairs() if p != pair]

        # Clean pair_parameters
        pp = {k: v for k, v in self.get_all_pair_parameters().items() if k != pair}
        self.pair_parameters = pp or None

        # Clean pair_metrics
        pm = {k: v for k, v in self.get_pair_metrics().items() if k != pair}
        self.pair_metrics = pm or None

        # Clean pair_wfe
        wfe = {k: v for k, v in self.get_pair_wfe_map().items() if k != pair}
        self.pair_wfe = wfe or None

        # Clean pair_mc
        mc = {k: v for k, v in self.get_pair_mc_map().items() if k != pair}
        self.pair_mc = mc or None

        # Clean pair_cpcv
        cpcv = {k: v for k, v in self.get_pair_cpcv_map().items() if k != pair}
        self.pair_cpcv = cpcv or None

        # Clean pair_fitness
        pf = {k: v for k, v in self.get_pair_fitness_map().items() if k != pair}
        self.pair_fitness = pf or None

        # Clean best_session
        bs = {k: v for k, v in self.get_best_session().items() if k != pair}
        self.best_session = bs or None

        # Clean best_days
        bd = {k: v for k, v in self.get_best_days().items() if k != pair}
        self.best_days = bd or None

        # Clean overlay_results
        if self.overlay_results:
            try:
                ov = dict(self.overlay_results)
                for category in ov.values():
                    if isinstance(category, dict):
                        category.pop(pair, None)
                self.overlay_results = ov
            except (TypeError, AttributeError):
                pass

    def get_fitness_history(self) -> list[dict]:
        return list(self.fitness_history) if self.fitness_history else []

    def append_fitness(self, cycle: int, score: float):
        history = self.get_fitness_history()
        history.append({
            "cycle": cycle,
            "score": round(score, 4),
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
        # Keep last 100 entries
        self.fitness_history = history[-100:]

    def get_enhancements_applied(self) -> list[dict]:
        return list(self.enhancements_applied) if self.enhancements_applied else []

    def append_enhancement(self, entry: dict):
        enhancements = self.get_enhancements_applied()
        enhancements.append(entry)
        self.enhancements_applied = enhancements

    def get_best_session(self) -> dict:
        if not self.best_session:
            return {}
        if isinstance(self.best_session, str):
            return json.loads(self.best_session)
        if isinstance(self.best_session, dict):
            return self.best_session
        return {}

    def get_best_days(self) -> dict:
        if not self.best_days:
            return {}
        if isinstance(self.best_days, str):
            return json.loads(self.best_days)
        if isinstance(self.best_days, dict):
            return self.best_days
        return {}


class Trade(Base):
    __tablename__ = "trades"
    __table_args__ = (
        Index("idx_trades_pair_timestamp", "pair", "timestamp"),
        Index("idx_trades_strategy", "strategy_id"),
        Index("idx_trades_status", "status"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    timestamp = Column(DateTime(timezone=True), nullable=False,
                       default=lambda: datetime.now(timezone.utc))
    pair = Column(Text, nullable=False)
    direction = Column(Text, nullable=False)  # long, short
    entry_price = Column(Float, nullable=False)
    exit_price = Column(Float)
    stop_loss = Column(Float)
    take_profit = Column(Float)
    units = Column(Float)
    pnl = Column(Float)
    spread_at_entry = Column(Float)
    strategy_id = Column(Integer, ForeignKey("strategies.id"))
    regime = Column(Text)
    mfe = Column(Float)  # max favorable excursion
    mae = Column(Float)  # max adverse excursion
    status = Column(Text, default="open")  # open, closed, cancelled
    oanda_trade_id = Column(Text)
    closed_at = Column(DateTime(timezone=True))

    strategy = relationship("Strategy", back_populates="trades")


class Candle(Base):
    __tablename__ = "candles"

    # TimescaleDB requires the partition column (timestamp) in PK/unique indexes
    timestamp = Column(DateTime(timezone=True), primary_key=True, nullable=False)
    pair = Column(Text, primary_key=True, nullable=False)
    granularity = Column(Text, primary_key=True, nullable=False, default="M15")
    bid_open = Column(Float, nullable=False)
    bid_high = Column(Float, nullable=False)
    bid_low = Column(Float, nullable=False)
    bid_close = Column(Float, nullable=False)
    ask_open = Column(Float, nullable=False)
    ask_high = Column(Float, nullable=False)
    ask_low = Column(Float, nullable=False)
    ask_close = Column(Float, nullable=False)
    volume = Column(Integer, default=0)
    complete = Column(Boolean, default=True)


class Performance(Base):
    __tablename__ = "performance"
    __table_args__ = (
        Index("idx_performance_date_strategy", "date", "strategy_id"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    date = Column(DateTime(timezone=True), nullable=False)
    strategy_id = Column(Integer, ForeignKey("strategies.id"))
    pair = Column(Text)
    trades_count = Column(Integer, default=0)
    wins = Column(Integer, default=0)
    losses = Column(Integer, default=0)
    gross_pnl = Column(Float, default=0.0)
    net_pnl = Column(Float, default=0.0)
    sharpe_ratio = Column(Float)
    profit_factor = Column(Float)
    max_drawdown = Column(Float)
    win_rate = Column(Float)
    avg_win = Column(Float)
    avg_loss = Column(Float)
    expectancy = Column(Float)


class ResearchQueue(Base):
    __tablename__ = "research_queue"

    id = Column(Integer, primary_key=True, autoincrement=True)
    direction = Column(Text, nullable=False)
    priority = Column(Integer, default=5)
    status = Column(Text, default="pending")
    strategy_family = Column(Text)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    completed_at = Column(DateTime(timezone=True))
    result_notes = Column(Text)


class StrategyVersion(Base):
    __tablename__ = "strategy_versions"
    __table_args__ = (
        Index("idx_sv_name_version", "strategy_name", "version"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    strategy_name = Column(Text, nullable=False)
    version = Column(Text, nullable=False)
    code_snapshot = Column(Text)
    parameters = Column(JSONB)
    pair_parameters = Column(JSONB)
    fitness_score = Column(Float)
    enhancement_stage = Column(Text)
    enhancements_applied = Column(JSONB)
    best_session = Column(JSONB)
    best_overlay = Column(Text)
    ml_model_path = Column(Text)
    change_description = Column(Text)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class BacktestCache(Base):
    __tablename__ = "backtest_cache"

    id = Column(Integer, primary_key=True, autoincrement=True)
    cache_key = Column(Text, unique=True, nullable=False, index=True)
    strategy_name = Column(Text, nullable=False)
    fitness_score = Column(Float)
    sharpe = Column(Float)
    sortino = Column(Float)
    profit_factor = Column(Float)
    win_rate = Column(Float)
    trade_count = Column(Integer)
    max_drawdown = Column(Float)
    mc_prob_profit = Column(Float)
    mc_risk_of_ruin = Column(Float)
    result_json = Column(JSONB)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    data_timestamp = Column(DateTime(timezone=True))


class StrategyInsight(Base):
    __tablename__ = "strategy_insights"
    __table_args__ = (
        Index("idx_si_pair_indicator", "pair", "indicator"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    pair = Column(Text, nullable=False)
    indicator = Column(Text, nullable=False)
    strategy_family = Column(Text, nullable=False)
    avg_fitness_contribution = Column(Float, default=0.0)
    sample_count = Column(Integer, default=0)
    updated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class Notification(Base):
    __tablename__ = "notifications"

    id = Column(Integer, primary_key=True, autoincrement=True)
    title = Column(Text, nullable=False)
    body = Column(Text, nullable=False)
    priority = Column(Text, default="normal")
    category = Column(Text, nullable=False)
    read = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), nullable=False,
                        default=lambda: datetime.now(timezone.utc))


class ApprovalRequest(Base):
    __tablename__ = "approval_requests"

    id = Column(Integer, primary_key=True, autoincrement=True)
    action_type = Column(Text, nullable=False)
    strategy_id = Column(Integer, ForeignKey("strategies.id"))
    from_stage = Column(Text)
    to_stage = Column(Text)
    context_json = Column(JSONB)
    status = Column(Text, nullable=False, default="pending")
    created_at = Column(DateTime(timezone=True), nullable=False,
                        default=lambda: datetime.now(timezone.utc))
    resolved_at = Column(DateTime(timezone=True))
    resolved_by = Column(Text)

    strategy = relationship("Strategy")
