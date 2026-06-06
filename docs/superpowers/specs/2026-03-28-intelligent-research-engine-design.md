# Intelligent Research Engine — Design Spec

**Date:** 2026-03-28
**Status:** Approved
**Scope:** Replace static research loop with progressive enhancement pipeline, auto-retirement, ML integration, strategy versioning, and cross-strategy learning.

---

## Problem Statement

The current research engine re-backtests all 17 strategies every ~45 minutes with no improvement tracking, no stagnation detection, and no cumulative learning. Strategies are static Python files that can only have parameters tweaked — never enhanced with new indicators, session filters, or ML overlays. Multiple existing modules (parameter_explorer.broad_exploration, SESSION_WINDOWS, ML trainer, feature importance, instrument scorer, walk-forward optimizer) are built but never wired into the research pipeline.

## Design Principles

1. **Wire existing code first** — most infrastructure exists, just needs connecting
2. **Progressive enhancement** — each cycle advances one stage, not all stages every time
3. **Cumulative knowledge** — persist what works, never re-discover the same result
4. **Permanent retirement** — stagnant strategies are removed, not zombie-cycled
5. **Strategy versioning** — every modification creates a snapshot for rollback
6. **Composite fitness** — all decisions use a weighted multi-metric score

---

## 1. Composite Fitness Score

**File:** `analysis/fitness.py` (new)

Weighted composite of 5 metrics, all normalized to [0, 1]:

| Metric | Weight | Normalization |
|--------|--------|---------------|
| Sharpe Ratio | 25% | clamp(-2, 4) → scale to [0, 1] |
| Sortino Ratio | 20% | clamp(-2, 6) → scale to [0, 1] |
| Profit Factor | 20% | clamp(0, 3) → scale to [0, 1] |
| MC Prob of Profit | 20% | already [0, 1] |
| MC Risk of Ruin (inverted) | 15% | 1 - value (already [0, 1]) |

**Function:** `compute_fitness(sharpe, sortino, pf, mc_prob_profit, mc_risk_of_ruin) -> float`

Used for: promotion gates, retirement decisions, research priority, ranking.

---

## 2. DB Schema Changes

**File:** `db/models.py`

### Strategy table — new fields:

```python
# Fitness tracking
fitness_score = Column(Float, default=0.0)          # Current composite
best_ever_fitness = Column(Float, default=0.0)       # Peak fitness achieved
fitness_history = Column(Text, default="[]")          # JSON: [{cycle, score, timestamp}]

# Enhancement pipeline
enhancement_stage = Column(String, default="baseline")  # baseline|param_optimize|session_optimize|add_confluence|regime_filter|meta_label|walk_forward
stagnant_cycles = Column(Integer, default=0)             # Cycles with no improvement
enhancements_applied = Column(Text, default="[]")        # JSON log of what was tried + result

# Session/day optimization
best_session = Column(Text, default=None)   # JSON: {pair: session_window_name}
best_days = Column(Text, default=None)      # JSON: {pair: [0,1,2,3,4]} (Mon-Fri)

# ML persistence
ml_model_path = Column(String, default=None)  # Path to saved meta-labeler model
ml_threshold = Column(Float, default=None)     # Meta-labeler confidence threshold

# Versioning
version = Column(String, default="1.0.0")  # Semantic version (already exists, currently static)
```

### New table: `strategy_versions`

```python
class StrategyVersion:
    id = Column(Integer, primary_key=True)
    strategy_name = Column(String, nullable=False, index=True)
    version = Column(String, nullable=False)        # "1.0.0", "1.1.0", "2.0.0"
    code_snapshot = Column(Text)                     # Full Python source
    parameters = Column(Text)                        # JSON params at this version
    pair_parameters = Column(Text)                   # JSON pair-specific params
    fitness_score = Column(Float)                    # Fitness when version was created
    enhancement_stage = Column(String)               # Stage at snapshot time
    enhancements_applied = Column(Text)              # JSON log at snapshot time
    best_session = Column(Text)                      # Session config at snapshot
    best_overlay = Column(String)                    # Overlay config at snapshot
    ml_model_path = Column(String)                   # ML model at snapshot
    change_description = Column(String)              # What changed: "Added RSI confluence filter"
    created_at = Column(DateTime, default=utcnow)
```

Retention: keep last 10 versions per strategy. Auto-prune oldest on insert.

### New table: `backtest_cache`

```python
class BacktestCache:
    id = Column(Integer, primary_key=True)
    cache_key = Column(String, unique=True, index=True)  # hash(strategy, params, data_hash, overlays)
    strategy_name = Column(String, nullable=False)
    fitness_score = Column(Float)
    sharpe = Column(Float)
    sortino = Column(Float)
    profit_factor = Column(Float)
    win_rate = Column(Float)
    trade_count = Column(Integer)
    max_drawdown = Column(Float)
    mc_prob_profit = Column(Float)
    mc_risk_of_ruin = Column(Float)
    result_json = Column(Text)        # Full serialized BacktestResult
    created_at = Column(DateTime, default=utcnow)
    data_timestamp = Column(DateTime)  # When candle data was last updated
```

Invalidation: delete entries where `data_timestamp < latest_candle_update`.

### New table: `strategy_insights`

```python
class StrategyInsight:
    id = Column(Integer, primary_key=True)
    pair = Column(String, nullable=False)
    indicator = Column(String, nullable=False)       # "RSI", "ADX", "MACD", etc.
    strategy_family = Column(String, nullable=False)  # trend_following, mean_reversion, breakout
    avg_fitness_contribution = Column(Float)          # How much this indicator helps
    sample_count = Column(Integer, default=0)         # How many strategies tested
    updated_at = Column(DateTime, default=utcnow)
```

---

## 3. Strategy Versioning

**File:** `analysis/strategy_versioner.py` (new)

### Functions:

- `snapshot_version(strategy_name, change_description) -> str`: Read current .py file, save to `strategy_versions`, increment version. Returns new version string.
- `rollback_to_version(strategy_name, version) -> bool`: Restore .py file and DB params from snapshot.
- `rollback_to_best(strategy_name) -> bool`: Find version with highest fitness, restore it.
- `get_version_history(strategy_name) -> list[dict]`: Return version timeline with fitness.
- `prune_versions(strategy_name, keep=10)`: Delete oldest versions beyond retention limit.

### Version numbering:

- Parameter-only changes: minor bump (1.0.0 → 1.1.0)
- Code changes (new indicators, logic): major bump (1.0.0 → 2.0.0)
- Session/overlay/ML config changes: patch bump (1.0.0 → 1.0.1)

### Auto-rollback rule:

After any enhancement stage, if fitness decreased vs. pre-change fitness, automatically rollback and mark that enhancement as "tried, no improvement" in `enhancements_applied`.

---

## 4. Enhancement Pipeline

**File:** `analysis/enhancement_pipeline.py` (new)

Each strategy progresses through stages. One stage per research cycle. Pipeline is stateful — stage stored in DB.

### Stage 1: BASELINE
- Backtest with current params
- Compute full metrics: Sharpe, Sortino, PF, MC (all 3 methods), WFE
- Calculate composite fitness score
- Store as baseline in fitness_history
- **Fast-track retire** if fitness < 0.15 and trade_count > 30 (clearly hopeless)
- → Next: PARAM_OPTIMIZE

### Stage 2: PARAM_OPTIMIZE
- Use `parameter_explorer.broad_exploration()` (currently unused)
- Optuna TPE sampler with 50 trials
- Test parameter variations across bounds
- If best variation improves fitness → update params, snapshot version, reset stagnation
- → Next: SESSION_OPTIMIZE

### Stage 3: SESSION_OPTIMIZE
- Test all 6 SESSION_WINDOWS per pair (currently unused)
- Test day-of-week filtering (exclude each day, measure impact)
- Persist best session + best days per pair in DB
- Snapshot version if changed
- → Next: ADD_CONFLUENCE

### Stage 4: ADD_CONFLUENCE
- **Key innovation: dynamic strategy code rewriting**
- Query `strategy_insights` for top indicators on this strategy's pairs
- Query `ml/feature_importance` results for top features
- Analyze current strategy code to identify what's missing
- Generate enhanced strategy code adding 1-2 confluence indicators
  - E.g., adx_breakout → add RSI filter + Volume confirmation
  - E.g., ema_crossover → add MACD histogram confirmation
- Snapshot version BEFORE rewrite
- Backtest new version
- If fitness improved → keep. If not → auto-rollback to snapshot
- → Next: REGIME_FILTER

### Stage 5: REGIME_FILTER
- Run backtester with `enforce_regime_filter=True`
- Test all regime combinations for this strategy family
- If regime filtering improves fitness → permanently enable (store in DB)
- Test HTF bias combinations
- Snapshot version if changed
- → Next: META_LABEL

### Stage 6: META_LABEL
- Train MetaLabeler using `feature_builder` + `triple_barrier` labels
- Use `MLTrainer.walk_forward_train()` for proper validation (currently unused)
- Test thresholds: 0.50, 0.55, 0.60, 0.65
- If ML filter improves fitness → persist model to disk, store path + threshold in DB
- → Next: WALK_FORWARD

### Stage 7: WALK_FORWARD
- Fix broken WFO call (wrong args)
- Run WalkForwardOptimiser with corrected signature
- Compute WFE and sensitivity pass rate
- Run full Monte Carlo (all 3 methods including parameter perturbation — currently unused)
- Final fitness assessment
- **If fitness improved at any point in the pipeline** → reset stagnant_cycles, loop to Stage 2
- **If no improvement across full pipeline** → increment stagnant_cycles
- **If stagnant_cycles >= 5** → permanently retire

### Enhancement logging:

Each stage records to `enhancements_applied`:
```json
{
  "stage": "add_confluence",
  "cycle": 42,
  "timestamp": "2026-03-28T10:00:00Z",
  "action": "Added RSI(14) filter to adx_breakout",
  "fitness_before": 0.35,
  "fitness_after": 0.42,
  "kept": true,
  "version": "2.0.0"
}
```

---

## 5. Auto-Retirement Rules

Strategies are permanently retired (no zombie un-retire loop) when:

1. **Stagnation**: `stagnant_cycles >= 5` (full pipeline run 5 times with no improvement)
2. **Fast-track**: fitness < 0.15 after Stage 1 baseline with > 30 trades
3. **Risk gate**: MC Risk of Ruin > 30% after Stage 7
4. **No trades**: Strategy produces 0 trades across all pairs after Stage 3

Retirement records:
- `retired_reason`: detailed explanation (e.g., "Stagnant: 5 cycles, best fitness 0.28, tried: param_optimize, session_optimize, add_confluence(RSI), regime_filter, meta_label")
- `enhancements_applied`: full log of everything attempted
- `fitness_history`: complete fitness timeline

Retired strategies are **never automatically revived**. Manual revival only via frontend "Revive" button or Telegram command.

---

## 6. Smart Research Loop

**File:** `supervisor.py` — rewrite `run_research_engine()`

### Per-cycle flow:

1. **Score and sort** all active (non-retired) strategies by fitness
2. **Skip** strategies tested < 30 min ago with no state changes
3. **Check backtest cache** before any backtest — skip if cache hit
4. **Advance each strategy one enhancement stage**
5. **Track improvement** — update fitness_history, check for stagnation
6. **Auto-retire** if rules triggered
7. **Build new strategies** from ideas when < 5 active strategies in pipeline
8. **Update strategy_insights** with cross-strategy learning
9. **Adaptive sleep**: 2 min if early-stage strategies exist, 10 min if all are Stage 5+

### Resource awareness:
- Check `os.getloadavg()` before spawning parallel backtests
- Cap workers at `max(1, cpu_count - load_avg)` to avoid overload

---

## 7. Session & Day Optimization (Stage 3)

Use existing `SESSION_WINDOWS` from `parameter_explorer.py`:

```python
SESSION_WINDOWS = {
    "london_only": [(7, 16)],
    "ny_only": [(12, 21)],
    "overlap_only": [(12, 16)],
    "asian_only": [(0, 9)],
    "full_day": [(0, 24)],
    "london_ny": [(7, 16), (12, 21)],
}
```

Additionally test day-of-week filtering:
- Backtest excluding each day independently
- If excluding a day improves fitness → store in `best_days`
- Common pattern: Friday exclusion (thin liquidity), Monday exclusion (gap risk)

Results stored per-pair: `best_session = {"EUR_USD": "overlap_only", "GBP_USD": "london_only"}`

---

## 8. ML Integration (Using Existing Code)

### Feature Importance → Strategy Enhancement (Stage 4)

1. Run `FeatureImportanceAnalyser.full_analysis()`
2. Get top 10 features ranked by MDI + MDA + SFI
3. Map features back to indicators (e.g., "rsi_slope" → "RSI")
4. If strategy doesn't use a top-3 indicator → flag for ADD_CONFLUENCE
5. Store results in `strategy_insights` table for cross-strategy learning

### Meta-labeler Persistence (Stage 6)

1. Train `MetaLabeler` with proper walk-forward validation
2. Save model to `models/{strategy_name}_meta_v{version}.pkl`
3. Store path in `Strategy.ml_model_path`
4. Store threshold in `Strategy.ml_threshold`
5. On subsequent backtests, load persisted model instead of retraining

### Walk-Forward ML (Stage 6)

Use existing `MLTrainer.walk_forward_train()` (currently never called):
- Train on rolling IS windows
- Validate on OOS windows
- Only persist if OOS performance > baseline

---

## 9. Promotion Gates

Using composite fitness + existing `thresholds.yaml`:

### Backtest → Optimise (auto-approved)
- fitness > 0.4
- PF > 1.0
- Trades > 50
- Sharpe > 0.3

### Optimise → Demo Testing (human approval required)
- fitness > 0.6
- WFE > 0.5
- MC Risk of Ruin < 15%
- MC Prob Profit > 60%
- Sortino > 0.5
- Signal correlation < 0.6 with existing promoted strategies (use `instrument_scorer.correlation_check()`, currently never called)

### Demo Testing → Live Ready (human approval required)
- Live metrics within 20% of backtest (use `performance.compare_backtest_live()`)
- Min 2 weeks in demo
- Max drawdown < 2x backtest max drawdown

---

## 10. Daily Supervisor as Portfolio Manager

**File:** `supervisor.py` — rewrite `run_daily_cycle()`

1. **Review research progress**: summarize enhancement stage of each strategy, fitness trends
2. **Run promotion gates**: check if any strategy qualifies for promotion
3. **Auto-retire backup**: catch any strategies the research loop missed
4. **Portfolio health**: check account balance, drawdown, open positions
5. **Gap detection**: if < 3 active strategies in backtest+, trigger new strategy building
6. **Telegram report**: detailed daily summary with fitness trends, promotions, retirements, research progress

---

## 11. Cross-Strategy Learning

**After each research cycle:**

1. For each strategy that was tested, record which indicators it uses and its fitness per pair
2. Update `strategy_insights` table: running average of fitness contribution per (pair, indicator, family)
3. When building new strategies (Stage 4 ADD_CONFLUENCE or new strategy creation):
   - Query insights for target pair
   - Prioritize indicators with highest avg_fitness_contribution
   - Avoid indicators with negative contribution

Example: if RSI consistently improves fitness for EUR_USD trend-following strategies, new trend strategies for EUR_USD should include RSI.

---

## 12. Backtest Result Caching

**File:** `analysis/cache.py` (new)

```python
def cache_key(strategy_name, params, data_hash, overlays) -> str:
    """Deterministic hash for backtest configuration."""

def get_cached(key) -> BacktestResult | None:
    """Return cached result if exists and data is fresh."""

def store_cache(key, result, data_timestamp):
    """Store backtest result in cache."""

def invalidate_stale(latest_data_timestamp):
    """Remove cache entries older than latest data."""
```

Integration: wrap the `Backtester.run()` calls in enhancement pipeline with cache check.

---

## 13. Bug Fixes (While We're Here)

1. **walk_forward call** (supervisor.py ~line 831): passes `strategy_name` (string) but `run()` expects `strategy` (BaseStrategy object). Fix: load strategy from registry.
2. **triple_barrier params** (supervisor.py ~line 686): assumes all strategies have `atr_tp_mult`/`atr_sl_mult`. Fix: add fallback defaults.
3. **Un-retire zombie loop** (supervisor.py line 1066): removes all retirements every 3rd cycle. Fix: DELETE this code entirely.

---

## 14. Frontend Changes

### Strategies list page:
- Add `enhancement_stage` badge on each strategy card
- Add `fitness_score` column
- Show fitness trend arrow (↑ improving, → stagnant, ↓ declining)

### Strategy detail page:
- Show fitness history as sparkline/mini chart
- Show enhancement log (what was tried, what worked)
- Show version history with fitness per version
- Show best session and day config per pair

### Retired strategies tab:
- Show retirement reason (detailed)
- Show final fitness score and peak fitness
- Show full enhancement log
- "Revive" button → resets to Stage 1 baseline, clears stagnation counter

---

## Files to Create/Modify

### New files:
- `analysis/fitness.py` — composite fitness score
- `analysis/enhancement_pipeline.py` — the 7-stage pipeline
- `analysis/strategy_versioner.py` — versioning + rollback
- `analysis/cache.py` — backtest result caching

### Modified files:
- `db/models.py` — new fields + 3 new tables
- `supervisor.py` — rewrite research engine + daily cycle
- `config/thresholds.yaml` — add fitness-based promotion gates
- `api/routers/strategies.py` — expose new fields, version history, revive endpoint
- `frontend/src/pages/Strategies.tsx` — enhancement stage, fitness score
- `frontend/src/pages/StrategyDetail.tsx` — fitness history, version history, enhancement log, revive button

### Existing files to wire up (no changes needed, just call them):
- `analysis/parameter_explorer.py` — broad_exploration(), SESSION_WINDOWS
- `analysis/instrument_scorer.py` — rank_pairs(), correlation_check()
- `analysis/walk_forward.py` — fix call args only
- `analysis/monte_carlo.py` — enable parameter perturbation method
- `ml/feature_engine.py` — compute_features() in pipeline
- `ml/trainer.py` — walk_forward_train()
- `ml/feature_importance.py` — full_analysis() results fed back
