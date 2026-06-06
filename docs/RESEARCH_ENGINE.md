# Research & Improvement Engine

## Overview

The research engine is an always-on process (`supervisor.py --mode research`) that continuously discovers, builds, validates, and promotes new trading strategies. It runs as a systemd service (`strategy-research.service`) with a 2GB memory limit.

```
+---------------------------+
|    Research Queue (DB)    |
|  prioritised directions   |
+-------------+-------------+
              |
              v
+-------------+-------------+
|   Research Agent          |
|   (agents/research_agent) |
|                           |
|   1. Pick direction       |
|   2. Generate strategy    |
|   3. Write code           |
|   4. Register in DB       |
+-------------+-------------+
              |
              v
+-------------+-------------+
| Parameter Explorer        |
| (analysis/parameter_      |
|  explorer.py)             |
|                           |
| Broad exploration across: |
| - Parameter variations    |
| - Session windows         |
| - Pair groupings          |
| - Indicator overlays      |
+-------------+-------------+
              |
              v
+-------------+-------------+
| Walk-Forward Optimisation |
| + CPCV + Monte Carlo      |
| (see VALIDATION.md)       |
+-------------+-------------+
              |
              v
+-------------+-------------+
| Promote or Retire         |
+---------------------------+
```

---

## Research Loop

The research engine cycles continuously through:

1. **Check the research queue** for the highest-priority pending item
2. **Pick a direction** -- if the queue is empty, explore autonomously based on portfolio gaps
3. **Build a strategy candidate** using the research agent
4. **Backtest** the candidate on historical data
5. **Validate** with WFO, CPCV, and Monte Carlo
6. **Promote** if gates pass, or retire with logged reasons
7. **Repeat**

If a strategy family is exhausted (repeated failures), the engine pivots to a new family.

---

## Broad Exploration

**File**: `analysis/parameter_explorer.py`

The parameter explorer generates smart variations across multiple dimensions, not just parameter values.

### Dimension 1: Parameter Variations

Multiple sampling strategies:

| Method | Description |
|---|---|
| Random | Uniform random within parameter bounds |
| Latin Hypercube | Space-filling design for better coverage |
| Perturbation | Small changes (+/-20%) from current best |
| Literature configs | Pre-defined parameter sets from trading books |

### Dimension 2: Session Windows

Each parameter set is tested across different trading sessions:

| Session | Hours (UTC) | Rationale |
|---|---|---|
| London only | 07:00-16:00 | Highest EUR/GBP liquidity |
| New York only | 12:00-21:00 | Highest USD liquidity |
| Overlap | 12:00-16:00 | Maximum global liquidity |
| Asian only | 00:00-09:00 | JPY/AUD/NZD liquidity |
| Full day | 00:00-24:00 | No session filter |

### Dimension 3: Pair Groupings

Strategies are tested on different pair groups to find the best instrument fit:

| Group | Pairs |
|---|---|
| Single pair | Each major pair individually |
| EUR group | EUR_USD, EUR_GBP, EUR_JPY, EUR_AUD, EUR_CAD, EUR_NZD |
| GBP group | GBP_USD, GBP_JPY, GBP_AUD, GBP_CAD, GBP_NZD |
| JPY group | USD_JPY, EUR_JPY, GBP_JPY, AUD_JPY, NZD_JPY, CAD_JPY, CHF_JPY |
| Commodity | AUD_USD, NZD_USD, USD_CAD |
| All majors | All 7 major pairs |

### Dimension 4: Indicator Overlays

Optional filters that can be combined with any strategy:

| Overlay | Description |
|---|---|
| ADX filter | Only trade when ADX > 25 (trending market) |
| Bollinger Band filter | Only trade outside BB (volatility expansion) |
| Trend filter | Only trade in direction of 200-EMA |
| Volume filter | Only trade when volume above average |

### Dimension 5: Exit Profiles

Different risk:reward configurations tested:

| Profile | SL Mult | TP Mult | R:R |
|---|---|---|---|
| Tight | 0.8x ATR | 1.5x ATR | 1:1.875 |
| Standard | 1.0x ATR | 2.0x ATR | 1:2 |
| Wide | 1.5x ATR | 2.5x ATR | 1:1.67 |
| Extended | 2.0x ATR | 4.0x ATR | 1:2 |

### Dimension 6: Day-of-Week Filters

Test whether strategies perform better on specific days:

| Filter | Trading Days |
|---|---|
| Full week | Monday-Friday |
| Mid-week | Tuesday-Thursday |
| No Monday | Tuesday-Friday |
| No Friday | Monday-Thursday |

### Dimension 7: R:R Matrix

Systematic grid search across SL and TP multiplier combinations.

### Parallel Execution

All backtest variations run in parallel using `ProcessPoolExecutor` with `MAX_WORKERS=6`, leaving 4 CPU cores free for the trading engine and other services.

---

## Per-Pair Optimisation

After finding a globally good parameter set, the system further optimises parameters for each individual pair:

1. Take the best global parameters as a starting point
2. For each pair the strategy trades:
   a. Run Optuna optimisation on that pair's historical data
   b. Store optimised parameters in `pair_parameters` JSON column
3. During live trading, `apply_pair_params(pair)` merges pair-specific overrides

This allows, for example:
- Wider stops on GBP_JPY (high volatility)
- Tighter stops on EUR_USD (low volatility)
- Different EMA periods for trending vs ranging pairs

---

## Internet Researcher

**File**: `agents/internet_researcher.py`

An embedded knowledge base of 35+ strategy ideas drawn from trading literature:

| Source | Strategy Ideas |
|---|---|
| Alexander Elder | Triple Screen, Force Index, Elder Impulse |
| Larry Connors | Short-term mean reversion, RSI(2) |
| Perry Kaufman | Adaptive Moving Average, Efficiency Ratio |
| Kathy Lien | Session-specific strategies, carry trade |
| AFML (Lopez de Prado) | Meta-labeling, triple-barrier |
| General literature | Ichimoku, VWAP reversion, order flow proxies |

### Strategy Ideas by Asset Class

| Asset Class | Example Ideas |
|---|---|
| Forex majors | Carry trade momentum, session-specific strategies, mean-reverting ranges |
| Forex crosses | Cross-currency momentum, yield differential plays |
| Gold | Safe-haven flow momentum, USD inverse correlation |
| Indices | Trend following with mean-reversion pullbacks |
| Oil | Inventory-driven breakouts, contango/backwardation signals |
| Bonds | Yield curve momentum, flight-to-quality signals |

The supervisor calls into this module periodically to inject new research directions into the queue.

---

## Feature Importance Analysis

**File**: `ml/feature_importance.py`

Three methods to identify which features drive strategy performance:

### MDI (Mean Decrease Impurity)

Built-in feature importance from tree-based models. Fast but biased toward high-cardinality features.

### MDA (Mean Decrease Accuracy / Permutation Importance)

Shuffle each feature column and measure the drop in model accuracy. More reliable than MDI but slower.

### SFI (Single Feature Importance)

Train the model using only one feature at a time. Identifies which features are individually predictive vs only useful in combination.

---

## ML Pipeline

### Feature Engine

**File**: `ml/feature_engine.py`

Computes 30+ features from OHLCV data:

| Category | Features | Count |
|---|---|---|
| Price | Log returns (1/4/16 bar), realised vol (5/20/60), EMA distance, HL range | 8 |
| Indicators | RSI, MACD, Bollinger %B, ATR, ADX, DI diff, Stochastic %K | 12 |
| Time | Hour (sin/cos), day-of-week (sin/cos) | 4 |
| Microstructure | Spread, spread percentile rank | 2 |
| **Total** | | **~26-30** |

### Label Generator

**File**: `ml/label_generator.py`

Uses triple-barrier labeling (Lopez de Prado):
- **Upper barrier**: Take profit hit
- **Lower barrier**: Stop loss hit
- **Vertical barrier**: Maximum holding period (40 bars = 10 hours on M15)

Labels: 1 (profitable), 0 (neutral/timeout), -1 (loss).

### Trainer

**File**: `ml/trainer.py`

Trains two model types with conservative hyperparameters to prevent overfitting:

**LightGBM**:
- max_depth: 6, min_child_samples: 50
- learning_rate: 0.05, n_estimators: 300
- subsample: 0.7, colsample_bytree: 0.7

**XGBoost**:
- max_depth: 4, min_child_weight: 50
- learning_rate: 0.05, n_estimators: 300
- subsample: 0.7, colsample_bytree: 0.7

### Meta-Labeling

**File**: `analysis/meta_labeler.py`

Meta-labeling is a two-stage approach:
1. A primary model (any strategy) generates trade signals (direction)
2. A secondary ML model predicts the probability of the trade being profitable
3. Only trades where the ML model's confidence exceeds `min_confidence` (default 0.55) are executed

This improves precision without sacrificing the recall of the underlying strategy.

---

## Ensemble Combinations

The research engine also explores voting ensemble combinations:

1. Select subsets of 3-5 strategies from the registry
2. Test different `min_agreement` thresholds (2, 3, 4)
3. Backtest each combination on common pairs (EUR_USD, GBP_USD, USD_JPY)
4. Register the best performing ensemble in the database

This is triggered by `_research_ensemble_combinations()` in `supervisor.py`.

---

## Regime Detection

**File**: `analysis/regime_detector.py`

The regime detector classifies market conditions using an ensemble of three methods:

| Method | Description |
|---|---|
| Gaussian HMM (3-state) | Hidden Markov Model on log-returns + rolling volatility |
| GARCH(1,1) | Conditional volatility regime classification (low/normal/high) |
| Wasserstein distance | Rolling regime-change detector based on distribution shifts |

Final regime is determined by 2-of-3 majority vote:
- **trending_up**: Positive momentum with low-moderate volatility
- **trending_down**: Negative momentum with low-moderate volatility
- **ranging**: No clear directional bias
- **high_vol**: Elevated volatility regardless of direction

Strategies declare which regimes they are compatible with, and the backtester/signal generator filters signals accordingly.
