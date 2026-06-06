"""Tests for strategy versioning."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import json
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from db.models import Base, Strategy, StrategyVersion
from analysis.strategy_versioner import (
    snapshot_version, rollback_to_version, rollback_to_best,
    get_version_history, prune_versions, bump_version,
)


@pytest.fixture
def db_session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    return Session()


@pytest.fixture
def strategy_file(tmp_path):
    code = 'class FakeStrategy:\n    name = "fake"\n'
    path = tmp_path / "strategies" / "fake.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(code)
    return path


class TestBumpVersion:
    def test_minor_bump(self):
        assert bump_version("1.0.0", "minor") == "1.1.0"

    def test_major_bump(self):
        assert bump_version("1.2.3", "major") == "2.0.0"

    def test_patch_bump(self):
        assert bump_version("1.0.0", "patch") == "1.0.1"


class TestSnapshotVersion:
    def test_creates_version_record(self, db_session, strategy_file):
        strat = Strategy(
            name="fake", family="test", lifecycle_stage="backtest",
            parameters=json.dumps({"a": 1}), fitness_score=0.5, version="1.0.0",
        )
        db_session.add(strat)
        db_session.commit()

        new_ver = snapshot_version(
            db_session, "fake", "minor", "Test change",
            strategy_dir=strategy_file.parent,
        )
        assert new_ver == "1.1.0"

        versions = db_session.query(StrategyVersion).filter_by(strategy_name="fake").all()
        assert len(versions) == 1
        assert versions[0].code_snapshot == strategy_file.read_text()
        assert versions[0].change_description == "Test change"


class TestRollback:
    def test_rollback_restores_code_and_params(self, db_session, strategy_file):
        original_code = strategy_file.read_text()
        strat = Strategy(
            name="fake", family="test", lifecycle_stage="backtest",
            parameters=json.dumps({"a": 1}), fitness_score=0.5, version="1.0.0",
        )
        db_session.add(strat)
        db_session.commit()

        # Snapshot v1.0.0
        snapshot_version(db_session, "fake", "minor", "v1.1",
                        strategy_dir=strategy_file.parent)

        # Modify file and params
        strategy_file.write_text("class FakeStrategy:\n    name = 'fake_v2'\n")
        strat.set_parameters({"a": 99})
        strat.version = "1.1.0"
        db_session.commit()

        # Rollback to 1.1.0 snapshot (which captured the original code)
        ok = rollback_to_version(db_session, "fake", "1.1.0",
                                strategy_dir=strategy_file.parent)
        assert ok is True
        assert strategy_file.read_text() == original_code
        db_session.refresh(strat)
        assert strat.get_parameters() == {"a": 1}


class TestPrune:
    def test_prune_keeps_n_versions(self, db_session, strategy_file):
        strat = Strategy(
            name="fake", family="test", lifecycle_stage="backtest",
            parameters=json.dumps({"a": 1}), fitness_score=0.5, version="1.0.0",
        )
        db_session.add(strat)
        db_session.commit()

        for i in range(15):
            snapshot_version(db_session, "fake", "patch", f"change {i}",
                           strategy_dir=strategy_file.parent)

        prune_versions(db_session, "fake", keep=10)
        remaining = db_session.query(StrategyVersion).filter_by(strategy_name="fake").count()
        assert remaining == 10
