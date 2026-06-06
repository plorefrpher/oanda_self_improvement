# Database Schema

The system uses SQLite (`trading.db` in the project root) with SQLAlchemy ORM models defined in `db/models.py`. Session management and initialisation are in `db/__init__.py`.

## Overview

| Table | Purpose | Typical size |
|---|---|---|
| `strategies` | Strategy metadata, lifecycle stage, performance metrics | ~20 rows |
| `trades` | Trade journal (every order placed and closed) | Grows with trading |
| `candles` | Historical M15 OHLCV data (bid/ask) | ~8.9M rows (10 years) |
| `performance` | Daily aggregated performance metrics per strategy | Grows daily |
| `research_queue` | Research directions and their outcomes | ~50-100 rows |

## Entity Relationship

```
strategies 1──* trades
strategies 1──* performance
```

- Each trade belongs to exactly one strategy (via `strategy_id` foreign key)
- Each performance record belongs to exactly one strategy (via `strategy_id` foreign key)
- Candles and research_queue are independent tables

## Table Definitions

### strategies

Stores every strategy in the system, regardless of lifecycle stage, along with its current parameters and performance metrics.

| Column | Type | Description |
|---|---|---|
| `id` | INTEGER PK | Auto-increment primary key |
| `name` | TEXT UNIQUE | Strategy identifier (e.g., `ema_crossover`) |
| `family` | TEXT | Strategy family (`trend_following`, `mean_reversion`, `breakout`) |
| `lifecycle_stage` | TEXT | Current stage: `research`, `build`, `backtest`, `optimise`, `demo_testing`, `live_ready`, `retired` |
| `promoted_at` | DATETIME | Timestamp of last promotion |
| `retired_at` | DATETIME | Timestamp of retirement (NULL if active) |
| `retired_reason` | TEXT | Why the strategy was retired |
| `backtest_sharpe` | REAL | Sharpe ratio from most recent backtest |
| `backtest_pf` | REAL | Profit factor from most recent backtest |
| `backtest_wfe` | REAL | Walk-Forward Efficiency (OOS Sharpe / IS Sharpe) |
| `backtest_sortino` | REAL | Sortino ratio from most recent backtest |
| `live_sharpe` | REAL | Sharpe ratio from live demo trading |
| `live_pf` | REAL | Profit factor from live demo trading |
| `live_sortino` | REAL | Sortino ratio from live demo trading |
| `mc_prob_profit` | REAL | Monte Carlo probability of profit |
| `mc_risk_of_ruin` | REAL | Monte Carlo risk of ruin |
| `mc_mean_sharpe` | REAL | Monte Carlo mean Sharpe across simulations |
| `pairs` | TEXT (JSON) | JSON array of instrument names this strategy trades |
| `parameters` | TEXT (JSON) | JSON dict of current global parameter values |
| `pair_parameters` | TEXT (JSON) | JSON dict of `{pair: {param: value}}` for per-pair optimisation |
| `created_at` | DATETIME | Row creation timestamp |
| `updated_at` | DATETIME | Last modification timestamp |

**Helper methods on the ORM model:**
- `get_pairs()` / `set_pairs(list)` -- JSON serialisation for the pairs column
- `get_parameters()` / `set_parameters(dict)` -- JSON serialisation for parameters
- `get_pair_parameters(pair)` -- returns pair-specific params or empty dict
- `get_all_pair_parameters()` -- returns full pair_parameters dict

### trades

Records every trade placed by the system, including entry/exit details, P&L, and trade quality metrics.

| Column | Type | Description |
|---|---|---|
| `id` | INTEGER PK | Auto-increment primary key |
| `timestamp` | DATETIME | Trade open time |
| `pair` | TEXT | Instrument (e.g., `EUR_USD`) |
| `direction` | TEXT | `long` or `short` |
| `entry_price` | REAL | Fill price at entry |
| `exit_price` | REAL | Fill price at exit (NULL if still open) |
| `stop_loss` | REAL | Stop-loss price |
| `take_profit` | REAL | Take-profit price |
| `units` | REAL | Position size in units |
| `pnl` | REAL | Realised P&L in account currency (NULL if open) |
| `spread_at_entry` | REAL | Bid-ask spread at time of entry |
| `strategy_id` | INTEGER FK | References `strategies.id` |
| `regime` | TEXT | Market regime at entry (`trending_up`, `trending_down`, `ranging`, `high_vol`) |
| `mfe` | REAL | Max Favourable Excursion (best unrealised P&L during trade) |
| `mae` | REAL | Max Adverse Excursion (worst unrealised P&L during trade) |
| `status` | TEXT | `open`, `closed`, or `cancelled` |
| `oanda_trade_id` | TEXT | OANDA's trade identifier for reconciliation |
| `closed_at` | DATETIME | Trade close time (NULL if open) |

**Indexes:**
- `(pair, timestamp)` -- for time-series queries by instrument
- `(strategy_id)` -- for per-strategy trade lookups
- `(status)` -- for filtering open vs closed trades

### candles

Stores historical M15 candlestick data with separate bid and ask prices for realistic spread simulation.

| Column | Type | Description |
|---|---|---|
| `id` | INTEGER PK | Auto-increment primary key |
| `pair` | TEXT | Instrument name |
| `granularity` | TEXT | Always `M15` |
| `timestamp` | DATETIME | Candle open time (UTC) |
| `bid_open` | REAL | Bid open price |
| `bid_high` | REAL | Bid high price |
| `bid_low` | REAL | Bid low price |
| `bid_close` | REAL | Bid close price |
| `ask_open` | REAL | Ask open price |
| `ask_high` | REAL | Ask high price |
| `ask_low` | REAL | Ask low price |
| `ask_close` | REAL | Ask close price |
| `volume` | INTEGER | Tick volume |
| `complete` | BOOLEAN | Whether the candle is fully formed |

**Indexes:**
- `UNIQUE (pair, granularity, timestamp)` -- prevents duplicate candles on upsert

**Scale:** ~8.9 million rows covering 35 instruments x 10 years of M15 data.

### performance

Daily aggregated performance metrics per strategy per pair. Populated by the daily improvement cycle.

| Column | Type | Description |
|---|---|---|
| `id` | INTEGER PK | Auto-increment primary key |
| `date` | DATE | Aggregation date |
| `strategy_id` | INTEGER FK | References `strategies.id` |
| `pair` | TEXT | Instrument (or `ALL` for aggregate) |
| `trades_count` | INTEGER | Number of trades that day |
| `wins` | INTEGER | Number of winning trades |
| `losses` | INTEGER | Number of losing trades |
| `gross_pnl` | REAL | Total P&L before costs |
| `net_pnl` | REAL | Total P&L after spread costs |
| `sharpe_ratio` | REAL | Rolling Sharpe ratio |
| `profit_factor` | REAL | Gross wins / gross losses |
| `max_drawdown` | REAL | Maximum drawdown percentage |
| `win_rate` | REAL | Wins / total trades |
| `avg_win` | REAL | Average winning trade P&L |
| `avg_loss` | REAL | Average losing trade P&L |
| `expectancy` | REAL | Expected P&L per trade |

**Indexes:**
- `(date, strategy_id)` -- for daily lookups and time-series aggregation

### research_queue

Tracks research directions -- ideas the research engine explores to discover new strategy candidates.

| Column | Type | Description |
|---|---|---|
| `id` | INTEGER PK | Auto-increment primary key |
| `direction` | TEXT | Description of the research direction |
| `priority` | INTEGER | Priority 1-10 (higher = more urgent) |
| `status` | TEXT | `pending`, `in_progress`, `completed`, `abandoned` |
| `strategy_family` | TEXT | Target family (`trend_following`, `mean_reversion`, `breakout`) |
| `created_at` | DATETIME | When the direction was queued |
| `completed_at` | DATETIME | When research finished (NULL if pending) |
| `result_notes` | TEXT | Outcome notes (strategy name if successful, failure reason if not) |

## Database Initialisation

```python
from db import init_db, get_session

# Create all tables (idempotent)
init_db()

# Get a session for queries
session = get_session()
strategies = session.query(Strategy).filter_by(lifecycle_stage='demo_testing').all()
session.close()
```

`init_db()` calls `Base.metadata.create_all()` which only creates tables that don't already exist. Safe to call on every startup.

## Common Query Patterns

**Get all active strategies:**
```python
session.query(Strategy).filter(
    Strategy.lifecycle_stage.in_(['demo_testing', 'live_ready'])
).all()
```

**Get open trades for a strategy:**
```python
session.query(Trade).filter_by(
    strategy_id=strategy.id,
    status='open'
).all()
```

**Get daily performance for the last 7 days:**
```python
from datetime import date, timedelta
week_ago = date.today() - timedelta(days=7)
session.query(Performance).filter(
    Performance.date >= week_ago,
    Performance.strategy_id == strategy.id
).order_by(Performance.date).all()
```

**Get candles for backtesting:**
```python
session.query(Candle).filter_by(
    pair='EUR_USD',
    granularity='M15'
).filter(
    Candle.timestamp.between(start_date, end_date)
).order_by(Candle.timestamp).all()
```

## Data Volumes

| Table | Current rows | Growth rate |
|---|---|---|
| candles | ~8.9M | ~2,400/day (35 pairs x 96 bars/day, minus weekends) |
| strategies | ~20 | Slow (new strategies from research) |
| trades | 0 (pre-demo) | ~5-20/day once demo trading starts |
| performance | 0 (pre-demo) | 1 row/strategy/day once trading starts |
| research_queue | ~15 | ~1-3/day from research engine |

## Backup

The database is a single SQLite file (`trading.db`, currently ~1.57 GB, mostly candle data). Back up with:

```bash
sqlite3 trading.db ".backup /path/to/backup/trading_$(date +%Y%m%d).db"
```

Or use the online backup API to avoid locking:

```bash
sqlite3 trading.db "VACUUM INTO '/path/to/backup/trading_$(date +%Y%m%d).db';"
```
