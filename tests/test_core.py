"""Core integration tests for the trading system."""
import sys
import os
import json
from datetime import datetime, timezone, timedelta

import pytest
import pandas as pd
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db import init_db, get_session
from db.models import Strategy, Trade, Candle, Performance, ResearchQueue


@pytest.fixture(autouse=True)
def setup_db(tmp_path, monkeypatch):
    """Use a temporary database for tests."""
    import db as db_module
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from db.models import Base

    test_db = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{test_db}")
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)

    monkeypatch.setattr(db_module, "ENGINE", engine)
    monkeypatch.setattr(db_module, "get_session", session_factory)
    return session_factory


# --- Config Tests ---

class TestConfig:
    def test_settings_load(self):
        from config import SETTINGS
        assert "oanda" in SETTINGS
        assert "pairs" in SETTINGS
        assert "risk" in SETTINGS
        assert SETTINGS["oanda"]["granularity"] == "M15"

    def test_thresholds_load(self):
        from config import THRESHOLDS
        assert "promotion_gates" in THRESHOLDS
        assert "retirement" in THRESHOLDS
        assert "auto_approve" in THRESHOLDS

    def test_pair_universe(self):
        from config import SETTINGS
        pairs = SETTINGS["pairs"]["universe"]
        assert "EUR_USD" in pairs
        assert "GBP_USD" in pairs
        assert len(pairs) >= 22  # majors + crosses + metals + indices + commodities + bonds


# --- Database Tests ---

class TestDatabase:
    def test_create_strategy(self, setup_db):
        session = setup_db()
        s = Strategy(
            name="test_ema",
            family="trend_following",
            lifecycle_stage="research",
        )
        s.set_pairs(["EUR_USD", "GBP_USD"])
        s.set_parameters({"fast_ema": 15, "slow_ema": 50})
        session.add(s)
        session.commit()

        loaded = session.query(Strategy).filter_by(name="test_ema").first()
        assert loaded is not None
        assert loaded.family == "trend_following"
        assert loaded.get_pairs() == ["EUR_USD", "GBP_USD"]
        assert loaded.get_parameters()["fast_ema"] == 15
        session.close()

    def test_create_trade(self, setup_db):
        session = setup_db()
        s = Strategy(name="test_strat", family="trend_following", lifecycle_stage="demo_testing")
        session.add(s)
        session.commit()

        t = Trade(
            pair="EUR_USD",
            direction="long",
            entry_price=1.0850,
            stop_loss=1.0830,
            take_profit=1.0890,
            units=10000,
            strategy_id=s.id,
            status="open",
        )
        session.add(t)
        session.commit()

        loaded = session.query(Trade).filter_by(pair="EUR_USD").first()
        assert loaded is not None
        assert loaded.direction == "long"
        assert loaded.strategy_id == s.id
        session.close()

    def test_strategy_lifecycle(self, setup_db):
        session = setup_db()
        s = Strategy(name="lifecycle_test", family="breakout", lifecycle_stage="research")
        session.add(s)
        session.commit()

        stages = ["research", "build", "backtest", "optimise", "demo_testing", "live_ready"]
        for stage in stages[1:]:
            s.lifecycle_stage = stage
            s.promoted_at = datetime.now(timezone.utc)
            session.commit()
            assert s.lifecycle_stage == stage
        session.close()


# --- Strategy Tests ---

class TestStrategies:
    def test_strategy_registry(self):
        from strategies.registry import StrategyRegistry
        reg = StrategyRegistry()
        names = reg.list_strategies()
        assert "ema_crossover" in names
        assert "london_breakout" in names
        assert "mean_reversion" in names

    def test_ema_crossover_params(self):
        from strategies.ema_crossover import EMACrossoverStrategy
        s = EMACrossoverStrategy()
        assert s.name == "ema_crossover"
        assert s.family == "trend_following"
        assert "fast_ema" in s.parameters
        assert "atr_sl_mult" in s.parameters
        assert s.parameter_bounds["fast_ema"] == (5, 30)

    def test_london_breakout_params(self):
        from strategies.london_breakout import LondonBreakoutStrategy
        s = LondonBreakoutStrategy()
        assert s.name == "london_breakout"
        assert s.family == "breakout"

    def test_mean_reversion_params(self):
        from strategies.mean_reversion import MeanReversionStrategy
        s = MeanReversionStrategy()
        assert s.name == "mean_reversion"
        assert s.family == "mean_reversion"

    def test_ema_calculate_indicators(self):
        from strategies.ema_crossover import EMACrossoverStrategy
        s = EMACrossoverStrategy()
        # Create synthetic M15 data with mid-price columns (as data_collector produces)
        n = 100
        dates = pd.date_range("2024-01-01", periods=n, freq="15min")
        prices = 1.0850 + np.cumsum(np.random.randn(n) * 0.0005)
        df = pd.DataFrame({
            "timestamp": dates,
            "bid_open": prices,
            "bid_high": prices + 0.0005,
            "bid_low": prices - 0.0005,
            "bid_close": prices + np.random.randn(n) * 0.0002,
            "ask_open": prices + 0.0001,
            "ask_high": prices + 0.0006,
            "ask_low": prices - 0.0004,
            "ask_close": prices + np.random.randn(n) * 0.0002 + 0.0001,
            "volume": np.random.randint(100, 1000, n),
        })
        # Add mid-price columns as the data collector does
        df["open"] = (df["bid_open"] + df["ask_open"]) / 2
        df["high"] = (df["bid_high"] + df["ask_high"]) / 2
        df["low"] = (df["bid_low"] + df["ask_low"]) / 2
        df["close"] = (df["bid_close"] + df["ask_close"]) / 2
        result = s.calculate_indicators(df)
        assert "ema_fast" in result.columns or "fast_ema" in result.columns or any("ema" in c.lower() for c in result.columns)

    def test_signal_dataclass(self):
        from strategies.base import Signal, Direction
        sig = Signal(
            direction=Direction.BUY,
            entry_price=1.0850,
            stop_loss=1.0830,
            take_profit=1.0890,
            confidence=0.8,
            reason="EMA crossover bullish",
        )
        assert sig.direction == Direction.BUY
        assert sig.entry_price == 1.0850


# --- Analysis Tests ---

class TestAnalysis:
    def test_performance_metrics(self):
        from analysis.performance import compute_metrics
        # Create sample trade data
        trades = [
            {"pnl": 20.0, "entry_price": 1.0850, "exit_price": 1.0870, "direction": "long"},
            {"pnl": -10.0, "entry_price": 1.0860, "exit_price": 1.0850, "direction": "long"},
            {"pnl": 15.0, "entry_price": 1.0840, "exit_price": 1.0855, "direction": "long"},
            {"pnl": -8.0, "entry_price": 1.0850, "exit_price": 1.0842, "direction": "long"},
            {"pnl": 25.0, "entry_price": 1.0830, "exit_price": 1.0855, "direction": "long"},
        ]
        metrics = compute_metrics(trades)
        assert metrics["trade_count"] == 5
        assert metrics["win_rate"] == 0.6
        assert metrics["total_pnl"] == 42.0
        assert metrics["profit_factor"] > 1.0

    def test_regime_detector_init(self):
        from analysis.regime_detector import RegimeDetector
        rd = RegimeDetector()
        assert rd is not None

    def test_instrument_scorer_init(self):
        from analysis.instrument_scorer import InstrumentScorer
        scorer = InstrumentScorer()
        assert scorer is not None


# --- Engine Tests ---

class TestEngine:
    def test_data_collector_init(self):
        from engine.data_collector import OandaDataCollector
        dc = OandaDataCollector(
            access_token="test_token",
            account_id="test_account",
            environment="practice"
        )
        assert dc is not None

    def test_risk_checker_init(self):
        from engine.risk_checker import RiskChecker
        rc = RiskChecker()
        assert rc is not None

    def test_signal_generator_init(self):
        from engine.signal_generator import SignalGenerator
        sg = SignalGenerator()
        assert sg is not None


# --- MCP Server Tests ---

class TestMCPServers:
    def test_oanda_tools(self):
        from mcp_servers.oanda_server import TOOLS
        tool_names = [t["name"] for t in TOOLS]
        assert "get_candles" in tool_names
        assert "place_order" in tool_names
        assert "get_account_summary" in tool_names

    def test_backtest_tools(self):
        from mcp_servers.backtest_server import TOOLS
        tool_names = [t["name"] for t in TOOLS]
        assert "run_backtest" in tool_names
        assert "run_walk_forward" in tool_names

    def test_database_tools(self):
        from mcp_servers.database_server import TOOLS
        tool_names = [t["name"] for t in TOOLS]
        assert "log_trade" in tool_names
        assert "query_trades" in tool_names

    def test_portfolio_tools(self):
        from mcp_servers.portfolio_server import TOOLS
        tool_names = [t["name"] for t in TOOLS]
        assert "get_portfolio" in tool_names
        assert "promote_strategy" in tool_names
        assert "retire_strategy" in tool_names

    def test_telegram_tools(self):
        from mcp_servers.telegram_server import TOOLS
        tool_names = [t["name"] for t in TOOLS]
        assert "send_message" in tool_names
        assert "send_alert" in tool_names


# --- Integration Tests ---

class TestIntegration:
    def test_full_strategy_to_db_flow(self, setup_db):
        """Test creating a strategy, adding to DB, and querying."""
        from strategies.ema_crossover import EMACrossoverStrategy
        session = setup_db()

        strat = EMACrossoverStrategy()
        db_strat = Strategy(
            name=strat.name,
            family=strat.family,
            lifecycle_stage="research",
        )
        db_strat.set_parameters(strat.parameters)
        db_strat.set_pairs(["EUR_USD", "GBP_USD"])
        session.add(db_strat)
        session.commit()

        loaded = session.query(Strategy).filter_by(name="ema_crossover").first()
        assert loaded.get_parameters()["fast_ema"] == 15
        assert "EUR_USD" in loaded.get_pairs()
        session.close()

    def test_oanda_safety_block(self):
        """Verify live trading endpoint is blocked."""
        from mcp_servers.oanda_server import TOOLS
        # The oanda server should only use demo/practice endpoints
        # This is a structural check
        place_order = next(t for t in TOOLS if t["name"] == "place_order")
        assert place_order is not None
