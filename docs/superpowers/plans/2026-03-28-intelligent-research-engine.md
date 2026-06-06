# Intelligent Research Engine Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the static research loop with a progressive enhancement pipeline that auto-retires stagnant strategies, versions code changes, caches backtests, uses ML/session/regime overlays cumulatively, and learns across strategies.

**Architecture:** Seven-stage enhancement pipeline per strategy (baseline → param optimize → session optimize → add confluence → regime filter → meta-label → walk-forward). Each research cycle advances one strategy one stage. Composite fitness score (Sharpe/Sortino/PF/MC) drives all decisions. Strategy versioning enables rollback on regression. Cross-strategy insights inform new strategy creation.

**Tech Stack:** Python 3.11+, SQLAlchemy (SQLite), FastAPI, React/TypeScript (Vite), LightGBM, Optuna, structlog

---

## File Map

### New files:
| File | Responsibility |
|------|---------------|
| `analysis/fitness.py` | Composite fitness score computation |
| `analysis/enhancement_pipeline.py` | 7-stage pipeline orchestrator |
| `analysis/strategy_versioner.py` | Version snapshots, rollback, pruning |
| `analysis/cache.py` | Backtest result caching |
| `tests/test_fitness.py` | Tests for fitness scoring |
| `tests/test_enhancement_pipeline.py` | Tests for pipeline stages |
| `tests/test_versioner.py` | Tests for versioning |
| `tests/test_cache.py` | Tests for caching |

### Modified files:
| File | Changes |
|------|---------|
| `db/models.py` | Add new fields to Strategy, add StrategyVersion/BacktestCache/StrategyInsight tables |
| `supervisor.py` | Rewrite `run_research_engine()` and `run_daily_cycle()` |
| `config/thresholds.yaml` | Add fitness-based promotion gates |
| `api/routers/strategies.py` | Expose new fields, version history, revive endpoint |
| `api/schemas.py` | Add new response schemas |
| `frontend/src/types/index.ts` | Add new Strategy fields, StrategyVersion type |
| `frontend/src/api/hooks.ts` | Add version history + revive hooks |
| `frontend/src/pages/Strategies.tsx` | Add fitness score, enhancement stage columns |
| `frontend/src/pages/StrategyDetail.tsx` | Add fitness history, version history, enhancement log, revive |

---

## Task 1: DB Schema — New Fields on Strategy

**Files:**
- Modify: `db/models.py`
- Test: `tests/test_core.py`

- [ ] **Step 1: Add new columns to Strategy model**

In `db/models.py`, add these columns to the `Strategy` class after the existing `pair_parameters` field:

```python
    # --- Fitness tracking ---
    fitness_score = Column(Float, default=0.0)
    best_ever_fitness = Column(Float, default=0.0)
    fitness_history = Column(Text, default="[]")  # JSON: [{cycle, score, timestamp}]

    # --- Enhancement pipeline ---
    enhancement_stage = Column(Text, default="baseline")
    stagnant_cycles = Column(Integer, default=0)
    enhancements_applied = Column(Text, default="[]")  # JSON log

    # --- Session/day optimisation ---
    best_session = Column(Text)   # JSON: {pair: session_window_name}
    best_days = Column(Text)      # JSON: {pair: [0,1,2,3,4]}

    # --- ML persistence ---
    ml_model_path = Column(Text)
    ml_threshold = Column(Float)

    # --- Versioning ---
    version = Column(Text, default="1.0.0")
```

Note: The `version` column already exists on some strategies as a class attribute but not as a DB column. Add it as a DB column.

Also add helper methods:

```python
    def get_fitness_history(self) -> list[dict]:
        return json.loads(self.fitness_history) if self.fitness_history else []

    def append_fitness(self, cycle: int, score: float):
        history = self.get_fitness_history()
        history.append({
            "cycle": cycle,
            "score": round(score, 4),
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
        # Keep last 100 entries
        self.fitness_history = json.dumps(history[-100:])

    def get_enhancements_applied(self) -> list[dict]:
        return json.loads(self.enhancements_applied) if self.enhancements_applied else []

    def append_enhancement(self, entry: dict):
        enhancements = self.get_enhancements_applied()
        enhancements.append(entry)
        self.enhancements_applied = json.dumps(enhancements)

    def get_best_session(self) -> dict:
        return json.loads(self.best_session) if self.best_session else {}

    def get_best_days(self) -> dict:
        return json.loads(self.best_days) if self.best_days else {}
```

- [ ] **Step 2: Run existing tests to verify no breakage**

Run: `cd /home/david/oanda_self_improvement && python -m pytest tests/test_core.py -v`
Expected: All existing tests pass (new nullable columns don't break existing rows)

- [ ] **Step 3: Commit**

```bash
git add db/models.py
git commit -m "feat(db): add fitness tracking, enhancement pipeline, and versioning fields to Strategy"
```

---

## Task 2: DB Schema — New Tables

**Files:**
- Modify: `db/models.py`
- Test: `tests/test_core.py`

- [ ] **Step 1: Add StrategyVersion table**

In `db/models.py`, after the `ResearchQueue` class:

```python
class StrategyVersion(Base):
    __tablename__ = "strategy_versions"
    __table_args__ = (
        Index("idx_sv_name_version", "strategy_name", "version"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    strategy_name = Column(Text, nullable=False)
    version = Column(Text, nullable=False)
    code_snapshot = Column(Text)             # Full .py source
    parameters = Column(Text)                # JSON params
    pair_parameters = Column(Text)           # JSON pair params
    fitness_score = Column(Float)
    enhancement_stage = Column(Text)
    enhancements_applied = Column(Text)      # JSON log at snapshot time
    best_session = Column(Text)
    best_overlay = Column(Text)
    ml_model_path = Column(Text)
    change_description = Column(Text)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
```

- [ ] **Step 2: Add BacktestCache table**

```python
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
    result_json = Column(Text)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    data_timestamp = Column(DateTime)
```

- [ ] **Step 3: Add StrategyInsight table**

```python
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
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
```

- [ ] **Step 4: Run existing tests**

Run: `cd /home/david/oanda_self_improvement && python -m pytest tests/test_core.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add db/models.py
git commit -m "feat(db): add StrategyVersion, BacktestCache, and StrategyInsight tables"
```

---

## Task 3: Composite Fitness Score

**Files:**
- Create: `analysis/fitness.py`
- Create: `tests/test_fitness.py`

- [ ] **Step 1: Write failing tests**

Create `tests/test_fitness.py`:

```python
"""Tests for composite fitness score."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from analysis.fitness import compute_fitness


class TestComputeFitness:
    def test_perfect_metrics(self):
        score = compute_fitness(
            sharpe=3.0, sortino=4.0, pf=2.5,
            mc_prob_profit=0.95, mc_risk_of_ruin=0.02,
        )
        assert 0.8 < score <= 1.0

    def test_terrible_metrics(self):
        score = compute_fitness(
            sharpe=-1.0, sortino=-1.0, pf=0.3,
            mc_prob_profit=0.2, mc_risk_of_ruin=0.8,
        )
        assert 0.0 <= score < 0.2

    def test_mediocre_metrics(self):
        score = compute_fitness(
            sharpe=0.5, sortino=0.5, pf=1.0,
            mc_prob_profit=0.55, mc_risk_of_ruin=0.15,
        )
        assert 0.3 < score < 0.6

    def test_missing_mc_uses_defaults(self):
        score = compute_fitness(
            sharpe=1.0, sortino=1.0, pf=1.5,
            mc_prob_profit=None, mc_risk_of_ruin=None,
        )
        assert 0.3 < score < 0.7

    def test_clamps_extreme_values(self):
        score = compute_fitness(
            sharpe=100.0, sortino=100.0, pf=100.0,
            mc_prob_profit=1.0, mc_risk_of_ruin=0.0,
        )
        assert score == 1.0

    def test_returns_float(self):
        score = compute_fitness(0.5, 0.5, 1.0, 0.5, 0.1)
        assert isinstance(score, float)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd /home/david/oanda_self_improvement && python -m pytest tests/test_fitness.py -v`
Expected: FAIL (module not found)

- [ ] **Step 3: Implement fitness.py**

Create `analysis/fitness.py`:

```python
"""Composite fitness score for strategy evaluation.

Combines Sharpe, Sortino, Profit Factor, MC Prob of Profit, and MC Risk of Ruin
into a single [0, 1] score used for all promotion/retirement/ranking decisions.
"""


def _normalise(value: float, low: float, high: float) -> float:
    """Clamp value to [low, high] then scale to [0, 1]."""
    clamped = max(low, min(high, value))
    return (clamped - low) / (high - low)


def compute_fitness(
    sharpe: float | None = None,
    sortino: float | None = None,
    pf: float | None = None,
    mc_prob_profit: float | None = None,
    mc_risk_of_ruin: float | None = None,
) -> float:
    """Compute weighted composite fitness score in [0, 1].

    Weights: Sharpe 25%, Sortino 20%, PF 20%, MC Prob Profit 20%, MC RoR 15%.
    Missing MC values default to neutral (0.5 prob, 0.5 ruin).
    """
    s_sharpe = _normalise(sharpe or 0.0, -2.0, 4.0)
    s_sortino = _normalise(sortino or 0.0, -2.0, 6.0)
    s_pf = _normalise(pf or 0.0, 0.0, 3.0)
    s_mc_prob = mc_prob_profit if mc_prob_profit is not None else 0.5
    s_mc_ruin = 1.0 - (mc_risk_of_ruin if mc_risk_of_ruin is not None else 0.5)

    score = (
        0.25 * s_sharpe
        + 0.20 * s_sortino
        + 0.20 * s_pf
        + 0.20 * s_mc_prob
        + 0.15 * s_mc_ruin
    )
    return round(max(0.0, min(1.0, score)), 4)
```

- [ ] **Step 4: Run tests**

Run: `cd /home/david/oanda_self_improvement && python -m pytest tests/test_fitness.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add analysis/fitness.py tests/test_fitness.py
git commit -m "feat: add composite fitness score (Sharpe/Sortino/PF/MC weighted)"
```

---

## Task 4: Strategy Versioner

**Files:**
- Create: `analysis/strategy_versioner.py`
- Create: `tests/test_versioner.py`

- [ ] **Step 1: Write failing tests**

Create `tests/test_versioner.py`:

```python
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd /home/david/oanda_self_improvement && python -m pytest tests/test_versioner.py -v`
Expected: FAIL (module not found)

- [ ] **Step 3: Implement strategy_versioner.py**

Create `analysis/strategy_versioner.py`:

```python
"""Strategy versioning — snapshot, rollback, and prune strategy code and params."""
import json
from pathlib import Path
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from db.models import Strategy, StrategyVersion

import structlog

log = structlog.get_logger("strategy_versioner")

DEFAULT_STRATEGY_DIR = Path(__file__).parent.parent / "strategies"


def bump_version(current: str, bump_type: str) -> str:
    """Bump a semver string. bump_type: major, minor, patch."""
    parts = [int(x) for x in current.split(".")]
    if bump_type == "major":
        return f"{parts[0] + 1}.0.0"
    elif bump_type == "minor":
        return f"{parts[0]}.{parts[1] + 1}.0"
    else:
        return f"{parts[0]}.{parts[1]}.{parts[2] + 1}"


def snapshot_version(
    session: Session,
    strategy_name: str,
    bump_type: str,
    change_description: str,
    strategy_dir: Path = DEFAULT_STRATEGY_DIR,
) -> str:
    """Snapshot current strategy code + params before a change. Returns new version."""
    strat = session.query(Strategy).filter_by(name=strategy_name).first()
    if not strat:
        raise ValueError(f"Strategy {strategy_name} not found")

    code_path = strategy_dir / f"{strategy_name}.py"
    code_snapshot = code_path.read_text() if code_path.exists() else None

    new_version = bump_version(strat.version or "1.0.0", bump_type)

    sv = StrategyVersion(
        strategy_name=strategy_name,
        version=new_version,
        code_snapshot=code_snapshot,
        parameters=strat.parameters,
        pair_parameters=strat.pair_parameters,
        fitness_score=strat.fitness_score,
        enhancement_stage=strat.enhancement_stage,
        enhancements_applied=strat.enhancements_applied,
        best_session=strat.best_session,
        best_overlay=strat.best_overlay,
        ml_model_path=strat.ml_model_path,
        change_description=change_description,
    )
    session.add(sv)

    strat.version = new_version
    strat.updated_at = datetime.now(timezone.utc)
    session.commit()

    log.info("version_snapshot", strategy=strategy_name, version=new_version,
             change=change_description)
    return new_version


def rollback_to_version(
    session: Session,
    strategy_name: str,
    version: str,
    strategy_dir: Path = DEFAULT_STRATEGY_DIR,
) -> bool:
    """Restore strategy code and params from a version snapshot."""
    sv = (session.query(StrategyVersion)
          .filter_by(strategy_name=strategy_name, version=version)
          .first())
    if not sv:
        log.warning("rollback_version_not_found", strategy=strategy_name, version=version)
        return False

    strat = session.query(Strategy).filter_by(name=strategy_name).first()
    if not strat:
        return False

    # Restore code file
    if sv.code_snapshot:
        code_path = strategy_dir / f"{strategy_name}.py"
        code_path.write_text(sv.code_snapshot)

    # Restore DB fields
    strat.parameters = sv.parameters
    strat.pair_parameters = sv.pair_parameters
    strat.best_session = sv.best_session
    strat.best_overlay = sv.best_overlay
    strat.ml_model_path = sv.ml_model_path
    strat.version = sv.version
    strat.updated_at = datetime.now(timezone.utc)
    session.commit()

    log.info("version_rollback", strategy=strategy_name, to_version=version)
    return True


def rollback_to_best(
    session: Session,
    strategy_name: str,
    strategy_dir: Path = DEFAULT_STRATEGY_DIR,
) -> bool:
    """Rollback to the version with the highest fitness score."""
    best = (session.query(StrategyVersion)
            .filter_by(strategy_name=strategy_name)
            .filter(StrategyVersion.fitness_score.isnot(None))
            .order_by(StrategyVersion.fitness_score.desc())
            .first())
    if not best:
        return False
    return rollback_to_version(session, strategy_name, best.version, strategy_dir)


def get_version_history(session: Session, strategy_name: str) -> list[dict]:
    """Return version timeline for a strategy."""
    versions = (session.query(StrategyVersion)
                .filter_by(strategy_name=strategy_name)
                .order_by(StrategyVersion.created_at.desc())
                .all())
    return [
        {
            "version": v.version,
            "fitness_score": v.fitness_score,
            "enhancement_stage": v.enhancement_stage,
            "change_description": v.change_description,
            "created_at": v.created_at.isoformat() if v.created_at else None,
        }
        for v in versions
    ]


def prune_versions(session: Session, strategy_name: str, keep: int = 10):
    """Delete oldest versions beyond the retention limit."""
    versions = (session.query(StrategyVersion)
                .filter_by(strategy_name=strategy_name)
                .order_by(StrategyVersion.created_at.desc())
                .all())
    if len(versions) > keep:
        for v in versions[keep:]:
            session.delete(v)
        session.commit()
        log.info("versions_pruned", strategy=strategy_name,
                 deleted=len(versions) - keep, kept=keep)
```

- [ ] **Step 4: Run tests**

Run: `cd /home/david/oanda_self_improvement && python -m pytest tests/test_versioner.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add analysis/strategy_versioner.py tests/test_versioner.py
git commit -m "feat: add strategy versioner with snapshot, rollback, and prune"
```

---

## Task 5: Backtest Cache

**Files:**
- Create: `analysis/cache.py`
- Create: `tests/test_cache.py`

- [ ] **Step 1: Write failing tests**

Create `tests/test_cache.py`:

```python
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd /home/david/oanda_self_improvement && python -m pytest tests/test_cache.py -v`
Expected: FAIL

- [ ] **Step 3: Implement cache.py**

Create `analysis/cache.py`:

```python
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
```

- [ ] **Step 4: Run tests**

Run: `cd /home/david/oanda_self_improvement && python -m pytest tests/test_cache.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add analysis/cache.py tests/test_cache.py
git commit -m "feat: add backtest result caching with hash-based keys"
```

---

## Task 6: Enhancement Pipeline

**Files:**
- Create: `analysis/enhancement_pipeline.py`
- Create: `tests/test_enhancement_pipeline.py`

This is the largest task. The pipeline orchestrates the 7 enhancement stages.

- [ ] **Step 1: Write failing tests**

Create `tests/test_enhancement_pipeline.py`:

```python
"""Tests for the enhancement pipeline."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import json
import pytest
from unittest.mock import patch, MagicMock
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from db.models import Base, Strategy
from analysis.enhancement_pipeline import (
    EnhancementPipeline,
    STAGE_ORDER,
    RETIREMENT_STAGNANT_CYCLES,
    RETIREMENT_FITNESS_FLOOR,
)


@pytest.fixture
def db_session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    return Session()


@pytest.fixture
def test_strategy(db_session):
    strat = Strategy(
        name="test_strat", family="trend_following",
        lifecycle_stage="backtest",
        parameters=json.dumps({"fast_ema": 15, "atr_sl_mult": 1.5, "atr_tp_mult": 2.5}),
        pairs=json.dumps(["EUR_USD"]),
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
        ]

    def test_next_stage(self):
        pipeline = EnhancementPipeline.__new__(EnhancementPipeline)
        assert pipeline._next_stage("baseline") == "param_optimize"
        assert pipeline._next_stage("walk_forward") == "param_optimize"  # loops back


class TestRetirementDecision:
    def test_stagnant_retirement(self, db_session, test_strategy):
        test_strategy.stagnant_cycles = RETIREMENT_STAGNANT_CYCLES
        db_session.commit()

        pipeline = EnhancementPipeline(db_session)
        should_retire, reason = pipeline.check_retirement(test_strategy)
        assert should_retire is True
        assert "stagnant" in reason.lower()

    def test_fitness_floor_retirement(self, db_session, test_strategy):
        test_strategy.fitness_score = 0.1
        test_strategy.enhancement_stage = "param_optimize"
        db_session.commit()

        pipeline = EnhancementPipeline(db_session)
        should_retire, reason = pipeline.check_retirement(test_strategy)
        assert should_retire is True
        assert "fitness" in reason.lower()

    def test_healthy_strategy_not_retired(self, db_session, test_strategy):
        test_strategy.fitness_score = 0.5
        test_strategy.stagnant_cycles = 1
        db_session.commit()

        pipeline = EnhancementPipeline(db_session)
        should_retire, reason = pipeline.check_retirement(test_strategy)
        assert should_retire is False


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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd /home/david/oanda_self_improvement && python -m pytest tests/test_enhancement_pipeline.py -v`
Expected: FAIL

- [ ] **Step 3: Implement enhancement_pipeline.py**

Create `analysis/enhancement_pipeline.py`:

```python
"""Seven-stage progressive enhancement pipeline for strategy research.

Stages: baseline → param_optimize → session_optimize → add_confluence →
        regime_filter → meta_label → walk_forward → (loop to param_optimize)

Each research cycle advances one strategy by one stage. Stagnant strategies
are permanently retired.
"""
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import structlog
from sqlalchemy.orm import Session

from db.models import Strategy, StrategyInsight
from analysis.fitness import compute_fitness
from analysis.strategy_versioner import snapshot_version, rollback_to_version
from analysis.cache import make_cache_key, get_cached, store_cache

log = structlog.get_logger("enhancement_pipeline")

STAGE_ORDER = [
    "baseline",
    "param_optimize",
    "session_optimize",
    "add_confluence",
    "regime_filter",
    "meta_label",
    "walk_forward",
]

RETIREMENT_STAGNANT_CYCLES = 5
RETIREMENT_FITNESS_FLOOR = 0.15
FITNESS_IMPROVEMENT_THRESHOLD = 0.01  # Minimum improvement to count as progress


class EnhancementPipeline:
    """Orchestrate progressive enhancement of a single strategy."""

    def __init__(self, session: Session, strategy_dir: Path | None = None):
        self.session = session
        self.strategy_dir = strategy_dir or Path(__file__).parent.parent / "strategies"

    def _next_stage(self, current: str) -> str:
        """Return the next enhancement stage (loops back after walk_forward)."""
        try:
            idx = STAGE_ORDER.index(current)
        except ValueError:
            return STAGE_ORDER[0]
        next_idx = (idx + 1) % len(STAGE_ORDER)
        # After walk_forward, loop back to param_optimize (skip baseline)
        if next_idx == 0:
            next_idx = 1
        return STAGE_ORDER[next_idx]

    def check_retirement(self, strat: Strategy) -> tuple[bool, str]:
        """Check if strategy should be permanently retired."""
        # Rule 1: Stagnation
        if strat.stagnant_cycles >= RETIREMENT_STAGNANT_CYCLES:
            enhancements = strat.get_enhancements_applied()
            tried = [e.get("stage", "?") for e in enhancements[-10:]]
            return True, (
                f"Stagnant: {strat.stagnant_cycles} cycles with no improvement. "
                f"Best fitness: {strat.best_ever_fitness:.3f}. "
                f"Tried: {', '.join(tried)}"
            )

        # Rule 2: Fitness floor (after at least param_optimize)
        if (strat.enhancement_stage not in ("baseline",)
                and strat.fitness_score is not None
                and strat.fitness_score < RETIREMENT_FITNESS_FLOOR):
            return True, (
                f"Fitness below floor: {strat.fitness_score:.3f} < "
                f"{RETIREMENT_FITNESS_FLOOR} after {strat.enhancement_stage}"
            )

        return False, ""

    def _record_fitness(
        self, strat: Strategy, new_fitness: float, cycle: int,
    ):
        """Update fitness tracking. Reset or increment stagnation."""
        old_fitness = strat.fitness_score or 0.0
        improved = new_fitness > old_fitness + FITNESS_IMPROVEMENT_THRESHOLD

        strat.fitness_score = new_fitness
        strat.append_fitness(cycle, new_fitness)

        if improved:
            strat.stagnant_cycles = 0
            if new_fitness > (strat.best_ever_fitness or 0.0):
                strat.best_ever_fitness = new_fitness
            log.info("fitness_improved", strategy=strat.name,
                     old=round(old_fitness, 4), new=round(new_fitness, 4))
        else:
            strat.stagnant_cycles = (strat.stagnant_cycles or 0) + 1
            log.info("fitness_stagnant", strategy=strat.name,
                     fitness=round(new_fitness, 4),
                     stagnant_cycles=strat.stagnant_cycles)

        strat.updated_at = datetime.now(timezone.utc)
        self.session.commit()
        return improved

    def retire_strategy(self, strat: Strategy, reason: str):
        """Permanently retire a strategy."""
        strat.lifecycle_stage = "retired"
        strat.retired_at = datetime.now(timezone.utc)
        strat.retired_reason = reason
        strat.updated_at = datetime.now(timezone.utc)
        self.session.commit()
        log.info("strategy_retired", strategy=strat.name, reason=reason)

    async def run_stage(self, strat: Strategy, cycle: int, pairs_data: dict):
        """Run the current enhancement stage for a strategy. Returns new fitness."""
        stage = strat.enhancement_stage or "baseline"
        log.info("stage_start", strategy=strat.name, stage=stage, cycle=cycle)

        fitness_before = strat.fitness_score or 0.0
        fitness_after = fitness_before

        try:
            if stage == "baseline":
                fitness_after = await self._stage_baseline(strat, pairs_data)
            elif stage == "param_optimize":
                fitness_after = await self._stage_param_optimize(strat, pairs_data)
            elif stage == "session_optimize":
                fitness_after = await self._stage_session_optimize(strat, pairs_data)
            elif stage == "add_confluence":
                fitness_after = await self._stage_add_confluence(strat, pairs_data)
            elif stage == "regime_filter":
                fitness_after = await self._stage_regime_filter(strat, pairs_data)
            elif stage == "meta_label":
                fitness_after = await self._stage_meta_label(strat, pairs_data)
            elif stage == "walk_forward":
                fitness_after = await self._stage_walk_forward(strat, pairs_data)
        except Exception as e:
            log.error("stage_error", strategy=strat.name, stage=stage, error=str(e))

        # Record fitness and check improvement
        improved = self._record_fitness(strat, fitness_after, cycle)

        # Log the enhancement
        strat.append_enhancement({
            "stage": stage,
            "cycle": cycle,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "fitness_before": round(fitness_before, 4),
            "fitness_after": round(fitness_after, 4),
            "kept": improved or fitness_after >= fitness_before,
            "version": strat.version,
        })

        # Advance to next stage
        strat.enhancement_stage = self._next_stage(stage)
        self.session.commit()

        log.info("stage_complete", strategy=strat.name, stage=stage,
                 fitness_before=round(fitness_before, 4),
                 fitness_after=round(fitness_after, 4),
                 improved=improved, next_stage=strat.enhancement_stage)

        return fitness_after

    # ------------------------------------------------------------------
    # Individual stage implementations
    # ------------------------------------------------------------------

    async def _stage_baseline(self, strat: Strategy, pairs_data: dict) -> float:
        """Stage 1: Baseline backtest to establish metrics."""
        from strategies.registry import StrategyRegistry
        from analysis.backtester import Backtester
        from analysis.performance import compute_metrics
        from analysis.monte_carlo import MonteCarloSimulator

        registry = StrategyRegistry()
        strategy = registry.get_strategy(strat.name)
        if not strategy:
            return 0.0

        bt = Backtester(account_balance=10000.0, risk_pct=2.0)
        result = bt.run(strategy, pairs_data)

        # Compute sortino
        sortino = 0.0
        if result.trades:
            pnls = [t.pnl for t in result.trades if t.pnl is not None]
            if pnls:
                metrics = compute_metrics(pnls)
                sortino = metrics.get("sortino_ratio", 0.0)

        # Monte Carlo
        mc_prob = None
        mc_ruin = None
        if result.trades and len(result.trades) >= 10:
            try:
                mc = MonteCarloSimulator()
                mc_result = mc.full_monte_carlo(
                    strategy_name=strat.name,
                    trades_pnl=[t.pnl for t in result.trades if t.pnl is not None],
                    pairs_data=pairs_data,
                    n_simulations=300,
                )
                mc_prob = mc_result.overall_prob_of_profit
                mc_ruin = mc_result.risk_of_ruin
            except Exception as e:
                log.error("mc_error", strategy=strat.name, error=str(e))

        # Update DB
        strat.backtest_sharpe = result.sharpe_ratio
        strat.backtest_sortino = sortino
        strat.backtest_pf = result.profit_factor
        strat.mc_prob_profit = mc_prob
        strat.mc_risk_of_ruin = mc_ruin

        fitness = compute_fitness(
            sharpe=result.sharpe_ratio,
            sortino=sortino,
            pf=result.profit_factor,
            mc_prob_profit=mc_prob,
            mc_risk_of_ruin=mc_ruin,
        )

        log.info("baseline_complete", strategy=strat.name,
                 trades=result.trade_count,
                 sharpe=round(result.sharpe_ratio, 3),
                 sortino=round(sortino, 3),
                 pf=round(result.profit_factor, 3),
                 fitness=round(fitness, 4))

        return fitness

    async def _stage_param_optimize(self, strat: Strategy, pairs_data: dict) -> float:
        """Stage 2: Parameter optimization using ParameterExplorer."""
        from analysis.parameter_explorer import ParameterExplorer

        snapshot_version(self.session, strat.name, "minor",
                        "Before param optimization", self.strategy_dir)

        explorer = ParameterExplorer()
        best_params = strat.get_parameters()

        try:
            results = explorer.explore(
                strategy_name=strat.name,
                pairs_data=pairs_data,
                n_variations=15,
                best_params=best_params,
                min_trades=20,
            )

            if results:
                top = results[0]  # Sorted by Sharpe
                new_fitness = compute_fitness(
                    sharpe=top.get("sharpe_ratio", 0),
                    sortino=top.get("sortino_ratio", 0),
                    pf=top.get("profit_factor", 0),
                )
                if new_fitness > (strat.fitness_score or 0) + FITNESS_IMPROVEMENT_THRESHOLD:
                    strat.set_parameters(top["params"])
                    log.info("param_improved", strategy=strat.name,
                             params=top["params"], fitness=round(new_fitness, 4))
                    return new_fitness
        except Exception as e:
            log.error("param_optimize_error", strategy=strat.name, error=str(e))

        return strat.fitness_score or 0.0

    async def _stage_session_optimize(self, strat: Strategy, pairs_data: dict) -> float:
        """Stage 3: Test session windows and day-of-week filtering."""
        from strategies.registry import StrategyRegistry
        from analysis.backtester import Backtester

        SESSION_WINDOWS = {
            "london_only": [(7, 16)],
            "ny_only": [(12, 21)],
            "overlap_only": [(12, 16)],
            "asian_only": [(0, 9)],
            "full_day": [(0, 24)],
            "london_ny": [(7, 16), (12, 21)],
        }

        snapshot_version(self.session, strat.name, "patch",
                        "Before session optimization", self.strategy_dir)

        registry = StrategyRegistry()
        strategy = registry.get_strategy(strat.name)
        if not strategy:
            return strat.fitness_score or 0.0

        best_fitness = strat.fitness_score or 0.0
        best_session = {}

        for pair in pairs_data:
            pair_best_session = None
            pair_best_fitness = 0.0

            for session_name, hours in SESSION_WINDOWS.items():
                try:
                    # Temporarily override session hours
                    original_hours = strategy.session_hours
                    strategy.session_hours = hours

                    bt = Backtester(account_balance=10000.0, risk_pct=2.0)
                    result = bt.run(strategy, {pair: pairs_data[pair]})

                    strategy.session_hours = original_hours

                    if result.trade_count >= 15:
                        fitness = compute_fitness(
                            sharpe=result.sharpe_ratio,
                            sortino=0.0,
                            pf=result.profit_factor,
                        )
                        if fitness > pair_best_fitness:
                            pair_best_fitness = fitness
                            pair_best_session = session_name

                except Exception as e:
                    log.error("session_test_error", strategy=strat.name,
                              pair=pair, session=session_name, error=str(e))

            if pair_best_session:
                best_session[pair] = pair_best_session

        if best_session:
            strat.best_session = json.dumps(best_session)
            log.info("session_optimized", strategy=strat.name, sessions=best_session)

        # Re-run full backtest with best sessions to get overall fitness
        return await self._stage_baseline(strat, pairs_data)

    async def _stage_add_confluence(self, strat: Strategy, pairs_data: dict) -> float:
        """Stage 4: Add confluence indicators based on cross-strategy insights."""
        # Query strategy insights for top indicators on this strategy's pairs
        pairs = strat.get_pairs() or ["EUR_USD"]
        top_indicators = (
            self.session.query(StrategyInsight)
            .filter(
                StrategyInsight.pair.in_(pairs),
                StrategyInsight.avg_fitness_contribution > 0.1,
            )
            .order_by(StrategyInsight.avg_fitness_contribution.desc())
            .limit(5)
            .all()
        )

        if not top_indicators:
            log.info("add_confluence_skip", strategy=strat.name,
                     reason="no insights available yet")
            return strat.fitness_score or 0.0

        # Check which indicators the strategy already uses
        from strategies.registry import StrategyRegistry
        registry = StrategyRegistry()
        strategy_obj = registry.get_strategy(strat.name)
        if not strategy_obj:
            return strat.fitness_score or 0.0

        existing = set(strategy_obj.required_indicators())
        candidates = [
            ins for ins in top_indicators
            if ins.indicator.upper() not in {i.upper() for i in existing}
        ]

        if not candidates:
            log.info("add_confluence_skip", strategy=strat.name,
                     reason="already uses top indicators")
            return strat.fitness_score or 0.0

        # Snapshot before code modification
        snapshot_version(self.session, strat.name, "major",
                        f"Before adding confluence: {candidates[0].indicator}",
                        self.strategy_dir)

        # For now, test with overlay indicators from the backtester
        # (ADX filter, BB filter, trend filter) rather than rewriting code
        from analysis.backtester import Backtester
        best_fitness = strat.fitness_score or 0.0

        overlay_configs = [
            ("adx_filter", {"adx_filter_threshold": 25}),
            ("volume_filter", {"volume_filter": True}),
            ("bb_filter", {"bb_filter": True}),
        ]

        for overlay_name, overlay_kwargs in overlay_configs:
            try:
                bt = Backtester(account_balance=10000.0, risk_pct=2.0)
                result = bt.run(strategy_obj, pairs_data, **overlay_kwargs)
                if result.trade_count >= 15:
                    fitness = compute_fitness(
                        sharpe=result.sharpe_ratio,
                        pf=result.profit_factor,
                    )
                    if fitness > best_fitness + FITNESS_IMPROVEMENT_THRESHOLD:
                        best_fitness = fitness
                        log.info("confluence_improved", strategy=strat.name,
                                 overlay=overlay_name, fitness=round(fitness, 4))
            except Exception:
                pass  # Overlay not supported by backtester — skip

        if best_fitness <= (strat.fitness_score or 0.0):
            # Rollback if no improvement
            rollback_to_version(self.session, strat.name, strat.version,
                              self.strategy_dir)

        return best_fitness

    async def _stage_regime_filter(self, strat: Strategy, pairs_data: dict) -> float:
        """Stage 5: Test regime filtering and HTF bias."""
        from strategies.registry import StrategyRegistry
        from analysis.backtester import Backtester

        snapshot_version(self.session, strat.name, "patch",
                        "Before regime filter testing", self.strategy_dir)

        registry = StrategyRegistry()
        strategy = registry.get_strategy(strat.name)
        if not strategy:
            return strat.fitness_score or 0.0

        best_fitness = strat.fitness_score or 0.0
        best_overlay = strat.best_overlay or "raw"

        overlay_configs = [
            ("regime", {"enforce_regime_filter": True, "enable_htf_bias": False}),
            ("htf_bias", {"enforce_regime_filter": False, "enable_htf_bias": True}),
            ("regime+htf", {"enforce_regime_filter": True, "enable_htf_bias": True}),
        ]

        for overlay_name, overlay_kwargs in overlay_configs:
            try:
                bt = Backtester(account_balance=10000.0, risk_pct=2.0)
                result = bt.run(strategy, pairs_data, **overlay_kwargs)
                if result.trade_count >= 15:
                    fitness = compute_fitness(
                        sharpe=result.sharpe_ratio,
                        pf=result.profit_factor,
                    )
                    if fitness > best_fitness + FITNESS_IMPROVEMENT_THRESHOLD:
                        best_fitness = fitness
                        best_overlay = overlay_name
                        log.info("regime_improved", strategy=strat.name,
                                 overlay=overlay_name, fitness=round(fitness, 4))
            except Exception as e:
                log.error("regime_test_error", strategy=strat.name,
                          overlay=overlay_name, error=str(e))

        strat.best_overlay = best_overlay
        if best_overlay != "raw":
            strat.overlay_results = json.dumps({"best": best_overlay})

        return best_fitness

    async def _stage_meta_label(self, strat: Strategy, pairs_data: dict) -> float:
        """Stage 6: Train and test meta-labeler ML signal filter."""
        from strategies.registry import StrategyRegistry
        from analysis.backtester import Backtester
        from analysis.meta_labeler import MetaLabeler
        from analysis.feature_builder import build_features
        from analysis.triple_barrier import label_signals

        registry = StrategyRegistry()
        strategy = registry.get_strategy(strat.name)
        if not strategy:
            return strat.fitness_score or 0.0

        bt = Backtester(account_balance=10000.0, risk_pct=2.0)

        for pair, pair_df in pairs_data.items():
            try:
                df_prep = bt._prepare_df(pair_df, pair, None, None)
                if len(df_prep) < 200:
                    continue
                df_prep = strategy.calculate_indicators(df_prep)

                # Find signal bars
                signal_bars = []
                for i in range(50, len(df_prep)):
                    sig = strategy.generate_signal(df_prep.iloc[:i+1], pair)
                    if sig and sig.is_actionable:
                        signal_bars.append(i)
                    if len(signal_bars) >= 200:
                        break

                if len(signal_bars) < 30:
                    continue

                features = build_features(df_prep, signal_bars)
                tp_mult = strategy.param("atr_tp_mult") if hasattr(strategy, "param") else 2.0
                sl_mult = strategy.param("atr_sl_mult") if hasattr(strategy, "param") else 1.5
                labels = label_signals(df_prep, signal_bars,
                                      tp_atr_mult=tp_mult, sl_atr_mult=sl_mult)

                if len(features) < 30 or len(labels) < 30:
                    continue

                # Train/test split
                split = int(len(features) * 0.7)
                ml = MetaLabeler()
                ml.train(features.iloc[:split], labels[:split])

                # Test with different thresholds
                best_threshold = None
                best_ml_fitness = strat.fitness_score or 0.0

                for threshold in [0.50, 0.55, 0.60, 0.65]:
                    bt_meta = Backtester(account_balance=10000.0, risk_pct=2.0)
                    meta_result = bt_meta.run(
                        strategy, pairs_data,
                        meta_labeler=ml, meta_threshold=threshold,
                    )
                    if meta_result.trade_count >= 10:
                        fitness = compute_fitness(
                            sharpe=meta_result.sharpe_ratio,
                            pf=meta_result.profit_factor,
                        )
                        if fitness > best_ml_fitness + FITNESS_IMPROVEMENT_THRESHOLD:
                            best_ml_fitness = fitness
                            best_threshold = threshold

                if best_threshold is not None:
                    # Persist model
                    models_dir = Path(__file__).parent.parent / "models"
                    models_dir.mkdir(exist_ok=True)
                    model_path = models_dir / f"{strat.name}_meta_v{strat.version}.pkl"
                    ml.save(str(model_path))
                    strat.ml_model_path = str(model_path)
                    strat.ml_threshold = best_threshold
                    strat.meta_labeling_sharpe = best_ml_fitness
                    log.info("meta_label_improved", strategy=strat.name,
                             threshold=best_threshold, fitness=round(best_ml_fitness, 4))
                    return best_ml_fitness

                break  # Only need one pair for training

            except Exception as e:
                log.error("meta_label_error", strategy=strat.name,
                          pair=pair, error=str(e))

        return strat.fitness_score or 0.0

    async def _stage_walk_forward(self, strat: Strategy, pairs_data: dict) -> float:
        """Stage 7: Walk-forward validation and full Monte Carlo."""
        from strategies.registry import StrategyRegistry
        from analysis.walk_forward import WalkForwardOptimiser
        from analysis.monte_carlo import MonteCarloSimulator
        from analysis.backtester import Backtester

        registry = StrategyRegistry()
        strategy = registry.get_strategy(strat.name)
        if not strategy:
            return strat.fitness_score or 0.0

        # Walk-forward validation
        try:
            wfo = WalkForwardOptimiser()
            wfo_result = wfo.run(
                strategy=strategy,
                pairs_data=pairs_data,
                is_weeks=5,
                oos_weeks=1,
                n_trials=30,
            )
            strat.backtest_wfe = wfo_result.overall_wfe
            log.info("wfo_complete", strategy=strat.name,
                     wfe=round(wfo_result.overall_wfe, 3))
        except Exception as e:
            log.error("wfo_error", strategy=strat.name, error=str(e))

        # Full Monte Carlo (all 3 methods)
        bt = Backtester(account_balance=10000.0, risk_pct=2.0)
        result = bt.run(strategy, pairs_data)

        if result.trades and len(result.trades) >= 10:
            try:
                mc = MonteCarloSimulator()
                mc_result = mc.full_monte_carlo(
                    strategy_name=strat.name,
                    trades_pnl=[t.pnl for t in result.trades if t.pnl is not None],
                    pairs_data=pairs_data,
                    n_simulations=500,
                )
                strat.mc_prob_profit = mc_result.overall_prob_of_profit
                strat.mc_risk_of_ruin = mc_result.risk_of_ruin
                strat.mc_mean_sharpe = mc_result.resample_mean_sharpe

                # Risk gate: retire if risk of ruin too high
                if mc_result.risk_of_ruin > 0.30:
                    self.retire_strategy(
                        strat,
                        f"MC Risk of Ruin too high: {mc_result.risk_of_ruin:.1%}"
                    )
                    return 0.0

            except Exception as e:
                log.error("mc_error", strategy=strat.name, error=str(e))

        # Final fitness
        from analysis.performance import compute_metrics
        sortino = 0.0
        if result.trades:
            pnls = [t.pnl for t in result.trades if t.pnl is not None]
            if pnls:
                sortino = compute_metrics(pnls).get("sortino_ratio", 0.0)

        fitness = compute_fitness(
            sharpe=result.sharpe_ratio,
            sortino=sortino,
            pf=result.profit_factor,
            mc_prob_profit=strat.mc_prob_profit,
            mc_risk_of_ruin=strat.mc_risk_of_ruin,
        )

        strat.backtest_sharpe = result.sharpe_ratio
        strat.backtest_sortino = sortino
        strat.backtest_pf = result.profit_factor

        return fitness

    def update_strategy_insights(self, strat: Strategy, fitness: float):
        """Update cross-strategy learning table."""
        from strategies.registry import StrategyRegistry
        registry = StrategyRegistry()
        strategy_obj = registry.get_strategy(strat.name)
        if not strategy_obj:
            return

        indicators = strategy_obj.required_indicators()
        pairs = strat.get_pairs() or []

        for pair in pairs:
            for indicator in indicators:
                existing = (
                    self.session.query(StrategyInsight)
                    .filter_by(pair=pair, indicator=indicator,
                              strategy_family=strat.family)
                    .first()
                )
                if existing:
                    # Running average
                    n = existing.sample_count
                    existing.avg_fitness_contribution = (
                        (existing.avg_fitness_contribution * n + fitness) / (n + 1)
                    )
                    existing.sample_count = n + 1
                    existing.updated_at = datetime.now(timezone.utc)
                else:
                    self.session.add(StrategyInsight(
                        pair=pair,
                        indicator=indicator,
                        strategy_family=strat.family,
                        avg_fitness_contribution=fitness,
                        sample_count=1,
                    ))
        self.session.commit()
```

- [ ] **Step 4: Run tests**

Run: `cd /home/david/oanda_self_improvement && python -m pytest tests/test_enhancement_pipeline.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add analysis/enhancement_pipeline.py tests/test_enhancement_pipeline.py
git commit -m "feat: add 7-stage enhancement pipeline with auto-retirement and cross-strategy learning"
```

---

## Task 7: Rewrite Research Engine in Supervisor

**Files:**
- Modify: `supervisor.py`

This replaces the old `run_research_engine()` with the new pipeline-based loop.

- [ ] **Step 1: Replace run_research_engine() function**

In `supervisor.py`, delete the entire existing `run_research_engine()` function (approximately lines 990-1200) and the helper functions `_research_pair_worker`, `_research_backtest_strategy`, `_research_ensemble_combinations`, and `_load_pair_data`. Keep `_load_pair_data` as it's still needed.

Replace with:

```python
async def run_research_engine():
    """Smart research engine — progressive enhancement pipeline."""
    log.info("research_engine_start")

    from analysis.enhancement_pipeline import EnhancementPipeline
    from analysis.cache import invalidate_stale

    cycle = 0
    n = _SystemdNotifier()

    while True:
        cycle += 1
        try:
            n.notify("WATCHDOG=1")
            n.notify(f"STATUS=Research cycle {cycle}")

            session = get_session()
            try:
                # Step A: Build new strategies if fewer than 5 active
                n.notify("STATUS=Checking for new strategies")
                active_count = (
                    session.query(Strategy)
                    .filter(Strategy.lifecycle_stage != "retired")
                    .count()
                )
                if active_count < 5:
                    try:
                        from agents.research_agent import build_next_strategy
                        new_strat = build_next_strategy()
                        if new_strat:
                            log.info("research_new_strategy", name=new_strat, cycle=cycle)
                            await send_telegram(
                                f"<b>New Strategy Built</b>\nName: {new_strat}"
                            )
                    except Exception as e:
                        log.error("research_build_error", error=str(e))

                # Step B: Load data
                pairs_data = await _load_pair_data(
                    ["EUR_USD", "GBP_USD", "USD_JPY", "USD_CHF",
                     "AUD_USD", "USD_CAD", "NZD_USD"]
                )
                if not pairs_data:
                    log.warning("research_no_data")
                    await asyncio.sleep(300)
                    continue

                # Step C: Invalidate stale cache
                from datetime import timedelta
                invalidate_stale(session, datetime.now(timezone.utc) - timedelta(hours=6))

                # Step D: Get active strategies sorted by fitness (lowest first = needs most work)
                strategies = (
                    session.query(Strategy)
                    .filter(Strategy.lifecycle_stage != "retired")
                    .order_by(Strategy.fitness_score.asc().nullsfirst())
                    .all()
                )

                if not strategies:
                    log.info("research_no_active_strategies", cycle=cycle)
                    await asyncio.sleep(300)
                    continue

                pipeline = EnhancementPipeline(session)

                for strat in strategies:
                    n.notify("WATCHDOG=1")
                    n.notify(f"STATUS=Enhancing {strat.name} ({strat.enhancement_stage})")

                    # Check retirement first
                    should_retire, reason = pipeline.check_retirement(strat)
                    if should_retire:
                        pipeline.retire_strategy(strat, reason)
                        await send_telegram(
                            f"<b>Strategy Retired</b>\n"
                            f"Name: {strat.name}\n"
                            f"Reason: {reason}"
                        )
                        continue

                    # Run one enhancement stage
                    try:
                        strat_pairs = strat.get_pairs() or list(pairs_data.keys())[:4]
                        strat_data = {p: pairs_data[p] for p in strat_pairs if p in pairs_data}
                        if not strat_data:
                            strat_data = dict(list(pairs_data.items())[:2])

                        fitness = await pipeline.run_stage(strat, cycle, strat_data)

                        # Update cross-strategy insights
                        pipeline.update_strategy_insights(strat, fitness)

                    except Exception as e:
                        log.error("research_strategy_error",
                                  strategy=strat.name, error=str(e))

                # Step E: Check for promotion candidates
                _check_promotions(session)

            finally:
                session.close()

            log.info("research_cycle_complete", cycle=cycle,
                     active=active_count)
            n.notify(f"STATUS=Cycle {cycle} done")

            # Resource-aware sleep
            load = os.getloadavg()[0]
            sleep_time = 120 if load < 4 else 300 if load < 8 else 600
            remaining = sleep_time
            while remaining > 0:
                await asyncio.sleep(min(60, remaining))
                remaining -= 60
                n.notify("WATCHDOG=1")

        except Exception as e:
            log.error("research_engine_error", error=str(e), cycle=cycle)
            await asyncio.sleep(60)


def _check_promotions(session):
    """Check strategies for promotion using composite fitness gates."""
    import yaml
    thresholds_path = os.path.join(os.path.dirname(__file__), "config", "thresholds.yaml")
    with open(thresholds_path) as f:
        thresholds = yaml.safe_load(f)

    strategies = session.query(Strategy).filter(
        Strategy.lifecycle_stage != "retired"
    ).all()

    for s in strategies:
        fitness = s.fitness_score or 0.0

        # Backtest → Optimise (auto)
        if (s.lifecycle_stage == "backtest"
                and fitness > 0.4
                and (s.backtest_pf or 0) > 1.0
                and (s.backtest_sharpe or 0) > 0.3):
            s.lifecycle_stage = "optimise"
            s.promoted_at = datetime.now(timezone.utc)
            s.updated_at = datetime.now(timezone.utc)
            log.info("auto_promoted", strategy=s.name, to="optimise",
                     fitness=round(fitness, 4))

        # Optimise → Demo Testing (requires approval request)
        elif (s.lifecycle_stage == "optimise"
                and fitness > 0.6
                and (s.backtest_wfe or 0) > 0.5
                and (s.mc_risk_of_ruin or 1.0) < 0.15
                and (s.mc_prob_profit or 0) > 0.60):
            # Create approval request instead of auto-promoting
            from db.models import ApprovalRequest
            existing = session.query(ApprovalRequest).filter_by(
                strategy_id=s.id, status="pending", action_type="promote"
            ).first()
            if not existing:
                session.add(ApprovalRequest(
                    action_type="promote",
                    strategy_id=s.id,
                    from_stage="optimise",
                    to_stage="demo_testing",
                    context_json=json.dumps({
                        "fitness": fitness,
                        "wfe": s.backtest_wfe,
                        "mc_ruin": s.mc_risk_of_ruin,
                        "mc_prob": s.mc_prob_profit,
                    }),
                ))
                log.info("promotion_requested", strategy=s.name,
                         to="demo_testing", fitness=round(fitness, 4))

    session.commit()
```

- [ ] **Step 2: Remove the zombie un-retire loop**

Delete the block around line 1064-1078 that un-retires strategies every 3rd cycle. This code is in the old `run_research_engine()` which is now deleted.

- [ ] **Step 3: Test supervisor imports**

Run: `cd /home/david/oanda_self_improvement && python -c "from supervisor import run_research_engine; print('OK')"`
Expected: `OK`

- [ ] **Step 4: Commit**

```bash
git add supervisor.py
git commit -m "feat: rewrite research engine with progressive enhancement pipeline"
```

---

## Task 8: Rewrite Daily Cycle in Supervisor

**Files:**
- Modify: `supervisor.py`

- [ ] **Step 1: Replace run_daily_cycle() function**

Replace the existing `run_daily_cycle()` with:

```python
async def run_daily_cycle():
    """Daily portfolio management — review research, check promotions, report."""
    log.info("daily_cycle_start")
    session = get_session()

    try:
        # 1. Portfolio status
        strategies = session.query(Strategy).all()
        stage_counts = {}
        for s in strategies:
            stage_counts[s.lifecycle_stage] = stage_counts.get(s.lifecycle_stage, 0) + 1

        # 2. Today's trades
        today = datetime.now(timezone.utc).date()
        from sqlalchemy import func
        trades_today = session.query(Trade).filter(
            func.date(Trade.timestamp) == today
        ).all()
        total_pnl = sum(t.pnl or 0 for t in trades_today)
        wins = sum(1 for t in trades_today if (t.pnl or 0) > 0)
        losses = sum(1 for t in trades_today if (t.pnl or 0) < 0)

        # 3. Check promotions using fitness gates
        _check_promotions(session)

        # 4. Research progress summary
        active = [s for s in strategies if s.lifecycle_stage != "retired"]
        active.sort(key=lambda s: s.fitness_score or 0.0, reverse=True)

        research_lines = []
        for s in active[:10]:
            trend = ""
            history = s.get_fitness_history()
            if len(history) >= 2:
                delta = history[-1]["score"] - history[-2]["score"]
                trend = "↑" if delta > 0.01 else "↓" if delta < -0.01 else "→"
            research_lines.append(
                f"  {s.name}: {s.fitness_score or 0:.3f} {trend} "
                f"[{s.enhancement_stage}] v{s.version}"
            )

        # 5. Account health
        import oandapyV20
        import oandapyV20.endpoints.accounts as accounts
        client = oandapyV20.API(
            access_token=os.getenv("OANDA_ACCESS_TOKEN"),
            environment=os.getenv("OANDA_ENVIRONMENT", "practice")
        )
        account_id = os.getenv("OANDA_ACCOUNT_ID")
        r = accounts.AccountSummary(account_id)
        client.request(r)
        acct = r.response.get("account", {})
        balance = float(acct.get("balance", 0))
        nav = float(acct.get("NAV", 0))
        drawdown = max(0, (balance - nav) / balance * 100) if balance > 0 else 0

        # 6. Send report
        summary = (
            f"<b>Daily Portfolio Report</b>\n"
            f"{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}\n\n"
            f"<b>Pipeline:</b>\n"
        )
        for stage, count in sorted(stage_counts.items()):
            summary += f"  {stage}: {count}\n"

        summary += (
            f"\n<b>Today's Trades:</b> {len(trades_today)}\n"
            f"  Wins: {wins} | Losses: {losses} | P&L: {total_pnl:+.2f}\n\n"
            f"<b>Account:</b>\n"
            f"  Balance: {balance:.2f} | NAV: {nav:.2f} | DD: {drawdown:.1f}%\n\n"
            f"<b>Top Strategies (by fitness):</b>\n"
        )
        summary += "\n".join(research_lines) if research_lines else "  None active"

        retired_today = [
            s for s in strategies
            if s.lifecycle_stage == "retired" and s.retired_at
            and s.retired_at.date() == today
        ]
        if retired_today:
            summary += "\n\n<b>Retired Today:</b>\n"
            for s in retired_today:
                summary += f"  {s.name}: {s.retired_reason}\n"

        if drawdown > 10:
            summary += f"\n\n⚠️ WARNING: Drawdown at {drawdown:.1f}%"

        await send_telegram(summary)
        log.info("daily_cycle_complete", trades=len(trades_today), pnl=total_pnl)

    except Exception as e:
        log.error("daily_cycle_error", error=str(e))
        try:
            await send_telegram(f"Daily cycle ERROR: {e}")
        except Exception:
            pass
    finally:
        session.close()
```

- [ ] **Step 2: Commit**

```bash
git add supervisor.py
git commit -m "feat: rewrite daily cycle as portfolio manager with fitness reporting"
```

---

## Task 9: Update Promotion Thresholds Config

**Files:**
- Modify: `config/thresholds.yaml`

- [ ] **Step 1: Update thresholds.yaml with fitness-based gates**

Replace the file with:

```yaml
# Promotion gates using composite fitness score

promotion_gates:
  backtest_to_optimise:
    min_fitness: 0.4
    min_profit_factor: 1.0
    min_sharpe: 0.3
    min_trades: 50
  optimise_to_demo:
    min_fitness: 0.6
    min_wfe: 0.5
    min_sharpe: 0.5
    min_sortino: 0.5
    max_mc_risk_of_ruin: 0.15
    min_mc_prob_profit: 0.60
    max_signal_correlation: 0.6
  demo_to_live:
    min_weeks: 2
    max_sharpe_divergence_pct: 30
    max_drawdown_multiplier: 2.0
    min_profit_factor: 1.3

retirement:
  stagnant_cycles: 5
  fitness_floor: 0.15
  max_mc_risk_of_ruin: 0.30
  max_consecutive_losing_weeks: 3

auto_approve:
  ema_period_delta: 5
  atr_multiplier_delta: 0.3
  instrument_scoring_within_universe: true
  regime_posture_shifts: true
  early_lifecycle_promotions: true
  early_lifecycle_retirements: true

human_approval_required:
  promotion_to_demo_testing: true
  promotion_to_live_ready: true
  demo_live_strategy_logic_changes: true
  risk_parameter_modifications: true
  demo_live_retirements: true
  resume_after_auto_pause: true
```

- [ ] **Step 2: Commit**

```bash
git add config/thresholds.yaml
git commit -m "feat: update thresholds with fitness-based promotion and retirement gates"
```

---

## Task 10: API — Expose New Fields and Endpoints

**Files:**
- Modify: `api/routers/strategies.py`
- Modify: `api/schemas.py`

- [ ] **Step 1: Update StrategyOut schema**

In `api/schemas.py`, add to `StrategyOut`:

```python
class StrategyOut(BaseModel):
    # ... existing fields ...
    fitness_score: float | None = None
    best_ever_fitness: float | None = None
    fitness_history: list | None = None
    enhancement_stage: str | None = None
    stagnant_cycles: int | None = None
    enhancements_applied: list | None = None
    best_session: dict | None = None
    best_days: dict | None = None
    version: str | None = None
```

Add a new schema:

```python
class StrategyVersionOut(BaseModel):
    version: str
    fitness_score: float | None = None
    enhancement_stage: str | None = None
    change_description: str | None = None
    created_at: str | None = None
```

- [ ] **Step 2: Update _full_strategy_dict in strategies router**

In `api/routers/strategies.py`, update `_full_strategy_dict()` to include the new fields:

```python
def _full_strategy_dict(s: Strategy) -> dict:
    return {
        # ... existing fields ...
        "fitness_score": s.fitness_score,
        "best_ever_fitness": s.best_ever_fitness,
        "fitness_history": s.get_fitness_history() if hasattr(s, 'get_fitness_history') else [],
        "enhancement_stage": s.enhancement_stage,
        "stagnant_cycles": s.stagnant_cycles,
        "enhancements_applied": s.get_enhancements_applied() if hasattr(s, 'get_enhancements_applied') else [],
        "best_session": s.get_best_session() if hasattr(s, 'get_best_session') else None,
        "best_days": s.get_best_days() if hasattr(s, 'get_best_days') else None,
        "version": s.version,
    }
```

- [ ] **Step 3: Add version history endpoint**

In `api/routers/strategies.py`:

```python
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
```

- [ ] **Step 4: Add revive endpoint**

```python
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
```

- [ ] **Step 5: Commit**

```bash
git add api/routers/strategies.py api/schemas.py
git commit -m "feat(api): expose fitness, enhancement stage, versions, and revive endpoint"
```

---

## Task 11: Frontend — Update Types and Hooks

**Files:**
- Modify: `frontend/src/types/index.ts`
- Modify: `frontend/src/api/hooks.ts`

- [ ] **Step 1: Update Strategy type**

In `frontend/src/types/index.ts`, add to the `Strategy` interface:

```typescript
  fitness_score: number | null;
  best_ever_fitness: number | null;
  fitness_history: Array<{ cycle: number; score: number; timestamp: string }> | null;
  enhancement_stage: string | null;
  stagnant_cycles: number | null;
  enhancements_applied: Array<{
    stage: string;
    cycle: number;
    fitness_before: number;
    fitness_after: number;
    kept: boolean;
    version: string;
  }> | null;
  best_session: Record<string, string> | null;
  best_days: Record<string, number[]> | null;
  version: string | null;
```

Add a new interface:

```typescript
export interface StrategyVersion {
  version: string;
  fitness_score: number | null;
  enhancement_stage: string | null;
  change_description: string | null;
  created_at: string | null;
}
```

- [ ] **Step 2: Add hooks for versions and revive**

In `frontend/src/api/hooks.ts`:

```typescript
export function useStrategyVersions(strategyId: number) {
  return useQuery({
    queryKey: ['strategy-versions', strategyId],
    queryFn: () => apiGet<StrategyVersion[]>(`/api/strategies/${strategyId}/versions`),
    enabled: strategyId > 0,
  });
}

export function useReviveStrategy() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (strategyId: number) =>
      apiPost(`/api/strategies/${strategyId}/revive`, {}),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['strategies'] });
    },
  });
}
```

Add the `StrategyVersion` import to the type imports at the top.

- [ ] **Step 3: Commit**

```bash
git add frontend/src/types/index.ts frontend/src/api/hooks.ts
git commit -m "feat(frontend): add fitness, versioning, and revive types and hooks"
```

---

## Task 12: Frontend — Update Strategies List Page

**Files:**
- Modify: `frontend/src/pages/Strategies.tsx`

- [ ] **Step 1: Add fitness score and enhancement stage columns**

In the table header, add columns after the existing ones:

```tsx
<TableHead>Fitness</TableHead>
<TableHead>Stage</TableHead>
<TableHead>Version</TableHead>
```

In the table body row, add cells:

```tsx
<TableCell>
  <span className={
    (s.fitness_score ?? 0) > 0.6 ? 'text-green-400' :
    (s.fitness_score ?? 0) > 0.3 ? 'text-yellow-400' : 'text-red-400'
  }>
    {s.fitness_score?.toFixed(3) ?? '—'}
  </span>
</TableCell>
<TableCell>
  <Badge variant="outline" className="text-xs">
    {s.enhancement_stage ?? 'unknown'}
  </Badge>
</TableCell>
<TableCell className="text-xs text-muted-foreground">
  {s.version ?? '—'}
</TableCell>
```

- [ ] **Step 2: Commit**

```bash
git add frontend/src/pages/Strategies.tsx
git commit -m "feat(frontend): add fitness score, enhancement stage, and version to strategy list"
```

---

## Task 13: Frontend — Update Strategy Detail Page

**Files:**
- Modify: `frontend/src/pages/StrategyDetail.tsx`

- [ ] **Step 1: Add fitness history section**

After the existing metrics cards, add:

```tsx
{/* Fitness History */}
<Card>
  <CardHeader>
    <CardTitle>Fitness History</CardTitle>
  </CardHeader>
  <CardContent>
    <div className="flex items-end gap-0.5 h-16">
      {(strategy.fitness_history ?? []).slice(-50).map((h, i) => (
        <div
          key={i}
          className={`flex-1 rounded-t ${
            h.score > 0.6 ? 'bg-green-500' :
            h.score > 0.3 ? 'bg-yellow-500' : 'bg-red-500'
          }`}
          style={{ height: `${Math.max(4, h.score * 100)}%` }}
          title={`Cycle ${h.cycle}: ${h.score.toFixed(3)}`}
        />
      ))}
    </div>
    <div className="flex justify-between text-xs text-muted-foreground mt-1">
      <span>Oldest</span>
      <span>Current: {strategy.fitness_score?.toFixed(3) ?? '—'}</span>
    </div>
  </CardContent>
</Card>
```

- [ ] **Step 2: Add enhancement log section**

```tsx
{/* Enhancement Log */}
<Card>
  <CardHeader>
    <CardTitle>Enhancement Log</CardTitle>
  </CardHeader>
  <CardContent>
    <div className="space-y-2 max-h-60 overflow-y-auto">
      {(strategy.enhancements_applied ?? []).slice().reverse().map((e, i) => (
        <div key={i} className="flex items-center gap-2 text-sm">
          <Badge variant={e.kept ? 'default' : 'secondary'} className="text-xs">
            {e.stage}
          </Badge>
          <span className="text-muted-foreground">v{e.version}</span>
          <span className={
            e.fitness_after > e.fitness_before ? 'text-green-400' : 'text-muted-foreground'
          }>
            {e.fitness_before.toFixed(3)} → {e.fitness_after.toFixed(3)}
          </span>
          {!e.kept && <span className="text-xs text-red-400">reverted</span>}
        </div>
      ))}
    </div>
  </CardContent>
</Card>
```

- [ ] **Step 3: Add version history section**

```tsx
{/* Version History */}
{versions && versions.length > 0 && (
  <Card>
    <CardHeader>
      <CardTitle>Version History</CardTitle>
    </CardHeader>
    <CardContent>
      <div className="space-y-2">
        {versions.map((v, i) => (
          <div key={i} className="flex items-center gap-3 text-sm">
            <Badge variant="outline">{v.version}</Badge>
            <span className="text-muted-foreground">{v.change_description}</span>
            <span className="text-xs">
              fitness: {v.fitness_score?.toFixed(3) ?? '—'}
            </span>
          </div>
        ))}
      </div>
    </CardContent>
  </Card>
)}
```

Use the `useStrategyVersions` hook at the top of the component:

```tsx
const { data: versions } = useStrategyVersions(Number(id));
```

- [ ] **Step 4: Add Revive button for retired strategies**

```tsx
{strategy.lifecycle_stage === 'retired' && (
  <Button
    variant="outline"
    onClick={() => revive.mutate(strategy.id)}
    disabled={revive.isPending}
  >
    {revive.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : 'Revive Strategy'}
  </Button>
)}
```

Use the `useReviveStrategy` hook:

```tsx
const revive = useReviveStrategy();
```

- [ ] **Step 5: Commit**

```bash
git add frontend/src/pages/StrategyDetail.tsx
git commit -m "feat(frontend): add fitness history, enhancement log, version history, and revive button"
```

---

## Task 14: Run Full Test Suite and Fix Issues

**Files:**
- All test files

- [ ] **Step 1: Run all tests**

Run: `cd /home/david/oanda_self_improvement && python -m pytest tests/ -v`
Expected: All tests pass

- [ ] **Step 2: Test supervisor startup**

Run: `cd /home/david/oanda_self_improvement && timeout 10 python supervisor.py --mode research 2>&1 || true`
Expected: Starts without import errors (will be killed by PID lock or timeout)

- [ ] **Step 3: Test API startup**

Run: `cd /home/david/oanda_self_improvement && python -c "from api.routers.strategies import router; print('API OK')"`
Expected: `API OK`

- [ ] **Step 4: Apply DB migrations**

Run: `cd /home/david/oanda_self_improvement && python -c "from db import init_db; init_db(); print('DB migrated')"`
Expected: `DB migrated` (creates new tables and columns)

- [ ] **Step 5: Commit any fixes**

```bash
git add -A
git commit -m "fix: resolve integration issues from full test suite"
```

---

## Task 15: Restart Services and Verify

- [ ] **Step 1: Kill existing supervisor**

```bash
pkill -f 'supervisor.py --mode research' || true
```

- [ ] **Step 2: Start new supervisor**

```bash
cd /home/david/oanda_self_improvement
nohup venv/bin/python -u supervisor.py --mode research >> logs/supervisor.log 2>&1 &
echo "PID: $!"
```

- [ ] **Step 3: Monitor first cycle**

```bash
sleep 30 && tail -20 logs/supervisor.log
```
Expected: See `research_engine_start`, `stage_start`, `stage_complete` events

- [ ] **Step 4: Verify PID guard still works**

```bash
venv/bin/python -u supervisor.py --mode research 2>&1 | head -1
```
Expected: `supervisor_already_running` error

- [ ] **Step 5: Commit final state**

```bash
git add -A
git commit -m "chore: verify services running with new research engine"
```
