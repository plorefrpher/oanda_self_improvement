# Validation Pipeline

The system uses four complementary validation methods to guard against overfitting and ensure strategies have genuine predictive power. No strategy advances past the optimise stage without passing all four.

## Overview

```
Strategy Candidate
        |
        v
+-------------------+    Pass: PF > 1.0, 30+ trades, Sharpe > 0
| Walk-Forward      |--------------------------------------------+
| Optimisation      |                                            |
+-------------------+    Result: WFE, best params per window     |
        |                                                        |
        v                                                        |
+-------------------+    Pass: Deflated Sharpe > 0               |
| Combinatorial     |--------------------------------------------+
| Purged CV (CPCV)  |                                            |
+-------------------+    Result: deflated Sharpe, path Sharpes   |
        |                                                        |
        v                                                        |
+-------------------+    Pass: prob_profit > 60%                 |
| Monte Carlo       |--------------------------------------------+
| Simulation        |                                            |
+-------------------+    Result: prob_profit, risk_of_ruin       |
        |                                                        |
        v                                                        |
+-------------------+    Pass: sensitivity within 20%            |
| Parameter         |--------------------------------------------+
| Sensitivity       |                                            |
+-------------------+                                            |
        |                                                        |
        v                                                        |
  PROMOTION (if all gates pass)                                  |
  CPCV deflated Sharpe > 0 AND MC prob_profit > 60%             |
```

---

## 1. Walk-Forward Optimisation (WFO)

**File**: `analysis/walk_forward.py`

### What It Is

Walk-forward optimisation splits historical data into rolling in-sample (IS) and out-of-sample (OOS) windows. Parameters are optimised on the IS window, then tested on the unseen OOS window. This simulates the real-world process of optimising on past data and trading on future data.

### How It Works

```
Window 1:  [====IS (5 wks)====][OOS (1 wk)]
Window 2:       [====IS (5 wks)====][OOS (1 wk)]
Window 3:            [====IS (5 wks)====][OOS (1 wk)]
  ...
```

1. For each window:
   a. **Optimise** on IS data using Optuna TPE sampler (200 trials)
   b. **Backtest** the best parameters on OOS data
   c. Compute **Walk-Forward Efficiency**: `WFE = OOS_Sharpe / IS_Sharpe`
   d. Run **parameter sensitivity** test: perturb best params by +/-20%

2. Aggregate results:
   - `overall_wfe`: mean WFE across all windows
   - `overall_oos_sharpe`: mean OOS Sharpe
   - `sensitivity_pass_rate`: fraction of windows where perturbation test passed

### Configuration

From `config/settings.yaml`:

| Parameter | Value |
|---|---|
| in_sample_weeks | 5 |
| out_of_sample_weeks | 1 |
| min_wfe | 0.5 |
| optuna_trials | 200 |
| min_trades_for_significance | 30 |

### Interpretation

| WFE | Interpretation |
|---|---|
| > 0.7 | Excellent - strategy retains most of its edge out-of-sample |
| 0.5 - 0.7 | Good - some degradation but still viable |
| 0.3 - 0.5 | Marginal - significant edge decay, needs investigation |
| < 0.3 | Poor - likely overfit, candidate for retirement |

### Promotion Gate

- `optimise -> demo_testing` requires `WFE >= 0.5`
- Retirement triggered when `WFE < 0.3`

---

## 2. Combinatorial Purged Cross-Validation (CPCV)

**File**: `analysis/purged_cv.py`

### What It Is

CPCV is a method from Marcos Lopez de Prado's "Advances in Financial Machine Learning" that generates all C(N, k) combinations of test folds from N splits, with purging and embargo to prevent information leakage.

Unlike standard k-fold CV, CPCV:
- Tests every possible combination of test groups (not just N splits)
- Purges observations near test boundaries to prevent look-ahead bias
- Applies an embargo after each test fold to prevent lagged information leakage
- Produces a distribution of Sharpe ratios rather than a single estimate

### How It Works

```
Data:  |---Fold 1---|---Fold 2---|---Fold 3---|---Fold 4---|---Fold 5---|---Fold 6---|

Combination 1: Test = {1, 2}, Train = {3, 4, 5, 6} (with purge/embargo)
Combination 2: Test = {1, 3}, Train = {2, 4, 5, 6} (with purge/embargo)
Combination 3: Test = {1, 4}, Train = {2, 3, 5, 6} (with purge/embargo)
  ...
Combination 15: Test = {5, 6}, Train = {1, 2, 3, 4} (with purge/embargo)

Total: C(6, 2) = 15 paths
```

### Parameters

| Parameter | Value | Description |
|---|---|---|
| n_splits | 6 | Number of time-ordered folds |
| n_test_groups | 2 | Number of folds used as test in each combination |
| purge_bars | 4 | Bars removed before each test boundary |
| embargo_bars | 4 | Bars removed after each test boundary |

With 6 splits and 2 test groups, this generates C(6,2) = **15 unique backtest paths**.

### Purging and Embargo

```
     |--purge--|--TEST FOLD--|--embargo--|
     <--4 bars-><---fold----><--4 bars-->
                                         |---TRAIN (continues)-->
```

- **Purge**: Removes 4 bars before the test fold starts to prevent leaking indicator lookback values
- **Embargo**: Removes 4 bars after the test fold ends to prevent serial correlation

### Deflated Sharpe Ratio

After computing Sharpe ratios across all 15 paths, the system applies Lopez de Prado's Deflated Sharpe Ratio (DSR) to adjust for multiple testing:

```
DSR = P(true Sharpe > 0 | observed Sharpe, n_trials, skew, kurtosis)
```

The formula:
1. Compute the expected maximum Sharpe under the null hypothesis (all strategies are random)
2. Adjust for return distribution skew and excess kurtosis
3. Compute the probability that the observed Sharpe exceeds the expected random maximum

### CPCV Result

```python
@dataclass
class CPCVResult:
    n_paths: int              # 15 (for 6 splits, 2 test groups)
    mean_sharpe: float        # Mean Sharpe across all paths
    std_sharpe: float         # Standard deviation of path Sharpes
    mean_pf: float            # Mean profit factor
    prob_of_loss: float       # % of paths with negative Sharpe
    deflated_sharpe: float    # DSR-adjusted Sharpe (the key metric)
    path_sharpes: list[float] # Individual path Sharpes
```

### Promotion Gate

- **Deflated Sharpe > 0**: The strategy's Sharpe must survive the multiple-testing adjustment

---

## 3. Monte Carlo Simulation

**File**: `analysis/monte_carlo.py`

### What It Is

Monte Carlo simulation tests strategy robustness by running thousands of randomised variations of the backtest results. It answers: "How likely is this strategy to be profitable if conditions change slightly?"

### Three Simulation Methods

#### Method 1: Trade Resampling

Shuffles the order of trades to test path dependency. If a strategy's profitability depends heavily on the sequence of wins and losses, it is fragile.

```
Original: [+10, -5, +15, -3, +8, -12, +20]
Sim 1:    [+15, +8, -3, -12, +20, +10, -5]
Sim 2:    [-5, +20, -12, +10, +15, -3, +8]
  ... x 1000 simulations
```

For each simulation: compute Sharpe, profit factor, max drawdown, total PnL.

#### Method 2: Returns Bootstrap

Bootstrap (sample with replacement) from the trade PnL distribution. This tests how the strategy performs with a different sample from the same distribution.

```
Original trades: [+10, -5, +15, -3, +8]
Bootstrap 1:     [+15, +15, -5, +8, -3]    (note: +15 appears twice)
Bootstrap 2:     [-3, +10, +10, -5, +8]
  ... x 1000 simulations
```

#### Method 3: Parameter Perturbation

Randomly perturbs each parameter within its bounds and re-runs the backtest. This tests parameter sensitivity: is the strategy profitable only at one exact parameter set, or across a range?

```
Original: {fast_ema: 15, slow_ema: 50, atr_sl_mult: 1.0}
Perturb 1: {fast_ema: 13, slow_ema: 47, atr_sl_mult: 1.1}
Perturb 2: {fast_ema: 17, slow_ema: 53, atr_sl_mult: 0.9}
  ... uses ProcessPoolExecutor (MAX_WORKERS=6)
```

### Monte Carlo Result

```python
@dataclass
class MonteCarloResult:
    n_simulations: int

    # Trade resampling
    resample_mean_sharpe: float
    resample_prob_of_loss: float
    resample_5th_pctile_pnl: float    # worst case (5th percentile)
    resample_95th_pctile_pnl: float   # best case (95th percentile)

    # Bootstrap
    bootstrap_mean_sharpe: float
    bootstrap_prob_of_loss: float
    bootstrap_confidence_interval: tuple[float, float]  # 95% CI

    # Parameter perturbation
    param_mean_sharpe: float
    param_robust: bool   # True if >60% of perturbations are profitable

    # Overall
    overall_prob_of_profit: float  # combined across all methods
    risk_of_ruin: float           # probability of hitting max drawdown
    expected_max_drawdown: float
```

### Promotion Gate

- **MC prob_profit > 60%**: The combined probability of profit across all three Monte Carlo methods must exceed 60%
- The `risk_of_ruin` and `expected_max_drawdown` are tracked in the Strategy model for monitoring

---

## 4. Parameter Sensitivity Analysis

Embedded within the walk-forward optimiser, sensitivity analysis verifies that the optimised parameters are not at a sharp peak (which would indicate overfitting).

### How It Works

1. Take the best parameters from each WFO window
2. Perturb each parameter by +/-20% (the `sensitivity_tolerance_pct` from thresholds.yaml)
3. Re-backtest with perturbed parameters
4. Check if performance degrades by more than 50%

### Pass Criteria

- A window passes sensitivity if the perturbed Sharpe is at least 50% of the original Sharpe
- The overall `sensitivity_pass_rate` is the fraction of windows that pass
- Required for `optimise -> demo_testing` promotion

---

## Combined Promotion Requirements

For a strategy to advance from `optimise` to `demo_testing`, it must satisfy ALL of:

| Requirement | Source | Threshold |
|---|---|---|
| Walk-Forward Efficiency | WFO | >= 0.5 |
| Deflated Sharpe Ratio | CPCV | > 0 |
| Probability of Profit | Monte Carlo | > 60% |
| Parameter Sensitivity | WFO | passes at +/-20% |
| Sharpe Ratio | WFO OOS | >= 0.5 |
| Human Approval | Telegram | Required |

This multi-layered validation is designed to eliminate strategies that appear profitable due to overfitting, data snooping, or multiple testing bias.
