# Technical Architecture

## Five-Layer Pipeline

The system is organised as a five-layer pipeline, with each layer feeding into the next:

```
+===========================================================================+
|  Layer 1: DATA                                                            |
|  OandaDataCollector -> fetch M15 candles -> store in SQLite               |
|  10yr backfill (8.9M candles), live polling every 15 min                  |
+===================================+=======================================+
                                    |
+===================================v=======================================+
|  Layer 2: SIGNALS                                                         |
|  SignalGenerator -> evaluate all active strategies against candle data     |
|  RegimeDetector (HMM + GARCH + Wasserstein) -> filter by regime           |
|  Session filters -> only trade during active hours                        |
+===================================+=======================================+
                                    |
+===================================v=======================================+
|  Layer 3: RISK                                                            |
|  RiskChecker -> per-trade risk (2%), portfolio risk (6%), drawdown (15%)  |
|  Position sizing -> pip value conversion to GBP account currency          |
|  Correlation groups -> prevent overexposure to correlated pairs           |
+===================================+=======================================+
                                    |
+===================================v=======================================+
|  Layer 4: EXECUTION                                                       |
|  PortfolioExecutor -> duplicate prevention, strategy-level tracking       |
|  OrderManager -> OANDA market orders with SL/TP, retries                  |
|  Trade logging -> record to SQLite with strategy attribution              |
+===================================+=======================================+
                                    |
+===================================v=======================================+
|  Layer 5: IMPROVEMENT                                                     |
|  Research Engine -> explore new strategies continuously                   |
|  Parameter Explorer -> broad exploration across sessions, pairs, params   |
|  Walk-Forward Optimiser -> Optuna TPE with rolling IS/OOS windows         |
|  CPCV + Monte Carlo -> statistical validation before promotion            |
|  Daily Cycle -> promotions, retirements, performance analysis             |
+===========================================================================+
```

## Process Architecture

The system runs as four independent processes managed by systemd:

```
+---------------------+    +----------------------+    +------------------+
| trading-bot.service |    | strategy-research    |    | telegram-bot     |
| (Type=notify)       |    | .service (Type=notify)|    | .service         |
|                     |    |                      |    |                  |
| engine/bot.py       |    | supervisor.py        |    | telegram_bot/    |
| Always-on           |    | --mode research      |    | bot.py           |
| Polls every 15 min  |    | Always-on            |    | Always-on        |
| WatchdogSec=300     |    | WatchdogSec=600      |    | Polling updates  |
| MemoryMax=1G        |    | MemoryMax=2G         |    |                  |
+---------------------+    +----------------------+    +------------------+

+-------------------------+  +-------------------------+  +-------------------------+
| trading-health.timer    |  | trading-risk-check.timer|  | trading-supervisor.timer|
| Every 5 minutes         |  | Every 1 hour            |  | Daily at 22:00 UTC      |
|                         |  |                         |  |                         |
| supervisor.py           |  | supervisor.py           |  | supervisor.py           |
| --mode health           |  | --mode risk             |  | --mode daily            |
+-------------------------+  +-------------------------+  +-------------------------+
```

## Data Flow

### Trading Cycle (every 15 minutes)

```
1. _main_loop() waits for next M15 bar boundary
2. _load_active_strategies() queries DB for demo_testing/live_ready strategies
3. OandaDataCollector.fetch_candles() for each pair in strategy.pairs + universe
4. Store latest 10 candles to SQLite (deduplication via unique index)
5. SignalGenerator.evaluate_all_strategies(candle_data, strategies):
   a. For each strategy:
      - apply_pair_params(pair) to use per-pair optimised parameters
      - calculate_indicators(df) adds technical indicator columns
      - generate_signal(df, pair, regime) returns Signal(BUY/SELL/HOLD)
   b. Filter: only actionable signals, regime-compatible, session-active
   c. Return list of AnnotatedSignal(signal, pair, strategy_name)
6. PortfolioExecutor.execute_signals():
   a. Check duplicate prevention: skip if (strategy, pair) already has open trade
   b. RiskChecker.check_trade(): drawdown, SL, per-trade risk, portfolio risk, pair exposure
   c. RiskChecker.calculate_position_size(): units based on SL distance and GBP pip value
   d. OrderManager.place_market_order(): OANDA API with SL/TP attached
   e. Log Trade to SQLite with strategy_id attribution
7. Sync closed trades: compare OANDA open trade IDs with DB open trades
```

### Research Cycle (continuous)

```
1. Check ResearchQueue for highest-priority pending item
2. Pick direction (or explore autonomously if queue is empty)
3. ParameterExplorer.broad_exploration():
   - Generate parameter variations (random, Latin hypercube, perturbation)
   - Test across session windows, pair groups, indicator overlays
   - Parallel backtesting with ProcessPoolExecutor (MAX_WORKERS=6)
4. Walk-forward optimisation via Optuna TPE (200 trials per window)
5. CombinatorialPurgedCV: validate with 6-split, 2-test-group CPCV
6. MonteCarloSimulator: trade resampling, bootstrap, parameter perturbation
7. If passes gates: promote strategy to next lifecycle stage
8. Log results to ResearchQueue.result_notes
9. Repeat
```

## Database Schema

### Entity Relationship Diagram

```
+------------------+       +------------------+
|   strategies     |       |   research_queue |
+------------------+       +------------------+
| id (PK)          |       | id (PK)          |
| name (UNIQUE)    |       | direction        |
| family           |       | priority (1-10)  |
| lifecycle_stage  |       | status           |
| promoted_at      |       | strategy_family  |
| retired_at       |       | created_at       |
| retired_reason   |       | completed_at     |
| backtest_sharpe  |       | result_notes     |
| backtest_pf      |       +------------------+
| backtest_wfe     |
| backtest_sortino |
| live_sharpe      |       +------------------+
| live_pf          |       |   candles        |
| live_sortino     |       +------------------+
| mc_prob_profit   |       | id (PK)          |
| mc_risk_of_ruin  |       | pair             |
| mc_mean_sharpe   |       | granularity      |
| pairs (JSON)     |       | timestamp        |
| parameters (JSON)|       | bid_open/h/l/c   |
| pair_parameters  |       | ask_open/h/l/c   |
|   (JSON)         |       | volume           |
| created_at       |       | complete         |
| updated_at       |       +------------------+
+--------+---------+       IDX: (pair, granularity, timestamp) UNIQUE
         |
         | 1:N
         |
+--------v---------+       +------------------+
|     trades       |       |   performance    |
+------------------+       +------------------+
| id (PK)          |       | id (PK)          |
| timestamp        |       | date             |
| pair             |       | strategy_id (FK) |
| direction        |       | pair             |
| entry_price      |       | trades_count     |
| exit_price       |       | wins / losses    |
| stop_loss        |       | gross_pnl        |
| take_profit      |       | net_pnl          |
| units            |       | sharpe_ratio     |
| pnl              |       | profit_factor    |
| spread_at_entry  |       | max_drawdown     |
| strategy_id (FK) |       | win_rate         |
| regime           |       | avg_win/avg_loss |
| mfe / mae        |       | expectancy       |
| status           |       +------------------+
| oanda_trade_id   |       IDX: (date, strategy_id)
| closed_at        |
+------------------+
IDX: (pair, timestamp)
IDX: (strategy_id)
IDX: (status)
```

### Key Design Decisions

- **JSON columns** for `parameters`, `pairs`, and `pair_parameters` allow flexible schema evolution without migrations
- **Bid/Ask candles** stored separately to compute spread at any point in history
- **MFE/MAE** on trades enables analysis of optimal exit timing
- **Regime tagging** on trades allows post-hoc filtering by market condition

## Directory Structure

```
oanda_self_improvement/
+-- CLAUDE.md                    # Agent rules and safety restrictions
+-- pyproject.toml               # Project metadata and dependencies
+-- supervisor.py                # Entry point for supervisor modes (daily/research/health/risk)
+-- log_setup.py                 # structlog configuration (JSON format)
+-- trading.db                   # SQLite database
|
+-- config/
|   +-- settings.yaml            # Main configuration (pairs, risk, sessions, backtesting)
|   +-- thresholds.yaml          # Promotion gates and retirement criteria
|
+-- db/
|   +-- models.py                # SQLAlchemy models (Strategy, Trade, Candle, Performance, ResearchQueue)
|   +-- __init__.py              # init_db(), get_session() helpers
|
+-- engine/
|   +-- bot.py                   # Main trading loop (asyncio, 15-min polling)
|   +-- data_collector.py        # OANDA candle fetching and storage
|   +-- signal_generator.py      # Multi-strategy signal evaluation
|   +-- risk_checker.py          # Pre-trade risk validation and position sizing
|   +-- order_manager.py         # OANDA order placement with retries
|   +-- portfolio_executor.py    # Multi-strategy execution with duplicate prevention
|
+-- strategies/
|   +-- base.py                  # BaseStrategy ABC, Signal dataclass, Direction enum
|   +-- registry.py              # @register decorator, auto-discovery, DB loading
|   +-- ema_crossover.py         # Triple EMA crossover (trend_following)
|   +-- rsi_divergence.py        # RSI divergence detection (mean_reversion)
|   +-- london_breakout.py       # London session range breakout (breakout)
|   +-- bollinger_squeeze.py     # BB/KC squeeze breakout (breakout)
|   +-- session_momentum.py      # Session open momentum (trend_following)
|   +-- adx_breakout.py          # ADX-filtered breakout (breakout)
|   +-- stochastic_cross.py      # Stochastic oscillator cross (mean_reversion)
|   +-- mean_reversion.py        # Z-score mean reversion (mean_reversion)
|   +-- ema_macd_composite.py    # EMA + MACD + RSI composite (trend_following)
|   +-- cci_trend.py             # CCI zero-line momentum (trend_following)
|   +-- multi_tf_pullback.py     # Multi-timeframe pullback (trend_following)
|   +-- gold_momentum.py         # Gold-specific momentum (trend_following)
|   +-- keltner_breakout.py      # Keltner Channel breakout (breakout)
|   +-- index_trend.py           # Index-specific trend following (trend_following)
|   +-- oil_breakout.py          # Oil-specific breakout (breakout)
|   +-- williams_r.py            # Williams %R reversal (mean_reversion)
|   +-- dual_ema_sar.py          # Dual EMA + SAR confirmation (trend_following)
|   +-- ensemble.py              # VotingEnsemble meta-strategy
|   +-- ml_strategy.py           # ML-based meta-labeling strategy
|
+-- analysis/
|   +-- backtester.py            # Historical backtesting engine with spread accounting
|   +-- walk_forward.py          # Rolling WFO with Optuna TPE
|   +-- purged_cv.py             # Combinatorial Purged Cross-Validation + Deflated Sharpe
|   +-- monte_carlo.py           # Trade resampling, bootstrap, parameter perturbation
|   +-- parameter_explorer.py    # Broad parameter exploration across dimensions
|   +-- regime_detector.py       # Ensemble regime classifier (HMM + GARCH + Wasserstein)
|   +-- performance.py           # Performance calculation and reporting
|   +-- instrument_scorer.py     # Instrument quality scoring (spread, ADX, Hurst, vol)
|   +-- triple_barrier.py        # Triple-barrier labeling for ML
|   +-- feature_builder.py       # Feature construction for analysis
|   +-- cross_asset.py           # Cross-asset correlation analysis
|   +-- meta_labeler.py          # Meta-labeling model wrapper
|
+-- ml/
|   +-- feature_engine.py        # 30+ feature computation from OHLCV
|   +-- feature_importance.py    # MDI, MDA, SFI analysis
|   +-- label_generator.py       # Triple-barrier label generation
|   +-- trainer.py               # LightGBM/XGBoost training pipeline
|
+-- agents/
|   +-- supervisor.py            # System prompts for all supervisor modes
|   +-- research_agent.py        # Strategy code generation agent
|   +-- internet_researcher.py   # 35+ strategy ideas from trading literature
|   +-- backtester.py            # Agent prompt for backtesting
|   +-- risk_manager.py          # Agent prompt for risk management
|   +-- strategy_developer.py    # Agent prompt for strategy development
|   +-- performance_analyst.py   # Agent prompt for performance analysis
|   +-- trade_executor.py        # Agent prompt for trade execution
|   +-- improver.py              # Agent prompt for daily improvement
|
+-- mcp_servers/
|   +-- oanda_server.py          # OANDA API tools (account, candles, orders)
|   +-- backtest_server.py       # Backtesting and validation tools
|   +-- database_server.py       # Database query and mutation tools
|   +-- portfolio_server.py      # Portfolio management tools
|   +-- telegram_server.py       # Telegram notification tools
|
+-- telegram_bot/
|   +-- bot.py                   # Two-way Telegram bot (14 commands)
|
+-- scripts/
|   +-- backfill_10yr.py         # Backfill 10 years of M15 candles
|   +-- fetch_cross_pairs.py     # Fetch cross-pair data
|   +-- run_cpcv_all.py          # Run CPCV on all strategies
|   +-- update_strategy_pairs.py # Update strategy pair assignments
|
+-- systemd/
|   +-- trading-bot.service      # Trading engine service
|   +-- strategy-research.service# Research engine service
|   +-- telegram-bot.service     # Telegram bot service
|   +-- trading-health.service   # Health check oneshot
|   +-- trading-health.timer     # Every 5 minutes
|   +-- trading-risk-check.service # Risk check oneshot
|   +-- trading-risk-check.timer # Every 1 hour
|   +-- trading-supervisor.service # Daily cycle oneshot
|   +-- trading-supervisor.timer # Daily at 22:00 UTC
|
+-- tests/
|   +-- test_core.py             # Core unit tests
|
+-- logs/                        # Rotating log files (trades, errors, performance, system)
+-- models/                      # Saved ML model files
+-- reports/                     # Generated performance reports
```
