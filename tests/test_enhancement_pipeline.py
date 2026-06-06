"""Tests for the enhancement pipeline."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import json
import pytest
from unittest.mock import patch, MagicMock
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy import JSON
from db.models import Base, Strategy
from analysis.enhancement_pipeline import (
    EnhancementPipeline,
    STAGE_ORDER,
    RETIREMENT_STAGNANT_CYCLES,
    RETIREMENT_FITNESS_FLOOR,
)


@pytest.fixture
def db_session(tmp_path):
    # SQLite doesn't support JSONB — remap to JSON for tests
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()

    # Patch JSONB columns to use JSON (SQLite-compatible)
    for table in Base.metadata.tables.values():
        for col in table.columns:
            if isinstance(col.type, JSONB):
                col.type = JSON()

    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    return Session()


@pytest.fixture
def test_strategy(db_session):
    strat = Strategy(
        name="test_strat", family="trend_following",
        lifecycle_stage="backtest",
        parameters={"fast_ema": 15, "atr_sl_mult": 1.5, "atr_tp_mult": 2.5},
        pairs=["EUR_USD"],
        fitness_score=0.3, enhancement_stage="baseline",
        stagnant_cycles=0, version="1.0.0",
    )
    db_session.add(strat)
    db_session.commit()
    return strat


class TestStageOrder:
    def test_stage_sequence(self):
        assert STAGE_ORDER == [
            "baseline", "param_optimize", "session_optimize",
            "add_confluence", "regime_filter", "meta_label", "walk_forward",
            "cpcv_validate",
        ]

    def test_next_stage(self):
        pipeline = EnhancementPipeline.__new__(EnhancementPipeline)
        assert pipeline._next_stage("baseline") == "param_optimize"
        assert pipeline._next_stage("walk_forward") == "cpcv_validate"
        assert pipeline._next_stage("cpcv_validate") == "param_optimize"  # loops back


class TestRetirementDecision:
    def test_stagnant_retirement_at_cpcv(self, db_session, test_strategy):
        """Stagnation retirement only fires at cpcv_validate stage."""
        test_strategy.stagnant_cycles = RETIREMENT_STAGNANT_CYCLES
        test_strategy.enhancement_stage = "cpcv_validate"
        db_session.commit()

        pipeline = EnhancementPipeline(db_session)
        should_retire, reason = pipeline.check_retirement(test_strategy)
        assert should_retire is True
        assert "stagnant" in reason.lower()

    def test_stagnant_not_retired_mid_pipeline(self, db_session, test_strategy):
        """Stagnation must NOT retire at intermediate stages."""
        test_strategy.stagnant_cycles = RETIREMENT_STAGNANT_CYCLES + 5
        test_strategy.enhancement_stage = "regime_filter"
        db_session.commit()

        pipeline = EnhancementPipeline(db_session)
        should_retire, reason = pipeline.check_retirement(test_strategy)
        assert should_retire is False

    def test_fitness_floor_retirement(self, db_session, test_strategy):
        test_strategy.fitness_score = 0.1
        test_strategy.enhancement_stage = "cpcv_validate"
        db_session.commit()

        pipeline = EnhancementPipeline(db_session)
        should_retire, reason = pipeline.check_retirement(test_strategy)
        assert should_retire is True
        assert "fitness" in reason.lower()

    def test_mid_pipeline_not_retired_on_floor(self, db_session, test_strategy):
        test_strategy.fitness_score = 0.05
        test_strategy.enhancement_stage = "regime_filter"
        db_session.commit()

        pipeline = EnhancementPipeline(db_session)
        should_retire, reason = pipeline.check_retirement(test_strategy)
        assert should_retire is False

    def test_healthy_strategy_not_retired(self, db_session, test_strategy):
        test_strategy.fitness_score = 0.5
        test_strategy.stagnant_cycles = 1
        test_strategy.enhancement_stage = "cpcv_validate"
        db_session.commit()

        pipeline = EnhancementPipeline(db_session)
        should_retire, reason = pipeline.check_retirement(test_strategy)
        assert should_retire is False


class TestPerPairStorage:
    """Verify per-pair WFE, MC, and CPCV are stored individually, not overwritten."""

    def test_pair_wfe_stored_individually(self, db_session, test_strategy):
        test_strategy.set_pair_wfe_entry("EUR_USD", 0.65)
        test_strategy.set_pair_wfe_entry("GBP_USD", 0.42)
        db_session.commit()

        wfe_map = test_strategy.get_pair_wfe_map()
        assert wfe_map["EUR_USD"] == 0.65
        assert wfe_map["GBP_USD"] == 0.42

    def test_pair_wfe_not_overwritten(self, db_session, test_strategy):
        """Second pair must not overwrite first pair's WFE."""
        test_strategy.set_pair_wfe_entry("EUR_USD", 0.70)
        test_strategy.set_pair_wfe_entry("GBP_USD", 0.35)
        db_session.commit()

        wfe_map = test_strategy.get_pair_wfe_map()
        assert len(wfe_map) == 2
        assert wfe_map["EUR_USD"] == 0.70  # Must still be there

    def test_aggregate_wfe_is_mean(self, db_session, test_strategy):
        test_strategy.set_pair_wfe_entry("EUR_USD", 0.60)
        test_strategy.set_pair_wfe_entry("GBP_USD", 0.40)
        assert test_strategy.aggregate_pair_wfe() == 0.50

    def test_pair_mc_stored_individually(self, db_session, test_strategy):
        test_strategy.set_pair_mc_entry("EUR_USD", {
            "prob_profit": 0.75, "risk_of_ruin": 0.05, "mean_sharpe": 1.2})
        test_strategy.set_pair_mc_entry("GBP_USD", {
            "prob_profit": 0.60, "risk_of_ruin": 0.20, "mean_sharpe": 0.8})
        db_session.commit()

        mc_map = test_strategy.get_pair_mc_map()
        assert mc_map["EUR_USD"]["risk_of_ruin"] == 0.05
        assert mc_map["GBP_USD"]["risk_of_ruin"] == 0.20

    def test_pair_cpcv_stored_individually(self, db_session, test_strategy):
        test_strategy.set_pair_cpcv_entry("EUR_USD", {
            "deflated_sharpe": 0.5, "prob_of_loss": 0.20, "mean_sharpe": 0.9})
        test_strategy.set_pair_cpcv_entry("GBP_USD", {
            "deflated_sharpe": 0.1, "prob_of_loss": 0.55, "mean_sharpe": 0.3})
        db_session.commit()

        cpcv_map = test_strategy.get_pair_cpcv_map()
        assert cpcv_map["EUR_USD"]["prob_of_loss"] == 0.20
        assert cpcv_map["GBP_USD"]["prob_of_loss"] == 0.55

    def test_aggregate_cpcv(self, db_session, test_strategy):
        test_strategy.set_pair_cpcv_entry("EUR_USD", {
            "deflated_sharpe": 0.6, "prob_of_loss": 0.20, "mean_sharpe": 1.0})
        test_strategy.set_pair_cpcv_entry("GBP_USD", {
            "deflated_sharpe": 0.2, "prob_of_loss": 0.60, "mean_sharpe": 0.4})

        agg = test_strategy.aggregate_pair_cpcv()
        assert agg["deflated_sharpe"] == 0.4
        assert agg["prob_of_loss"] == 0.4
        assert agg["mean_sharpe"] == 0.7


class TestPairDrop:
    """Verify pair-drop logic: failing pair removed, strategy survives."""

    @pytest.fixture
    def multi_pair_strategy(self, db_session):
        strat = Strategy(
            name="multi_strat", family="trend_following",
            lifecycle_stage="backtest",
            parameters={"fast_ema": 15},
            pairs=["EUR_USD", "GBP_USD", "AUD_USD"],
            pair_parameters={
                "EUR_USD": {"fast_ema": 12},
                "GBP_USD": {"fast_ema": 18},
                "AUD_USD": {"fast_ema": 14},
            },
            fitness_score=0.5, enhancement_stage="walk_forward",
            stagnant_cycles=0, version="1.0.0",
        )
        strat.set_pair_wfe_entry("EUR_USD", 0.65)
        strat.set_pair_wfe_entry("GBP_USD", 0.30)
        strat.set_pair_wfe_entry("AUD_USD", 0.55)
        strat.set_pair_mc_entry("GBP_USD", {
            "prob_profit": 0.40, "risk_of_ruin": 0.35, "mean_sharpe": 0.2})
        db_session.add(strat)
        db_session.commit()
        return strat

    def test_drop_pair_removes_from_pairs_list(self, db_session, multi_pair_strategy):
        pipeline = EnhancementPipeline(db_session)
        retired = pipeline._drop_pair(
            multi_pair_strategy, "GBP_USD", "MC risk of ruin too high")

        assert retired is False
        assert "GBP_USD" not in multi_pair_strategy.get_pairs()
        assert "EUR_USD" in multi_pair_strategy.get_pairs()
        assert "AUD_USD" in multi_pair_strategy.get_pairs()

    def test_drop_pair_cleans_pair_parameters(self, db_session, multi_pair_strategy):
        pipeline = EnhancementPipeline(db_session)
        pipeline._drop_pair(multi_pair_strategy, "GBP_USD", "test")

        pp = multi_pair_strategy.get_all_pair_parameters()
        assert "GBP_USD" not in pp
        assert "EUR_USD" in pp

    def test_drop_pair_cleans_wfe(self, db_session, multi_pair_strategy):
        pipeline = EnhancementPipeline(db_session)
        pipeline._drop_pair(multi_pair_strategy, "GBP_USD", "test")

        wfe = multi_pair_strategy.get_pair_wfe_map()
        assert "GBP_USD" not in wfe
        assert wfe["EUR_USD"] == 0.65

    def test_drop_pair_removes_ml_model(self, db_session, multi_pair_strategy, tmp_path):
        # Create a dummy ML model file at the expected path
        from unittest.mock import patch
        from pathlib import Path

        models_dir = tmp_path / "models"
        models_dir.mkdir()
        model_file = models_dir / "multi_strat_GBP_USD_meta.pkl"
        model_file.write_bytes(b"dummy")
        assert model_file.exists()

        pipeline = EnhancementPipeline(db_session)
        # Patch Path(__file__).parent.parent to point to tmp_path
        with patch("analysis.enhancement_pipeline.Path") as mock_path:
            mock_path.return_value = mock_path
            mock_path.__truediv__ = Path.__truediv__
            # Make Path(__file__).parent.parent resolve to tmp_path
            mock_file = mock_path().__class__
            mock_path.return_value.parent = type("P", (), {"parent": tmp_path})()
            # Simpler approach: just patch the specific path resolution
            mock_path.side_effect = lambda x: Path(x)
            mock_path.__class__ = Path
            # Reset and use a clean approach

        # Direct approach: patch at the model_path construction
        real_model_dir = Path(__file__).resolve().parent.parent / "models"
        real_model_dir.mkdir(exist_ok=True)
        real_model_file = real_model_dir / "multi_strat_GBP_USD_meta.pkl"
        real_model_file.write_bytes(b"dummy")

        try:
            pipeline._drop_pair(multi_pair_strategy, "GBP_USD", "test")
            assert not real_model_file.exists(), "ML model file should be deleted"
        finally:
            # Clean up in case test fails
            if real_model_file.exists():
                real_model_file.unlink()

    def test_drop_pair_handles_missing_ml_model(self, db_session, multi_pair_strategy):
        """drop_pair should not error when no ML model file exists."""
        pipeline = EnhancementPipeline(db_session)
        # Should not raise — model file doesn't exist
        pipeline._drop_pair(multi_pair_strategy, "GBP_USD", "test")
        assert "GBP_USD" not in multi_pair_strategy.get_pairs()

    def test_drop_pair_cleans_mc(self, db_session, multi_pair_strategy):
        pipeline = EnhancementPipeline(db_session)
        pipeline._drop_pair(multi_pair_strategy, "GBP_USD", "test")

        mc = multi_pair_strategy.get_pair_mc_map()
        assert "GBP_USD" not in mc

    def test_drop_all_pairs_retires_strategy(self, db_session, multi_pair_strategy):
        pipeline = EnhancementPipeline(db_session)
        pipeline._drop_pair(multi_pair_strategy, "EUR_USD", "test")
        pipeline._drop_pair(multi_pair_strategy, "GBP_USD", "test")
        retired = pipeline._drop_pair(multi_pair_strategy, "AUD_USD", "test")

        assert retired is True
        assert multi_pair_strategy.lifecycle_stage == "retired"

    def test_strategy_not_retired_with_surviving_pairs(self, db_session, multi_pair_strategy):
        pipeline = EnhancementPipeline(db_session)
        pipeline._drop_pair(multi_pair_strategy, "GBP_USD", "MC risk too high")

        assert multi_pair_strategy.lifecycle_stage == "backtest"  # unchanged
        assert len(multi_pair_strategy.get_pairs()) == 2


class TestPerPairFitnessTracking:
    """Verify per-pair fitness storage and aggregation."""

    def test_set_and_get_pair_fitness(self, db_session, test_strategy):
        test_strategy.set_pair_fitness_entry("EUR_USD", 0.45, "param_optimize")
        test_strategy.set_pair_fitness_entry("GBP_USD", 0.35, "param_optimize")
        db_session.commit()

        m = test_strategy.get_pair_fitness_map()
        assert m["EUR_USD"]["fitness"] == 0.45
        assert m["EUR_USD"]["stage"] == "param_optimize"
        assert m["GBP_USD"]["fitness"] == 0.35

    def test_aggregate_pair_fitness(self, db_session, test_strategy):
        test_strategy.set_pair_fitness_entry("EUR_USD", 0.60, "baseline")
        test_strategy.set_pair_fitness_entry("GBP_USD", 0.40, "baseline")
        assert test_strategy.aggregate_pair_fitness() == 0.50

    def test_aggregate_empty_returns_zero(self, db_session, test_strategy):
        assert test_strategy.aggregate_pair_fitness() == 0.0

    def test_drop_pair_cleans_fitness(self, db_session, test_strategy):
        test_strategy.set_pairs(["EUR_USD", "GBP_USD"])
        test_strategy.set_pair_fitness_entry("EUR_USD", 0.5, "baseline")
        test_strategy.set_pair_fitness_entry("GBP_USD", 0.3, "baseline")
        db_session.commit()

        test_strategy.drop_pair("GBP_USD")
        pf = test_strategy.get_pair_fitness_map()
        assert "GBP_USD" not in pf
        assert "EUR_USD" in pf


class TestPerPairDropoutGates:
    """Verify per-pair dropout gates at each stage."""

    def test_should_drop_below_threshold(self, db_session, test_strategy):
        pipeline = EnhancementPipeline(db_session)
        # param_optimize gate is min_fitness: 0.05
        assert pipeline._should_drop_pair("param_optimize", 0.02, test_strategy, "EUR_USD") is True

    def test_should_not_drop_above_threshold(self, db_session, test_strategy):
        pipeline = EnhancementPipeline(db_session)
        assert pipeline._should_drop_pair("param_optimize", 0.10, test_strategy, "EUR_USD") is False

    def test_progressive_thresholds(self, db_session, test_strategy):
        pipeline = EnhancementPipeline(db_session)
        # 0.08 passes param_optimize (0.05) but fails session_optimize (0.10)
        assert pipeline._should_drop_pair("param_optimize", 0.08, test_strategy, "EUR_USD") is False
        assert pipeline._should_drop_pair("session_optimize", 0.08, test_strategy, "EUR_USD") is True

    def test_walk_forward_no_fitness_gate(self, db_session, test_strategy):
        """walk_forward uses its own MC-based gate, not the fitness gate."""
        pipeline = EnhancementPipeline(db_session)
        # walk_forward has no min_fitness key, so fitness gate should not fire
        assert pipeline._should_drop_pair("walk_forward", 0.01, test_strategy, "EUR_USD") is False


class TestFitnessTracking:
    def test_improvement_resets_stagnation(self, db_session, test_strategy):
        test_strategy.stagnant_cycles = 3
        test_strategy.fitness_score = 0.3
        db_session.commit()

        pipeline = EnhancementPipeline(db_session)
        pipeline._record_fitness(test_strategy, new_fitness=0.5, cycle=1)
        assert test_strategy.stagnant_cycles == 0
        assert test_strategy.fitness_score == 0.5
        assert test_strategy.best_ever_fitness == 0.5

    def test_no_improvement_increments_stagnation(self, db_session, test_strategy):
        test_strategy.stagnant_cycles = 2
        test_strategy.fitness_score = 0.3
        db_session.commit()

        pipeline = EnhancementPipeline(db_session)
        pipeline._record_fitness(test_strategy, new_fitness=0.3, cycle=1)
        assert test_strategy.stagnant_cycles == 3
