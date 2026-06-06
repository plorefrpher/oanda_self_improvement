# Strategy Documentation

## BaseStrategy Interface

Every strategy extends `BaseStrategy` (defined in `strategies/base.py`) and must implement:

```python
class BaseStrategy(ABC):
    # Identity
    name: str           # unique identifier (e.g. "ema_crossover")
    family: str         # "trend_following" | "mean_reversion" | "breakout"
    version: str        # semantic version

    # Tuneable parameters and their optimisation bounds
    parameters: dict[str, Any]                    # e.g. {"fast_ema": 15, "atr_sl_mult": 1.0}
    parameter_bounds: dict[str, tuple[float, float]]  # e.g. {"fast_ema": (5, 30)}

    # Target pairs and regime compatibility
    pairs: list[str]
    compatible_regimes: list[str]   # subset of: trending_up, trending_down, ranging, high_vol
    session_hours: list[tuple[int, int]]  # UTC hour ranges

    # Per-pair optimised parameters (populated from DB)
    pair_params: dict[str, dict[str, Any]]

    # Abstract methods every strategy MUST implement:
    def required_indicators(self) -> list[str]: ...
    def calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame: ...
    def generate_signal(self, df: pd.DataFrame, pair: str, regime: str | None = None) -> Signal: ...
```

### Signal Dataclass

```python
@dataclass(frozen=True)
class Signal:
    direction: Direction          # BUY | SELL | HOLD
    entry_price: float = 0.0
    stop_loss: float = 0.0
    take_profit: float = 0.0
    confidence: float = 0.0       # 0.0 - 1.0
    reason: str = ""
    max_holding_bars: int = 40    # vertical barrier for triple-barrier labeling
```

### Registration

Strategies are registered using the `@register` decorator:

```python
from strategies.registry import register

@register
class MyStrategy(BaseStrategy):
    name = "my_strategy"
    family = "trend_following"
    ...
```

Auto-discovery imports all modules in `strategies/` at startup, executing `@register` decorators.

---

## Strategy Catalog

### Trend Following (8 strategies)

#### 1. EMA Crossover (`ema_crossover`)

| Attribute | Value |
|---|---|
| Family | trend_following |
| Regimes | trending_up, trending_down |
| Pairs | EUR_USD, GBP_USD, USD_JPY, USD_CHF, AUD_USD, USD_CAD, NZD_USD |
| Sessions | London (07-16), New York (12-21) |

**Indicators**: Triple EMA (fast/mid/slow), RSI, ATR

**Entry Logic**:
- **BUY**: Fast EMA crosses above both mid and slow EMA, RSI > 50, higher-TF bias bullish or neutral, session active
- **SELL**: Fast EMA crosses below both mid and slow EMA, RSI < 50, higher-TF bias bearish or neutral, session active

**Default Parameters**:

| Parameter | Default | Bounds |
|---|---|---|
| fast_ema | 15 | 5 - 30 |
| mid_ema | 25 | 15 - 50 |
| slow_ema | 50 | 30 - 100 |
| rsi_period | 14 | 7 - 21 |
| atr_period | 14 | 7 - 21 |
| atr_sl_mult | 1.0 | 0.5 - 2.5 |
| atr_tp_mult | 2.0 | 1.0 - 4.0 |

---

#### 2. EMA MACD Composite (`ema_macd_composite`)

| Attribute | Value |
|---|---|
| Family | trend_following |
| Regimes | trending_up, trending_down |
| Pairs | EUR_USD, GBP_USD, USD_JPY |
| Sessions | London + New York (default) |

**Indicators**: EMA(50), MACD(12,26,9), RSI(14), ATR

**Entry Logic**:
- **BUY**: Price > EMA50, MACD crosses above signal, RSI > 40 and < 70
- **SELL**: Price < EMA50, MACD crosses below signal, RSI > 30 and < 60

**Default Parameters**:

| Parameter | Default | Bounds |
|---|---|---|
| ema_period | 50 | 30 - 80 |
| macd_fast | 12 | 8 - 16 |
| macd_slow | 26 | 20 - 35 |
| macd_signal | 9 | 5 - 12 |
| rsi_period | 14 | 10 - 21 |
| atr_sl_mult | 1.5 | 0.8 - 2.5 |
| atr_tp_mult | 2.5 | 1.5 - 4.0 |

---

#### 3. CCI Trend (`cci_trend`)

| Attribute | Value |
|---|---|
| Family | trend_following |
| Regimes | trending_up, trending_down |
| Pairs | EUR_USD, GBP_USD, USD_JPY, AUD_USD |

**Indicators**: CCI(20), EMA(50), ATR

**Entry Logic**:
- **BUY**: CCI crosses above +100 (momentum breakout), price above EMA50
- **SELL**: CCI crosses below -100, price below EMA50

**Default Parameters**:

| Parameter | Default | Bounds |
|---|---|---|
| cci_period | 20 | 10 - 30 |
| cci_upper | 100 | 80 - 150 |
| cci_lower | -100 | -150 - -80 |
| ema_period | 50 | 30 - 80 |
| atr_sl_mult | 1.5 | 0.8 - 2.5 |
| atr_tp_mult | 2.5 | 1.5 - 4.0 |

---

#### 4. Multi-Timeframe Pullback (`multi_tf_pullback`)

| Attribute | Value |
|---|---|
| Family | trend_following |
| Regimes | trending_up, trending_down |
| Pairs | EUR_USD, GBP_USD, USD_JPY |

**Indicators**: EMA(50) for trend, EMA(20) for entry, RSI(14), ATR

**Entry Logic**:
- **BUY**: Price above EMA50 (trend), pulls back to EMA20, RSI enters oversold zone (40-60) and bounces
- **SELL**: Price below EMA50, rallies to EMA20, RSI enters overbought zone and drops

**Default Parameters**:

| Parameter | Default | Bounds |
|---|---|---|
| ema_trend | 50 | 30 - 80 |
| ema_entry | 20 | 10 - 30 |
| rsi_pullback_low | 40 | 35 - 50 |
| rsi_pullback_high | 60 | 50 - 65 |
| atr_sl_mult | 1.5 | 0.8 - 2.5 |
| atr_tp_mult | 2.5 | 1.5 - 4.0 |

---

#### 5. Dual EMA SAR (`dual_ema_sar`)

| Attribute | Value |
|---|---|
| Family | trend_following |
| Regimes | trending_up, trending_down |
| Pairs | EUR_USD, GBP_USD |

**Indicators**: EMA(5), EMA(55), Parabolic SAR, ATR

**Entry Logic** (Auslanco strategy adapted for M15):
- **BUY**: EMA5 > EMA55, Parabolic SAR below price
- **SELL**: EMA5 < EMA55, Parabolic SAR above price
- No trade zone when EMA55 is inside the high/low channel

**Default Parameters**:

| Parameter | Default | Bounds |
|---|---|---|
| fast_ema | 5 | 3 - 10 |
| slow_ema | 55 | 40 - 80 |
| sar_step | 0.02 | 0.01 - 0.04 |
| sar_max | 0.2 | 0.1 - 0.3 |
| atr_sl_mult | 1.5 | 0.8 - 2.5 |
| atr_tp_mult | 2.5 | 1.5 - 4.0 |

---

#### 6. Gold Momentum (`gold_momentum`)

| Attribute | Value |
|---|---|
| Family | trend_following |
| Regimes | trending_up, trending_down |
| Pairs | XAU_USD |
| Sessions | London + New York (07-21) |

**Indicators**: EMA(20), RSI(14), ATR

**Entry Logic**: Gold-specific momentum strategy with wider stops due to gold's higher volatility.
- **BUY**: Price above EMA20, RSI confirms momentum upward
- **SELL**: Price below EMA20, RSI confirms momentum downward

**Default Parameters**:

| Parameter | Default | Bounds |
|---|---|---|
| ema_period | 20 | 10 - 30 |
| rsi_period | 14 | 10 - 21 |
| atr_sl_mult | 2.0 | 1.5 - 3.0 |
| atr_tp_mult | 3.0 | 2.0 - 5.0 |

---

#### 7. Index Trend (`index_trend`)

| Attribute | Value |
|---|---|
| Family | trend_following |
| Regimes | trending_up, trending_down |
| Pairs | US30_USD, SPX500_USD, NAS100_USD, UK100_GBP |

**Indicators**: EMA(50), MACD(12,26,9), RSI(14), ATR

**Entry Logic**: Index-specific trend following using EMA + MACD composite.
- **BUY**: Price above EMA50, MACD crosses above signal, RSI confirms
- **SELL**: Price below EMA50, MACD crosses below signal, RSI confirms

**Default Parameters**:

| Parameter | Default | Bounds |
|---|---|---|
| ema_period | 50 | 30 - 80 |
| macd_fast | 12 | 8 - 16 |
| macd_slow | 26 | 20 - 35 |
| atr_sl_mult | 1.5 | 1.0 - 2.5 |
| atr_tp_mult | 2.5 | 1.5 - 4.0 |

---

#### 8. Session Momentum (`session_momentum`)

| Attribute | Value |
|---|---|
| Family | breakout |
| Regimes | ranging, high_vol |
| Pairs | EUR_USD, GBP_USD, EUR_GBP |
| Sessions | London open (07-08) |

**Indicators**: Pre-London range, RSI, ATR

**Entry Logic**: Momentum breakout at London open.
- Measure price range during pre-London hours (Asian session)
- **BUY**: Price breaks above range high with RSI > 55
- **SELL**: Price breaks below range low with RSI < 45

**Default Parameters**:

| Parameter | Default | Bounds |
|---|---|---|
| pre_london_hours | 4 | 3 - 6 |
| rsi_long_thresh | 55 | 50 - 65 |
| rsi_short_thresh | 45 | 35 - 50 |
| atr_sl_mult | 1.5 | 1.0 - 2.5 |
| atr_tp_mult | 2.5 | 1.5 - 4.0 |

---

### Breakout (5 strategies)

#### 9. London Breakout (`london_breakout`)

| Attribute | Value |
|---|---|
| Family | breakout |
| Regimes | ranging, high_vol |
| Pairs | EUR_USD, GBP_USD, USD_JPY, USD_CHF, AUD_USD, USD_CAD, NZD_USD |
| Sessions | London open (07-08) |

**Indicators**: Asian session range, RSI, ATR

**Entry Logic**: Classic London session breakout.
- Calculate Asian session high/low (00:00-07:00 UTC)
- **BUY**: Price breaks above Asian high + buffer pips, RSI > threshold
- **SELL**: Price breaks below Asian low - buffer pips, RSI < threshold

**Default Parameters**:

| Parameter | Default | Bounds |
|---|---|---|
| range_buffer_pips | 3.0 | 0 - 10 |
| rsi_threshold | 50 | 40 - 60 |
| atr_sl_mult | 1.0 | 0.5 - 2.5 |
| atr_tp_mult | 2.0 | 1.0 - 4.0 |

---

#### 10. Bollinger Squeeze (`bollinger_squeeze`)

| Attribute | Value |
|---|---|
| Family | breakout |
| Regimes | ranging, high_vol |
| Pairs | EUR_USD, GBP_USD, USD_JPY |

**Indicators**: Bollinger Bands(20,2), Keltner Channels(20,1.5), RSI, ATR

**Entry Logic**: Volatility squeeze breakout.
- Squeeze detected when Bollinger Bands are inside Keltner Channels
- **BUY**: Squeeze releases with price breaking above upper band, RSI confirms
- **SELL**: Squeeze releases with price breaking below lower band, RSI confirms

**Default Parameters**:

| Parameter | Default | Bounds |
|---|---|---|
| bb_period | 20 | 15 - 30 |
| bb_std | 2.0 | 1.5 - 2.5 |
| kc_period | 20 | 15 - 30 |
| kc_mult | 1.5 | 1.0 - 2.0 |
| atr_sl_mult | 1.5 | 0.8 - 2.5 |
| atr_tp_mult | 2.0 | 1.5 - 4.0 |

---

#### 11. ADX Breakout (`adx_breakout`)

| Attribute | Value |
|---|---|
| Family | breakout |
| Regimes | ranging, high_vol |
| Pairs | EUR_USD, GBP_USD, USD_JPY, USD_CHF |

**Indicators**: ADX(14), +DI/-DI(14), ATR

**Entry Logic**: ADX-filtered directional breakout.
- **BUY**: ADX > threshold (25), +DI > -DI, ADX rising
- **SELL**: ADX > threshold, -DI > +DI, ADX rising

**Default Parameters**:

| Parameter | Default | Bounds |
|---|---|---|
| adx_period | 14 | 10 - 21 |
| adx_threshold | 25 | 20 - 35 |
| di_period | 14 | 10 - 21 |
| atr_sl_mult | 1.5 | 0.8 - 2.5 |
| atr_tp_mult | 2.5 | 1.5 - 4.0 |

---

#### 12. Keltner Breakout (`keltner_breakout`)

| Attribute | Value |
|---|---|
| Family | breakout |
| Regimes | ranging, high_vol |
| Pairs | EUR_USD, GBP_USD, USD_JPY |

**Indicators**: Keltner Channels(20,2.0), EMA(20), RSI, ATR

**Entry Logic**: Keltner Channel breakout.
- **BUY**: Price closes above upper Keltner Channel, RSI confirms
- **SELL**: Price closes below lower Keltner Channel, RSI confirms

**Default Parameters**:

| Parameter | Default | Bounds |
|---|---|---|
| kc_period | 20 | 10 - 30 |
| kc_mult | 2.0 | 1.0 - 3.0 |
| ema_period | 20 | 10 - 30 |
| atr_sl_mult | 1.5 | 0.8 - 2.5 |
| atr_tp_mult | 2.5 | 1.5 - 4.0 |

---

#### 13. Oil Breakout (`oil_breakout`)

| Attribute | Value |
|---|---|
| Family | breakout |
| Regimes | ranging, high_vol |
| Pairs | BCO_USD, WTICO_USD |

**Indicators**: Bollinger Bands(20,2), RSI, ATR

**Entry Logic**: Oil-specific breakout using Bollinger Band expansion.
- **BUY**: Price breaks above upper BB, RSI confirms
- **SELL**: Price breaks below lower BB, RSI confirms

**Default Parameters**:

| Parameter | Default | Bounds |
|---|---|---|
| bb_period | 20 | 15 - 30 |
| bb_std | 2.0 | 1.5 - 2.5 |
| atr_sl_mult | 1.5 | 1.0 - 2.5 |
| atr_tp_mult | 2.5 | 1.5 - 4.0 |

---

### Mean Reversion (4 strategies)

#### 14. Mean Reversion (`mean_reversion`)

| Attribute | Value |
|---|---|
| Family | mean_reversion |
| Regimes | ranging |
| Pairs | EUR_USD, GBP_USD, USD_JPY, USD_CHF, AUD_USD, USD_CAD, NZD_USD |
| Sessions | London + New York (07-21) |

**Indicators**: RSI(14), Bollinger Bands(20,2), ATR

**Entry Logic**: Z-score mean reversion.
- **BUY**: RSI < oversold (30), price at or below lower BB
- **SELL**: RSI > overbought (70), price at or above upper BB

**Default Parameters**:

| Parameter | Default | Bounds |
|---|---|---|
| rsi_period | 14 | 7 - 21 |
| rsi_oversold | 30 | 20 - 40 |
| rsi_overbought | 70 | 60 - 80 |
| bb_period | 20 | 14 - 30 |
| bb_std | 2.0 | 1.5 - 3.0 |
| atr_sl_mult | 1.0 | 0.5 - 2.5 |
| atr_tp_mult | 2.0 | 1.0 - 4.0 |

---

#### 15. RSI Divergence (`rsi_divergence`)

| Attribute | Value |
|---|---|
| Family | mean_reversion |
| Regimes | ranging |
| Pairs | EUR_USD, GBP_USD, EUR_GBP |

**Indicators**: RSI(14), EMA(50), ATR

**Entry Logic**: RSI divergence detection.
- Scan last 20 bars for divergence between price and RSI
- **BUY**: Bullish divergence (price lower low, RSI higher low) at support, confirmed by EMA direction
- **SELL**: Bearish divergence (price higher high, RSI lower high) at resistance

**Default Parameters**:

| Parameter | Default | Bounds |
|---|---|---|
| rsi_period | 14 | 10 - 21 |
| lookback | 20 | 15 - 30 |
| ema_period | 50 | 30 - 80 |
| atr_sl_mult | 1.5 | 0.8 - 2.5 |
| atr_tp_mult | 2.5 | 1.5 - 4.0 |

---

#### 16. Stochastic Cross (`stochastic_cross`)

| Attribute | Value |
|---|---|
| Family | mean_reversion |
| Regimes | ranging |
| Pairs | EUR_USD, GBP_USD, USD_JPY |

**Indicators**: Stochastic(%K, %D), ATR

**Entry Logic**: Stochastic oscillator crossover at extremes.
- **BUY**: %K crosses above %D in oversold zone (< 20)
- **SELL**: %K crosses below %D in overbought zone (> 80)

**Default Parameters**:

| Parameter | Default | Bounds |
|---|---|---|
| stoch_k | 14 | 5 - 21 |
| stoch_d | 3 | 2 - 5 |
| stoch_smooth | 3 | 2 - 5 |
| overbought | 80 | 70 - 90 |
| oversold | 20 | 10 - 30 |
| atr_sl_mult | 1.5 | 0.8 - 2.5 |
| atr_tp_mult | 2.0 | 1.5 - 4.0 |

---

#### 17. Williams %R (`williams_r`)

| Attribute | Value |
|---|---|
| Family | mean_reversion |
| Regimes | ranging |
| Pairs | EUR_USD, GBP_USD, EUR_GBP |

**Indicators**: Williams %R(14), Bollinger Bands(20,2), ATR

**Entry Logic**: Williams %R reversal at extremes.
- **BUY**: Williams %R < -80 (oversold), at or below lower Bollinger Band
- **SELL**: Williams %R > -20 (overbought), at or above upper Bollinger Band

**Default Parameters**:

| Parameter | Default | Bounds |
|---|---|---|
| williams_period | 14 | 7 - 21 |
| bb_period | 20 | 15 - 30 |
| upper | -20 | -30 - -10 |
| lower | -80 | -90 - -70 |
| atr_sl_mult | 1.0 | 0.5 - 2.0 |
| atr_tp_mult | 2.0 | 1.5 - 4.0 |

---

### Meta-Strategies (2)

#### 18. Voting Ensemble (`voting_ensemble`)

| Attribute | Value |
|---|---|
| Family | ensemble |
| Regimes | all |
| Pairs | EUR_USD, GBP_USD, USD_JPY, USD_CHF, AUD_USD, USD_CAD, NZD_USD |

**Description**: Aggregates signals from multiple sub-strategies and trades when a minimum number agree on direction. The research engine explores combinations of 3-5 sub-strategies with different `min_agreement` thresholds.

**Default Parameters**:

| Parameter | Default | Bounds |
|---|---|---|
| min_agreement | 3 | 2 - 5 |
| sub_strategy_names | [] | (configured per instance) |
| atr_sl_mult | 1.5 | 0.5 - 3.0 |
| atr_tp_mult | 2.5 | 1.0 - 5.0 |

---

#### 19. ML Ensemble (`ml_ensemble`)

| Attribute | Value |
|---|---|
| Family | ml |
| Regimes | all |
| Pairs | EUR_USD, GBP_USD, USD_JPY, AUD_USD |

**Description**: Uses a trained LightGBM/XGBoost model (30+ features from `FeatureEngine`) to predict trade direction. Operates as a meta-labeling layer: the ML model predicts the probability of a profitable trade, and only signals above `min_confidence` are acted upon.

**Default Parameters**:

| Parameter | Default | Bounds |
|---|---|---|
| min_confidence | 0.55 | 0.5 - 0.75 |
| model_name | ml_ensemble | - |
| atr_sl_mult | 1.5 | 1.0 - 3.0 |
| atr_tp_mult | 2.5 | 1.5 - 4.0 |

---

## Strategy Lifecycle

```
  RESEARCH ──> BUILD ──> BACKTEST ──> OPTIMISE ──> DEMO TESTING ──> LIVE READY
      │           │          │           │              │               │
      │           │          │           │              │               │
  (auto)      (auto)     (auto)      (human         (human          (human
                                    approval)      approval)       approval)
                                       ▼              ▼
                                    RETIRED ◄─────────┘
```

### Stage Descriptions

| Stage | Description | Entry Gate |
|---|---|---|
| **research** | Idea in the research queue | None |
| **build** | Strategy code written, not yet tested | Auto-promoted from research |
| **backtest** | Historical backtest run | Auto-promoted from build |
| **optimise** | Walk-forward optimisation + CPCV + Monte Carlo | PF > 1.0, 30+ trades, Sharpe > 0 |
| **demo_testing** | Trading on demo account with real market data | WFE > 0.5, sensitivity passes, Sharpe > 0.5 (human approval) |
| **live_ready** | Validated on demo, ready for live deployment | 2+ weeks demo, Sharpe within 30% of backtest, PF > 1.3 (human approval) |
| **retired** | Removed from active trading | WFE < 0.3, or 3 consecutive losing weeks, or manual |

### Promotion Gates

From `config/thresholds.yaml`:

| Transition | Requirements |
|---|---|
| backtest -> optimise | Profit factor >= 1.0, 30+ trades, Sharpe >= 0.0 |
| optimise -> demo_testing | WFE >= 0.5, parameter sensitivity within 20%, Sharpe >= 0.5, **human approval** |
| demo_testing -> live_ready | 2+ weeks in demo, live Sharpe within 30% of backtest, max drawdown < 2x backtest, PF >= 1.3, **human approval** |

### Retirement Criteria

| Criterion | Threshold |
|---|---|
| Low WFE | WFE < 0.3 (auto-retire from backtest/optimise stages) |
| Consecutive losses | 3 consecutive losing weeks |
| Live-backtest divergence | > 30% divergence between live and backtest performance |
| Manual | Via Telegram `/retire` command |

### Auto-Approve vs Human Approval

**Auto-approved** (no human review needed):
- Parameter tweaks within bounds (EMA +/-5, ATR +/-0.3)
- Instrument scoring within universe
- Regime posture shifts
- Early lifecycle promotions (research -> build -> backtest -> optimise)
- Early lifecycle retirements (research, build, backtest stages)

**Human approval required**:
- Promotion to demo_testing
- Promotion to live_ready
- Demo/live strategy logic changes
- Risk parameter modifications
- Demo/live retirements
- Resume after auto-pause

## Per-Pair Parameter Optimisation

Strategies can have different optimised parameters for each instrument pair. This is stored in the `pair_parameters` JSON column in the database.

When evaluating a signal for a specific pair:
1. `apply_pair_params(pair)` merges pair-specific overrides onto global defaults
2. `calculate_indicators(df)` uses the merged parameters
3. `generate_signal(df, pair, regime)` produces a signal with pair-tuned parameters
4. `reset_params()` restores global defaults after evaluation

This allows, for example, a wider ATR multiplier for volatile pairs like GBP_JPY while keeping tighter stops for EUR_USD.
