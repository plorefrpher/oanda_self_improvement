# Trading Engine

The trading engine is the always-on core of the system. It runs as an asyncio event loop that polls OANDA every 15 minutes, evaluates all active strategies, validates risk, and executes orders. All engine code lives in `engine/`.

## Components

```
engine/
  bot.py                 # Main loop and orchestration
  data_collector.py      # OANDA API data fetching
  signal_generator.py    # Strategy evaluation
  risk_checker.py        # Pre-trade risk validation
  order_manager.py       # OANDA order placement
  portfolio_executor.py  # Multi-strategy execution coordinator
```

## Execution Cycle

Every 15 minutes, the engine runs a complete trading cycle:

```
1. Load active strategies from DB
   (only demo_testing and live_ready stages)
        |
2. Fetch account state from OANDA
   (balance, NAV, margin, open trades, open positions)
        |
3. Fetch latest 200 M15 candles for all needed pairs
   (store new candles to local database)
        |
4. Evaluate all strategies
   - Filter by session hours (skip outside trading window)
   - Apply pair-specific parameters from DB
   - Calculate indicators (add columns to DataFrame)
   - Generate signals (BUY / SELL / HOLD)
   - Filter by confidence and risk-reward ratio
        |
5. Execute approved signals
   - Check for duplicates (same strategy+pair already open)
   - Run risk checker (drawdown, trade risk, portfolio risk, pair exposure, correlation)
   - Calculate position size from risk percentage
   - Place market order with SL/TP on OANDA
   - Record trade to database
        |
6. Sync closed trades
   (reconcile OANDA state with DB, mark closed trades)
        |
7. Sleep until next 15-min boundary
   (send watchdog heartbeats while waiting)
```

## bot.py -- Main Loop

The entry point for the trading engine. Manages initialisation, the polling loop, and graceful shutdown.

**Key functions:**

| Function | Purpose |
|---|---|
| `main()` | Initialises DB, OANDA client, all engine components, starts loop |
| `_main_loop()` | Aligns to 15-min boundaries, calls `_trading_cycle()`, handles errors |
| `_trading_cycle()` | Single iteration: fetch data, evaluate strategies, execute signals |
| `_load_active_strategies()` | Queries DB for strategies in `demo_testing` or `live_ready` |
| `_instantiate_strategy(row)` | Dynamically imports and creates strategy class from DB record |

**Timing:** The loop sleeps until the next 15-minute boundary plus a 5-second buffer (to allow the current candle to close on OANDA's side).

**Error handling:** Exponential backoff on failures (up to 5-minute delay). Catches all exceptions to prevent the loop from crashing.

**Graceful shutdown:** Handles SIGTERM and SIGINT for clean systemd stop/restart.

**Watchdog:** Sends systemd watchdog keepalives between cycles so the service manager knows the process is alive.

## data_collector.py -- OANDA Data

Wraps `oandapyV20` for all OANDA API interactions related to market data and account state.

**Key class:** `OandaDataCollector`

| Method | Purpose |
|---|---|
| `fetch_candles(pair, count)` | Fetch recent candles with bid/ask separation |
| `fetch_latest_candle(pair)` | Single completed candle for signal evaluation |
| `fetch_history(pair, start, end)` | Auto-paginating multi-batch fetch for backfill |
| `store_candles(candles)` | Upsert candles to SQLite (skip duplicates) |
| `bulk_store_candles(candles)` | Bulk INSERT OR IGNORE for backfill speed |
| `get_account_summary()` | Balance, NAV, margin used, unrealised P&L |
| `get_open_trades()` | List of currently open trades |
| `get_open_positions()` | Aggregated positions by instrument |

**Retry logic:** Exponential backoff with max 3 attempts. Client errors (4xx) fail fast; server errors (5xx) and rate limits (429) are retried.

**Data format:** Returns pandas DataFrames with bid/ask columns. Mid-price columns (open, high, low, close) are computed as `(bid + ask) / 2`.

## signal_generator.py -- Strategy Evaluation

Evaluates all loaded strategies against current market data and produces actionable signals.

**Key class:** `SignalGenerator`

| Method | Purpose |
|---|---|
| `evaluate_all_strategies()` | Iterate strategies, filter, generate signals |
| `_evaluate_single(strategy, pair, df)` | Run one strategy through indicators and signal generation |

**Filtering pipeline (applied per signal):**
1. **Session filter** -- skip strategies outside their trading window
2. **Data availability** -- skip pairs with insufficient candle data
3. **Actionability** -- only BUY or SELL signals pass (HOLD is discarded)
4. **Confidence** -- minimum confidence threshold (default 0.0)
5. **Risk-reward** -- minimum 1.0 risk-reward ratio

**Output:** List of `AnnotatedSignal` objects containing the signal plus metadata (strategy name, pair, timestamp).

## risk_checker.py -- Pre-Trade Validation

Validates every signal against portfolio risk constraints before execution.

**Key class:** `RiskChecker`

| Method | Purpose |
|---|---|
| `check_trade(signal)` | Returns `(approved: bool, reason: str)` |
| `calculate_position_size(risk_pct, sl_distance)` | Computes units from risk and stop distance |
| `check_portfolio_exposure(pair)` | Ensures < 50% exposure on any single pair |
| `check_correlation(pair)` | Max 3 positions from same correlation group |

**Pre-trade checks (in order):**
1. Drawdown check -- is current DD below 15%?
2. SL/TP validation -- both must be present
3. Per-trade risk -- does this trade risk <= 2% of account?
4. Portfolio risk -- would total risk exceed 6%?
5. Pair exposure -- would this pair exceed 50% of account?
6. Correlation -- would this exceed 3 trades in the same correlation group?

**Position sizing formula:**
```
risk_amount = account_balance * risk_pct        # e.g., 10000 * 0.02 = 200 GBP
sl_pips = abs(entry - stop_loss) / pip_size     # e.g., (1.1050 - 1.1020) / 0.0001 = 30 pips
pip_value = pip_value_in_account_currency(pair)  # e.g., ~0.77 GBP/pip for EUR_USD
units = risk_amount / (sl_pips * pip_value)      # e.g., 200 / (30 * 0.77) = ~8658 units
```

Position size is clamped to 0-10M units as a safety cap.

**Pip values by instrument type:**
| Type | Pip size | Examples |
|---|---|---|
| JPY pairs | 0.01 | EUR_JPY, GBP_JPY |
| Most forex | 0.0001 | EUR_USD, GBP_USD |
| Gold | 0.01 | XAU_USD |
| Silver | 0.001 | XAG_USD |
| Indices | 1.0 | SPX500_USD, NAS100_USD |
| Oil | 0.01 | BCO_USD, WTICO_USD |
| Nat gas | 0.001 | NATGAS_USD |

**Correlation groups:** USD majors, JPY crosses, EUR crosses, commodity currencies, metals, indices, energy. Max 3 simultaneous trades per group.

## order_manager.py -- Order Placement

Manages the OANDA order lifecycle.

**Key class:** `OrderManager`

| Method | Purpose |
|---|---|
| `place_market_order(pair, units, sl, tp)` | Market order with SL/TP attached |
| `place_limit_order(pair, price, units, sl, tp)` | Limit entry with SL/TP |
| `modify_trade(trade_id, sl, tp)` | Update SL/TP on an open trade |
| `close_trade(trade_id)` | Fully close a trade by OANDA ID |

**Safety features:**
- Price formatting with correct decimal precision per instrument
- All orders require SL and TP (no naked positions allowed)
- Retry logic with exponential backoff on transient failures
- Client errors (4xx) fail fast without retry
- Comprehensive structlog logging of every order event

## portfolio_executor.py -- Multi-Strategy Coordination

Coordinates signal execution across all strategies, preventing duplicates and recording trades.

**Key class:** `PortfolioExecutor`

| Method | Purpose |
|---|---|
| `load_active_trades()` | Populates in-memory map of `(strategy, pair) -> oanda_trade_id` |
| `execute_signals(signals)` | Process all signals through the execution pipeline |
| `sync_closed_trades()` | Reconcile DB with OANDA (mark trades closed) |

**Execution flow per signal:**
1. **Duplicate check** -- if `(strategy, pair)` already has an open trade, skip
2. **Risk check** -- validate against portfolio constraints
3. **Position sizing** -- calculate units from risk percentage
4. **Direction sign** -- apply positive/negative based on BUY/SELL
5. **Order execution** -- place market order with SL/TP via order manager
6. **DB recording** -- insert trade record with OANDA trade ID

**Trade reconciliation:** `sync_closed_trades()` compares the in-memory active trade map against OANDA's current open trades. Any trade in the map but not on OANDA is marked as closed in the database, with exit price and P&L recorded.

## Bid/Ask Handling

The engine uses separate bid and ask prices for realistic execution simulation:

- **Long entry:** filled at ask price (worse for buyer)
- **Long exit:** filled at bid price (worse for seller)
- **Short entry:** filled at bid price (worse for seller)
- **Short exit:** filled at ask price (worse for buyer)

Spread cost is implicitly captured in the entry/exit price differential.

## Error Recovery

| Scenario | Handling |
|---|---|
| OANDA API timeout | Retry with exponential backoff (max 3 attempts) |
| Rate limit (429) | Retry after backoff |
| Client error (4xx) | Fail fast, log error, skip this cycle |
| DB connection error | Retry next cycle |
| Strategy evaluation error | Log error, skip strategy, continue with others |
| Uncaught exception | Log error, backoff (up to 5 min), retry next cycle |
| Process crash | systemd restarts automatically (Restart=always) |

## Configuration

Engine behaviour is controlled by `config/settings.yaml`:

```yaml
oanda:
  environment: demo
  granularity: M15
  poll_interval_seconds: 900    # 15 minutes

risk:
  max_risk_per_trade_pct: 2.0
  max_total_risk_pct: 6.0
  max_drawdown_pct: 15.0
  max_single_pair_exposure_pct: 50.0
  default_atr_sl_multiplier: 1.0
  default_atr_tp_multiplier: 2.0
```
