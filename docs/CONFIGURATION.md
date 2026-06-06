# Configuration Reference

All configuration lives in `config/` as YAML files. Credentials are in `.env` (never committed to git).

## Files

| File | Purpose |
|---|---|
| `config/settings.yaml` | Main system configuration |
| `config/thresholds.yaml` | Promotion gates, retirement criteria, auto-approve bounds |
| `.env` | API keys, tokens, account IDs (gitignored) |

## settings.yaml

### OANDA Connection

```yaml
oanda:
  environment: demo              # "demo" or "live" (MUST be demo for trading)
  granularity: M15               # Candle timeframe (15-minute bars)
  poll_interval_seconds: 900     # Trading cycle interval (15 minutes)
```

The `environment` setting controls which OANDA server is used:
- `demo` → `practice` API endpoint (paper trading)
- `live` → `live` API endpoint (real money) -- restricted by safety rules

### Instrument Universe

```yaml
pairs:
  majors:
    - EUR_USD
    - GBP_USD
    - USD_JPY
    - USD_CHF
    - AUD_USD
    - USD_CAD
    - NZD_USD
  crosses:
    - EUR_GBP
    - EUR_JPY
    - GBP_JPY
    - EUR_AUD
    - GBP_AUD
    - AUD_JPY
    - NZD_JPY
    - EUR_CAD
  metals:
    - XAU_USD
    - XAG_USD
  indices:
    - UK100_GBP
    - US30_USD
    - SPX500_USD
    - NAS100_USD
    - DE30_EUR
    - JP225_USD
  commodities:
    - BCO_USD
    - WTICO_USD
    - NATGAS_USD
  bonds:
    - USB10Y_USD
    - UK10YB_GBP
  universe: [all 35 combined]    # Auto-generated from above groups
  max_active: 15                 # Max instruments traded simultaneously
```

### Trading Sessions

```yaml
sessions:
  london:   "07:00-16:00"       # UTC
  new_york: "12:00-21:00"       # UTC
  overlap:  "12:00-16:00"       # UTC (London + NY)
  asian:    "00:00-09:00"       # UTC
```

Strategies define which sessions they trade in. The engine skips signal generation outside a strategy's active session.

### Risk Parameters

```yaml
risk:
  max_risk_per_trade_pct: 2.0         # Max 2% of account per trade
  max_total_risk_pct: 6.0             # Max 6% total portfolio risk
  max_drawdown_pct: 15.0              # Auto-pause at 15% drawdown
  max_single_pair_exposure_pct: 50.0  # Max 50% on any one pair
  default_atr_sl_multiplier: 1.0      # Default SL = 1.0 * ATR(14)
  default_atr_tp_multiplier: 2.0      # Default TP = 2.0 * ATR(14)
  account_currency: GBP               # Account denomination
```

**These values are safety-critical.** Changing them requires human approval per CLAUDE.md rules.

### Portfolio Rules

```yaml
portfolio:
  min_strategies_active: 3               # Minimum strategies in demo/live
  min_strategy_families: 2               # Minimum different families
  strategy_families:
    - trend_following
    - mean_reversion
    - breakout
```

### Backtesting Configuration

```yaml
backtesting:
  min_history_months: 6                  # Minimum data for backtest
  walk_forward:
    in_sample_weeks: 5                   # WFO in-sample window
    out_of_sample_weeks: 1               # WFO out-of-sample window
    min_wfe: 0.5                         # Minimum Walk-Forward Efficiency
    optuna_trials: 200                   # Hyperparameter search budget
  min_trades_for_significance: 30        # Minimum trades for valid backtest
```

### Instrument Scoring

```yaml
instrument_scoring:
  weights:
    spread_to_atr: 0.3                  # Lower spread relative to ATR is better
    adx_strength: 0.3                   # Higher ADX (stronger trends) is better
    hurst_exponent: 0.2                 # Regime-dependent (trending vs mean-reverting)
    volatility_consistency: 0.2          # Consistent volatility is preferred
```

### Scheduling

```yaml
improvement:
  daily_cycle_utc: "22:00"              # Daily supervisor run
  health_check_interval_sec: 300         # Health check every 5 minutes
  risk_check_interval_sec: 3600          # Risk check every hour
```

### Logging

```yaml
logging:
  level: INFO
  log_dir: logs/
  max_file_size_mb: 10
  backup_count: 5
  files:
    engine: engine.log
    supervisor: supervisor.log
    telegram: telegram.log
```

## thresholds.yaml

### Promotion Gates

```yaml
promotion_gates:
  backtest_to_optimise:
    min_profit_factor: 1.0
    min_trades: 30
    min_sharpe: 0.0
    # AUTO-APPROVE: early lifecycle promotion

  optimise_to_demo:
    min_wfe: 0.5
    sensitivity_tolerance_pct: 20
    min_sharpe: 0.5
    # HUMAN APPROVAL REQUIRED

  demo_to_live:
    min_weeks: 2
    max_sharpe_divergence_pct: 30
    max_drawdown_multiplier: 2.0
    min_profit_factor: 1.3
    # HUMAN APPROVAL REQUIRED
```

### Retirement Criteria

```yaml
retirement:
  max_consecutive_losing_weeks: 3        # Retire after 3 losing weeks
  min_wfe_threshold: 0.3                 # Retire if WFE drops below 0.3
  max_live_backtest_divergence_pct: 30   # Retire if live diverges > 30% from backtest
```

### Auto-Approve Bounds

```yaml
auto_approve:
  ema_period_delta: 5                    # +-5 on EMA periods auto-approved
  atr_multiplier_delta: 0.3             # +-0.3 on ATR multipliers auto-approved
  instrument_scoring_within_universe: true
  regime_posture_shifts: true
  early_lifecycle_promotions: true       # Research -> Build -> Backtest -> Optimise
```

### Human Review Required

```yaml
human_review:
  parameter_changes_exceeding_bounds: true
  new_instruments: true
  optimise_stage_retirements: true

human_approval_required:
  promotion_to_demo_testing: true
  promotion_to_live_ready: true
  demo_live_strategy_logic_changes: true
  risk_parameter_modifications: true
  demo_live_retirements: true
  resume_after_auto_pause: true
```

## Environment Variables (.env)

| Variable | Description |
|---|---|
| `OANDA_ACCESS_TOKEN` | OANDA API bearer token |
| `OANDA_ACCOUNT_ID` | OANDA account identifier |
| `OANDA_ENVIRONMENT` | `demo` or `live` (should match settings.yaml) |
| `BOT_API` | Telegram bot API token |
| `TELEGRAM_CHAT_ID` | Authorised Telegram chat ID |
| `BOT` | Telegram bot URL (informational) |
| `BOTNAME` | Telegram bot username (informational) |

**Security:** The `.env` file is gitignored and should never be committed. It contains live API credentials.

## Adding New Configuration

1. Add the new key to the appropriate YAML file
2. Load it in the relevant module (all config is loaded via `yaml.safe_load()`)
3. Reference the config path in this document
4. If it's a risk parameter, document the human-approval requirement
