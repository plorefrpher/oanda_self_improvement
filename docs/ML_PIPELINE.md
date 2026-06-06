# Machine Learning Pipeline

The ML pipeline provides an optional layer on top of traditional technical analysis strategies. It uses engineered features, triple-barrier labeling, and LightGBM/XGBoost ensemble models for meta-labeling -- deciding whether a base strategy's signal should be taken, and with what position size. All ML code lives in `ml/`.

## Architecture

```
ml/
  feature_engine.py    # 32 engineered features from OHLCV
  model_trainer.py     # LightGBM/XGBoost training pipeline
  meta_labeling.py     # Triple-barrier label generation
```

The ML strategy (`strategies/ml_strategy.py`) wraps base strategies with a trained model that filters signals by predicted confidence.

## Feature Engine (`ml/feature_engine.py`)

Generates 32 features from raw OHLCV data, organised into four categories.

### Price Features (8)

| Feature | Description |
|---|---|
| `log_ret_1` | Log return over 1 bar |
| `log_ret_4` | Log return over 4 bars (1 hour) |
| `log_ret_16` | Log return over 16 bars (4 hours) |
| `rvol_5` | Realised volatility over 5 bars |
| `rvol_20` | Realised volatility over 20 bars |
| `rvol_60` | Realised volatility over 60 bars |
| `close_ema50_dist` | Distance from close to 50-EMA, normalised by ATR |
| `hl_range_pct` | High-low range as percentage of close |

### Indicator Features (12)

| Feature | Description |
|---|---|
| `rsi_14` | Relative Strength Index (14-period) |
| `rsi_slope_5` | 5-bar slope of RSI (momentum of momentum) |
| `rsi_dist_50` | RSI distance from midpoint (50) |
| `macd_hist` | MACD histogram value |
| `macd_signal_dist` | Distance between MACD and signal line |
| `bb_pctb` | Bollinger Band %B (position within bands) |
| `bb_width_atr` | Bollinger Band width normalised by ATR |
| `atr_14` | Average True Range (14-period) |
| `atr_pctrank_100` | ATR percentile rank over 100 bars |
| `adx_14` | Average Directional Index (14-period) |
| `di_diff` | +DI minus -DI (directional imbalance) |
| `stoch_k` | Stochastic %K oscillator |

### Time Features (4)

| Feature | Description |
|---|---|
| `hour_sin` | Sine encoding of hour-of-day (cyclical) |
| `hour_cos` | Cosine encoding of hour-of-day (cyclical) |
| `dow_sin` | Sine encoding of day-of-week (cyclical) |
| `dow_cos` | Cosine encoding of day-of-week (cyclical) |

Cyclical encoding prevents the model from treating hour 23 and hour 0 as maximally distant.

### Micro Features (2)

| Feature | Description |
|---|---|
| `spread` | Current bid-ask spread |
| `spread_pctrank_100` | Spread percentile rank over 100 bars |

### Usage

```python
from ml.feature_engine import FeatureEngine

engine = FeatureEngine()
df = engine.compute_features(candle_df)  # adds 32 feature columns
cols = engine.feature_columns(df)         # list of non-NaN feature column names
```

## Triple-Barrier Labeling (`ml/meta_labeling.py`)

Implements the triple-barrier method from Marcos Lopez de Prado's *Advances in Financial Machine Learning*. This creates training labels based on which price barrier is hit first after a signal.

### The Three Barriers

```
         Upper barrier (take-profit)
         ─────────────────────────
                 ╱╲
               ╱    ╲     ╱
             ╱        ╲ ╱
    Entry ──╳──────────────────── Time barrier (max holding period)
             ╲        ╱
               ╲    ╱
                 ╲╱
         ─────────────────────────
         Lower barrier (stop-loss)
```

### Label Assignment

| Barrier hit first | Label |
|---|---|
| Upper (take-profit) | `+1` (profitable trade) |
| Lower (stop-loss) | `-1` (losing trade) |
| Time (max hold) | `0` (neutral / inconclusive) |

### Parameters

| Parameter | Default | Description |
|---|---|---|
| `tp_distance` | ATR * 2.0 | Upper barrier distance from entry |
| `sl_distance` | ATR * 1.0 | Lower barrier distance from entry |
| `max_holding_bars` | 16 (4 hours) | Time barrier in M15 bars |

### Purpose

Traditional binary labels (up/down) don't capture the nuance of whether a trade would have been profitable with realistic SL/TP. Triple-barrier labels tell the model: "given this entry, would a trade with these risk parameters have made money?"

## Model Training (`ml/model_trainer.py`)

Trains a LightGBM + XGBoost ensemble on labeled feature data.

### Training Pipeline

```
1. Load historical candles for a pair
        |
2. Compute features via FeatureEngine (32 features)
        |
3. Generate labels via MetaLabeler (triple-barrier)
        |
4. Drop NaN rows (indicator warm-up period)
        |
5. Temporal train-test split (no random shuffling)
        |
6. Train LightGBM model
        |
7. Train XGBoost model
        |
8. Ensemble predictions (average probabilities)
        |
9. Evaluate on holdout test set
        |
10. Save model to /models/
```

### Key Design Choices

**Temporal split, not random:** Financial data is time-dependent. Random splits leak future information into training, creating unrealistically optimistic results. The split is purely chronological -- train on older data, test on newer data.

**Ensemble of two models:** LightGBM and XGBoost have different inductive biases. Their averaged predictions are more robust than either alone.

**No feature selection in training:** All 32 features are provided to the model. Feature importance is measured post-training for interpretation, not for pruning (the tree models handle irrelevant features naturally).

### Evaluation Metrics

| Metric | Target | Description |
|---|---|---|
| Accuracy | > 55% | Proportion of correct labels |
| Precision (class +1) | > 50% | Of predicted wins, how many actually won |
| Log loss | < 0.65 | Calibration of probability estimates |
| Feature importance (MDI) | Reported | Mean Decrease in Impurity for interpretation |

## ML Strategy (`strategies/ml_strategy.py`)

The ML strategy wraps one or more base strategies, using the trained model as a signal filter.

### How It Works

1. Base strategy generates a BUY or SELL signal
2. ML model evaluates the current market features
3. If model confidence exceeds threshold, the signal passes
4. If model confidence is below threshold, the signal is suppressed

This is **meta-labeling**: the base strategy decides direction, the ML model decides whether to trade.

### Parameters

| Parameter | Default | Description |
|---|---|---|
| `confidence_threshold` | 0.6 | Minimum model probability to take a signal |
| `model_path` | `models/` | Directory containing trained model files |
| `retrain_interval_days` | 30 | How often to retrain on new data |

## Feature Importance Analysis

After training, three methods assess which features drive model decisions:

### Mean Decrease in Impurity (MDI)

Built into tree models. Measures how much each feature reduces impurity (Gini or entropy) across all splits. Fast but biased towards high-cardinality features.

### Mean Decrease in Accuracy (MDA)

Permutation importance. Shuffles each feature column and measures the drop in accuracy. Slower but unbiased. Accounts for feature interactions.

### Single Feature Importance (SFI)

Trains a model on each feature individually. Measures standalone predictive power. Useful for identifying features that are individually strong vs only useful in combination.

## Regime Detection Integration

The regime detector (`analysis/regime_detector.py`) provides market state context that can be used as an additional feature or filter:

| Regime | Description | Trading implication |
|---|---|---|
| `trending_up` | Sustained upward movement | Favour trend-following longs |
| `trending_down` | Sustained downward movement | Favour trend-following shorts |
| `ranging` | Mean-reverting, no clear trend | Favour mean-reversion strategies |
| `high_vol` | Elevated volatility, no clear direction | Reduce position sizes or stand aside |

The regime detector uses an ensemble of three classifiers (majority vote):
1. **Gaussian HMM** (3 hidden states) -- classifies by return/volatility characteristics
2. **GARCH(1,1)** -- models time-varying conditional volatility
3. **Wasserstein distance** -- detects distribution shifts in rolling windows

## Integration with Strategy Lifecycle

ML models are not traded independently. They enhance existing strategies:

1. **Research/Build:** Base strategy is developed with technical indicators
2. **Backtest:** Base strategy validated with historical data
3. **ML overlay:** Train model on base strategy's entry points
4. **Combined backtest:** Re-run backtest with ML filter applied
5. **Optimise:** Walk-forward optimise both base params and ML threshold
6. **Demo:** Deploy combined strategy to demo trading
