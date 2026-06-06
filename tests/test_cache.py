"""Tests for backtest result caching."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import json
import pytest
from datetime import datetime, timezone, timedelta
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from db.models import Base, BacktestCache
from analysis.cache import make_cache_key, get_cached, store_cache, invalidate_stale


@pytest.fixture
def db_session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    return Session()


class TestCacheKey:
    def test_same_inputs_same_key(self):
        k1 = make_cache_key("ema", {"a": 1}, "datahash1", {"regime": True})
        k2 = make_cache_key("ema", {"a": 1}, "datahash1", {"regime": True})
        assert k1 == k2

    def test_different_params_different_key(self):
        k1 = make_cache_key("ema", {"a": 1}, "datahash1", {})
        k2 = make_cache_key("ema", {"a": 2}, "datahash1", {})
        assert k1 != k2


class TestStoreAndGet:
    def test_store_then_get(self, db_session):
        key = make_cache_key("test_strat", {"x": 1}, "hash123", {})
        result = {
            "sharpe": 1.5, "sortino": 2.0, "profit_factor": 1.3,
            "win_rate": 0.55, "trade_count": 100, "max_drawdown": 0.08,
            "mc_prob_profit": 0.7, "mc_risk_of_ruin": 0.05,
            "fitness_score": 0.65,
        }
        store_cache(db_session, key, "test_strat", result)

        cached = get_cached(db_session, key)
        assert cached is not None
        assert cached["sharpe"] == 1.5
        assert cached["fitness_score"] == 0.65

    def test_get_missing_returns_none(self, db_session):
        assert get_cached(db_session, "nonexistent") is None


class TestInvalidate:
    def test_invalidate_removes_old_entries(self, db_session):
        key = make_cache_key("old", {}, "oldhash", {})
        store_cache(db_session, key, "old", {"sharpe": 0.5, "fitness_score": 0.3})

        # Set data_timestamp to old
        entry = db_session.query(BacktestCache).filter_by(cache_key=key).first()
        entry.data_timestamp = datetime.now(timezone.utc) - timedelta(hours=2)
        db_session.commit()

        invalidate_stale(db_session, datetime.now(timezone.utc) - timedelta(hours=1))
        assert get_cached(db_session, key) is None
