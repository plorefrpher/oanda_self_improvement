# Self-Improving Forex Trading System

A fully autonomous trading system that discovers, builds, validates, and deploys trading strategies on OANDA's demo account. The system continuously researches new strategies, optimises existing ones, and manages a portfolio through a rigorous promotion lifecycle -- all without manual intervention.

## Key Metrics

| Metric | Value |
|---|---|
| Strategies | 19 (+ 1 ensemble, 1 ML meta-strategy) |
| Instruments | 35 across 6 asset classes |
| Historical data | ~8.9M candles (10 years, M15) |
| Timeframe | M15 (15-minute bars) |
| Account currency | GBP |
| Polling interval | 15 minutes |

## Architecture Overview

```
                           +-------------------+
                           |   Telegram Bot    |
                           | (human interface) |
                           +--------+----------+
                                    |
                 +------------------+------------------+
                 |                                     |
    +------------v-----------+          +--------------v-----------+
    |    Trading Engine      |          |   Supervisor / Research  |
    |    (always-on)         |          |   (always-on + timers)   |
    |                        |          |                          |
    | 1. Fetch candles       |          | - Daily cycle (22:00)    |
    | 2. Evaluate strategies |          | - Health check (5 min)   |
    | 3. Check risk          |          | - Risk check (1 hr)      |
    | 4. Execute orders      |          | - Research engine (cont.) |
    +--------+---+-----------+          +-+----+---+---------------+
             |   |                        |    |   |
    +--------v---v--------+    +----------v----v---v---------+
    |   OANDA REST API    |    |      Analysis Pipeline      |
    | (demo environment)  |    | Backtester, WFO, CPCV, MC   |
    +---------------------+    +----------+------------------+
                                          |
                               +----------v----------+
                               |  SQLite Database    |
                               | strategies, trades, |
                               | candles, perf, queue|
                               +---------------------+
```

## Components

| Component | Path | Description |
|---|---|---|
| Trading Engine | `engine/bot.py` | Always-on asyncio loop; polls OANDA every 15 min, evaluates strategies, places orders |
| Supervisor | `supervisor.py` | Runs daily cycles, health checks, risk checks, and the research engine |
| Telegram Bot | `telegram_bot/bot.py` | Two-way human interface: 14 commands for monitoring and control |
| Strategies | `strategies/` | 19 strategies implementing `BaseStrategy`, plus ensemble and ML wrappers |
| Analysis | `analysis/` | Backtester, walk-forward optimiser, CPCV, Monte Carlo, regime detection |
| ML Pipeline | `ml/` | Feature engine (30+ features), LightGBM/XGBoost trainer, meta-labeling |
| Risk Checker | `engine/risk_checker.py` | Per-trade and portfolio-level risk validation with position sizing |
| Order Manager | `engine/order_manager.py` | OANDA order placement with SL/TP, retries, and safety caps |
| MCP Servers | `mcp_servers/` | Tool servers for OANDA, backtesting, database, portfolio, Telegram |
| Agent Prompts | `agents/` | System prompts for supervisor, research agent, internet researcher |
| Database | `db/models.py` | SQLAlchemy models: Strategy, Trade, Candle, Performance, ResearchQueue |
| Config | `config/` | `settings.yaml` (main config), `thresholds.yaml` (promotion gates) |
| systemd | `systemd/` | Service and timer units for all long-running processes |

## Quick Start

### Prerequisites

- Python 3.11+
- OANDA practice account (API token, account ID)
- Telegram bot token (optional, for monitoring)

### Setup

```bash
# Clone and enter the project
cd /home/david/oanda_self_improvement

# Create virtual environment and install
python -m venv venv
source venv/bin/activate
pip install -e .

# Configure environment
cp .env.example .env
# Edit .env with your OANDA_ACCESS_TOKEN, OANDA_ACCOUNT_ID, etc.

# Initialise database
python -c "from db import init_db; init_db()"

# Backfill historical data (10 years, ~8.9M candles)
python scripts/backfill_10yr.py
```

### Running

```bash
# Start the trading engine
python engine/bot.py

# Start the research engine (in another terminal)
python supervisor.py --mode research

# Start the Telegram bot (in another terminal)
python telegram_bot/bot.py

# Or install systemd services for production
sudo cp systemd/*.service systemd/*.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now trading-bot strategy-research telegram-bot
sudo systemctl enable --now trading-health.timer trading-risk-check.timer trading-supervisor.timer
```

## Documentation Index

### System Design
| Document | Description |
|---|---|
| [Architecture](ARCHITECTURE.md) | Technical architecture, data flow, database schema, directory structure |
| [Trading Engine](TRADING_ENGINE.md) | Engine internals: bot loop, data collector, signal generator, risk checker, order manager |
| [Agents](AGENTS.md) | Agent SDK multi-agent architecture, MCP servers, agent responsibilities, communication flow |
| [Database](DATABASE.md) | SQLite schema, table definitions, query patterns, data volumes, backup |

### Strategies & Analysis
| Document | Description |
|---|---|
| [Strategies](STRATEGIES.md) | All 19 strategies with parameters, entry/exit logic, and lifecycle |
| [Validation](VALIDATION.md) | CPCV, Deflated Sharpe, Monte Carlo, walk-forward optimisation |
| [ML Pipeline](ML_PIPELINE.md) | Feature engine (32 features), triple-barrier labeling, LightGBM/XGBoost, meta-labeling |
| [Risk Management](RISK_MANAGEMENT.md) | Position sizing, risk limits, safety controls |
| [Instruments](INSTRUMENTS.md) | 35 instruments by asset class, pip sizes, precision |
| [Research Engine](RESEARCH_ENGINE.md) | Continuous strategy research and improvement pipeline |

### Operations & Configuration
| Document | Description |
|---|---|
| [Configuration](CONFIGURATION.md) | Complete reference for settings.yaml, thresholds.yaml, and .env |
| [Operations](OPERATIONS.md) | systemd services, monitoring, log management |
| [Telegram](TELEGRAM.md) | Telegram bot setup, 14 commands, notification types, authorisation |
| [Troubleshooting](TROUBLESHOOTING.md) | Common issues and solutions for engine, strategies, agents, database, Telegram |

### Contributing
| Document | Description |
|---|---|
| [Development](DEVELOPMENT.md) | How to add strategies/instruments, testing, code standards |
| [Glossary](GLOSSARY.md) | Key terms, abbreviations, metrics, and definitions |

## Safety Rules

- **Demo only**: The system is restricted to OANDA's practice environment
- **SL/TP mandatory**: Every order has a stop-loss and take-profit attached at creation
- **Human approval**: Required for promotion to demo_testing, live_ready, and all live retirements
- **Auto-pause**: Trading halts automatically if drawdown exceeds 15%
- **Risk caps**: 2% per trade, 6% total portfolio, 50% max pair exposure
