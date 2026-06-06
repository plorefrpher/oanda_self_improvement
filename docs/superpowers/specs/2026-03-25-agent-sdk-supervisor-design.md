# Self-Improving Forex Trading System — Agent SDK Supervisor Design

**Date:** 2026-03-25
**Status:** Approved

## Summary

Replace the Claude Code CLI supervisor (cron-based headless invocations) with a Python application built on `claude-agent-sdk`. The system uses a Smart Supervisor agent that dynamically dispatches 6 specialized worker agents. The system manages a **strategy portfolio** with a full lifecycle pipeline (Research → Build → Backtest → Optimise → Demo Testing → Live Ready → Retired). An **always-on Strategy Research Engine** continuously discovers, builds, and validates new strategy candidates. The Improver runs daily to manage portfolio promotions/retirements. Telegram integration is two-way (commands + notifications). The trading engine executes all Demo Testing and Live Ready strategies simultaneously on the OANDA demo account.

## Architecture Overview

```
┌─────────────────────────────────────────────────────────────┐
│  OANDA v20 API                                               │
│  [Streaming: heartbeat + spreads]  [REST: candles + orders]  │
└────────────────┬────────────────────────┬───────────────────┘
                 ↓                        ↓
┌────────────────────────────────────────────────────────────┐
│  TRADING ENGINE (asyncio, systemd service — always on)      │
│  [Data Collector] → [Signal Generator] → [Risk Checker]     │
│                                            ↓                │
│                                      [Order Manager]        │
│                                            ↓                │
│                                    [Trade Logger (SQLite)]   │
└────────────────┬───────────────────────────────────────────┘
                 ↓
┌────────────────────────────────────────────────────────────┐
│  AGENT SDK SUPERVISOR (Python, systemd timer — scheduled)   │
│                                                              │
│  supervisor.py → query() with AgentDefinitions               │
│    ├── Strategy Developer (opus)  — writes/modifies code     │
│    ├── Backtester (sonnet)        — WFO, backtest runs       │
│    ├── Risk Manager (sonnet)      — sizing, exposure, limits │
│    ├── Trade Executor (sonnet)    — OANDA order management   │
│    ├── Performance Analyst (sonnet) — results analysis       │
│    └── Improver (opus)            — daily synthesis + improve│
│                                                              │
│  Custom MCP Servers (in-process):                            │
│    ├── oanda_server    — candles, orders, positions, account │
│    ├── backtest_server — run_backtest, walk_forward, wfe     │
│    ├── telegram_server — send_message, get_updates           │
│    └── database_server — log_trade, query_trades, metrics    │
└────────────────┬───────────────────────────────────────────┘
                 ↓
┌────────────────────────────────────────────────────────────┐
│  TELEGRAM BOT (python-telegram-bot, systemd — always on)    │
│  Inbound: /status /positions /pause /resume /backtest       │
│           /report /improve /pairs /risk /help               │
│  Outbound: trade alerts, daily summaries, PR notifications  │
└────────────────────────────────────────────────────────────┘
```

## Agent Definitions

### Supervisor Agent
- **Model:** opus
- **Tools:** Agent, Read, Bash, Grep, Glob
- **Role:** Top-level orchestrator. Receives the daily improvement prompt or on-demand Telegram commands. Decides which agents to dispatch and how to combine their outputs. Makes adaptive routing decisions (e.g., poor WFE → dispatch Strategy Developer before re-running Backtester).
- **Runs in:** Scheduled mode (daily 22:00 UTC via systemd timer) and on-demand mode (triggered by Telegram commands)

### Strategy Developer Agent
- **Model:** opus
- **Tools:** Read, Write, Edit, Bash, Grep, Glob + `database_server` MCP tools
- **Role:** Always-on research engine component. Continuously researches and builds new strategy candidates. Tries new indicator combinations, parameter sets, entry/exit logic. Explores new strategy families when existing ones stagnate. Reads from the research queue (prioritised by the Improver) but also explores autonomously.
- **Constraints:** Must always create a feature branch. Must not modify risk parameters. Must not touch the engine code directly.
- **Always-on mode:** Runs as part of `strategy-research.service`. Continuously generates candidates, hands them to the Backtester for validation, and iterates based on results.

### Backtester Agent
- **Model:** sonnet
- **Tools:** Read, Bash, Grep + `backtest_server` MCP tools
- **Role:** Always-on research engine component. Continuously backtests and walk-forward optimises strategy candidates produced by the Strategy Developer. Computes WFE, Sharpe, profit factor, and sensitivity analysis. Validates promotion criteria for the portfolio lifecycle.
- **Constraints:** Read-only access to strategy code. Cannot modify strategies — only test them.
- **Always-on mode:** Runs as part of `strategy-research.service`. Receives candidates from Strategy Developer, runs full validation suite, logs results to database, and flags candidates that pass promotion gates.

### Risk Manager Agent
- **Model:** sonnet
- **Tools:** Read, Bash, Grep + `oanda_server` MCP tools (read-only subset)
- **Role:** Evaluates position sizing, validates exposure against limits, monitors drawdown. Checks proposed trades against risk rules before execution. Performs hourly spot-checks.
- **Key rules:** Max 1-2% risk per trade, max 5% total exposure, pause trading if drawdown exceeds configurable threshold. These defaults are refined by the Improver over time.

### Trade Executor Agent
- **Model:** sonnet
- **Tools:** Bash, Read + `oanda_server` MCP tools (full access)
- **Role:** Places and manages orders on OANDA demo account. Monitors fill status. Modifies stops and targets on open trades. Reports execution details.
- **Constraints:** All orders must be pre-approved by Risk Manager. Must attach SL/TP at order creation.

### Performance Analyst Agent
- **Model:** sonnet
- **Tools:** Read, Bash, Grep, Glob + `database_server` MCP tools
- **Role:** Analyzes both backtest and live demo trading results. Produces daily reports: win rate, profit factor, Sharpe, drawdown, MFE/MAE analysis, time-of-day patterns, per-pair breakdown, streak analysis. Identifies underperforming pairs and strategy weaknesses.

### Improver Agent
- **Model:** opus
- **Tools:** Read, Write, Edit, Bash, Grep, Glob, Agent + all MCP servers
- **Role:** The daily synthesis agent. Reads performance reports, identifies what needs improving, and orchestrates the improvement cycle. Can dispatch Backtester, Strategy Developer, and Risk Manager as sub-tasks. Decides whether changes are auto-approvable or require human review.
- **Decision framework:**
  - WFE > 0.5 + parameter change within bounds → auto-approve
  - WFE < 0.5 or structural issue → dispatch Strategy Developer
  - Strategy logic changes → create PR, notify via Telegram, require human approval
  - Risk parameter changes → always require human approval

## Always-On Strategy Research Engine

The Strategy Developer and Backtester run continuously as `strategy-research.service`:

```
Loop:
1. Strategy Developer proposes a candidate (new indicators, variations, new families)
2. Backtester validates: historical backtest → walk-forward → WFE → sensitivity
3. Results logged to database
   → Passing candidates promoted to OPTIMISE stage
   → Failing candidates logged with reasons for learning
4. Repeat — continuously exploring the strategy space
```

Research directions are prioritised by the Improver during the daily cycle, but the engine also explores autonomously.

## Daily Portfolio Management Cycle (22:00 UTC)

```
1. Supervisor spawns Performance Analyst
   → Analyses today's trades across ALL demo-testing strategies
   → Reviews research engine output (new candidates discovered today)
   → Produces portfolio-wide report

2. Supervisor spawns Improver

3. Improver runs portfolio management:
   a. PROMOTIONS: Check promotion criteria for each lifecycle stage
      → Auto-approve early-stage promotions (Research → Backtest → Optimise)
      → Flag Demo Testing and Live Ready promotions for human review
   b. RETIREMENTS: Check underperformance criteria
      → Auto-retire early-stage strategies
      → Flag Demo/Live retirements for human review
   c. PARAMETER TUNING: Walk-forward reoptimisation on active strategies
   d. RESEARCH DIRECTION: Update the research queue based on portfolio gaps
   e. RISK REVIEW: Portfolio-level exposure validation

4. Supervisor sends Telegram summary (portfolio status, promotions, retirements, research highlights)
```

## Additional Scheduled Runs

| Schedule | Service | What |
|----------|---------|------|
| Always on | `trading-bot.service` | Asyncio trading engine — executes all Demo Testing + Live Ready strategies |
| Always on | `strategy-research.service` | Always-on research engine — Strategy Developer + Backtester discovering new strategies |
| Always on | `telegram-bot.service` | Two-way Telegram command listener |
| Every 5 min | `trading-health.timer` | Health monitor: logs, heartbeat, process status |
| Hourly | `trading-risk-check.timer` | Risk Manager spot-check: exposure, margin, drawdown |
| Daily 22:00 UTC | `trading-supervisor.timer` | Daily portfolio management — promotions, retirements, research direction |

## Two-Way Telegram Commands

| Command | Action | Agent |
|---------|--------|-------|
| `/status` | Account summary, open positions, today's P&L | Risk Manager |
| `/positions` | Detailed open position list | Trade Executor |
| `/pause` | Pause all trading | Direct (flag) |
| `/resume` | Resume trading | Direct (flag) |
| `/backtest EUR_USD` | Run backtest on pair | Backtester |
| `/report` | On-demand performance report | Performance Analyst |
| `/improve` | Trigger improvement cycle | Improver |
| `/pairs` | Instrument scores, active pairs | Performance Analyst |
| `/risk` | Risk metrics | Risk Manager |
| `/help` | List commands | Direct |

## Custom MCP Servers

### oanda_server
- `get_candles(instrument, granularity, from_time, count)` — fetch historical/recent candles
- `place_order(instrument, units, sl, tp, order_type)` — place market/limit orders
- `get_positions()` — list open positions with unrealized P&L
- `get_account_summary()` — balance, NAV, margin, exposure
- `modify_trade(trade_id, sl, tp)` — update stop/target on open trade
- `close_trade(trade_id)` — close a specific trade
- `get_open_trades()` — list all open trades with details

### backtest_server
- `run_backtest(strategy, pairs, start_date, end_date, params)` — execute backtest
- `run_walk_forward(strategy, pairs, is_period, oos_period, n_trials)` — walk-forward optimisation
- `compute_wfe(is_results, oos_results)` — calculate Walk-Forward Efficiency

### telegram_server
- `send_message(text, parse_mode)` — send notification to user
- `get_updates(offset)` — poll for incoming commands

### database_server
- `log_trade(trade_data)` — insert trade journal entry
- `query_trades(filters)` — query trade history with filters
- `get_performance_metrics(period, pair)` — aggregated performance stats
- `get_daily_report(date)` — full daily performance report

## Auto-Approve vs Human Review

**Auto-approve (Improver can commit directly):**
- Parameter tweaks within bounds (e.g., EMA period ±5, ATR multiplier ±0.3)
- Instrument score updates within approved universe
- Regime-triggered posture shifts (defensive mode)
- Promotions from Research → Build → Backtest → Optimise (early lifecycle)
- Retirements from Research, Build, or Backtest stages

**Flag for review (PR + Telegram notification):**
- Parameter changes exceeding thresholds
- New instruments being added to active universe
- Retirements of strategies in Optimise stage

**Require human approval (PR + Telegram + block until approved):**
- Promotion to Demo Testing (deploys real orders on demo account)
- Promotion to Live Ready (marks strategy ready for real money)
- Strategy logic changes to strategies in Demo Testing or Live Ready
- Risk parameter modifications (position sizing, max drawdown, leverage)
- Retirements of strategies in Demo Testing or Live Ready
- Resuming trading after automatic pause

## Project Structure

```
oanda_self_improvement/
├── agents/                    # Agent definitions (system prompts + configs)
│   ├── supervisor.py
│   ├── strategy_developer.py
│   ├── backtester.py
│   ├── risk_manager.py
│   ├── trade_executor.py
│   ├── performance_analyst.py
│   └── improver.py
├── mcp_servers/               # Custom MCP tool servers
│   ├── oanda_server.py
│   ├── backtest_server.py
│   ├── telegram_server.py
│   └── database_server.py
├── engine/                    # The fast trading engine (no agents)
│   ├── __init__.py
│   ├── bot.py
│   ├── data_collector.py
│   ├── signal_generator.py
│   ├── order_manager.py
│   └── risk_checker.py
├── strategies/                # Strategy code (modified by agents)
│   ├── base.py
│   ├── ema_crossover.py
│   └── registry.py
├── analysis/                  # Analysis and backtesting code
│   ├── backtester.py
│   ├── walk_forward.py
│   ├── regime_detector.py
│   ├── instrument_scorer.py
│   └── performance.py
├── telegram_bot/              # Two-way Telegram service
│   ├── bot.py
│   └── commands.py
├── config/
│   ├── settings.yaml
│   └── thresholds.yaml
├── db/
│   └── models.py
├── logs/
├── reports/
├── systemd/
│   ├── trading-bot.service
│   ├── trading-supervisor.service
│   ├── trading-supervisor.timer
│   ├── trading-health.service
│   ├── trading-health.timer
│   ├── trading-risk-check.service
│   ├── trading-risk-check.timer
│   ├── strategy-research.service
│   └── telegram-bot.service
├── tests/
├── .env
├── CLAUDE.md
├── pyproject.toml
└── supervisor.py              # Entry point for Agent SDK supervisor
```

## Deployment Phases

### Phase 1: Foundation (weeks 1-2)
- OANDA practice account setup, API tokens
- Data collection: fetch M15 candles for all majors (6+ months), store in SQLite
- Core trading engine: asyncio, oandapyV20, structlog
- Deploy as systemd service
- Telegram notifications (outbound only)
- Paper trade: single EMA crossover on EUR/USD

### Phase 2: Strategy Pipeline and Backtesting (weeks 3-4)
- Multi-timeframe analysis (D1/H4 trend, H1 confirmation, M15 entry)
- Session filtering (London + NY overlap)
- Backtesting pipeline with walk-forward optimisation via Optuna
- Strategy lifecycle database (strategies table with lifecycle stages)
- Strategy base interface, registry, and 2-3 starter strategies
- Instrument scoring, select top pairs from majors

### Phase 3: Agent SDK Integration (weeks 5-6)
- Install claude-agent-sdk, build 5 MCP tool servers (oanda, backtest, database, telegram, portfolio)
- Define all 7 agent system prompts in agents/
- Build supervisor.py with --mode flag (daily, research, health, risk)
- Implement two-way Telegram commands including portfolio commands
- Set up systemd services and timers
- Write CLAUDE.md with safety rules
- Test full loop: error injection → detection → fix → PR → Telegram notification

### Phase 4: Always-On Research Engine (weeks 7-8)
- Deploy Strategy Research Engine as always-on systemd service
- Strategy Developer + Backtester running continuously
- HMM regime detector
- Full portfolio lifecycle pipeline with promotion gates
- Run complete system 2+ weeks, verify research engine discovers viable candidates

### Phase 5: Demo Portfolio Deployment (week 9+)
- Promote best strategies to Demo Testing on OANDA demo account
- Trading engine executes multiple strategies simultaneously
- Research engine continues discovering new candidates in parallel
- Strategies passing demo validation (2-4 weeks) promoted to Live Ready

### Phase 6: Live Portfolio (when ready)
- 3+ strategies in Live Ready with diverse characteristics
- Switch Live Ready strategies from demo to live OANDA endpoints
- Research engine and demo pipeline continue running
- Portfolio continuously evolves with new strategies

## Key Technical Decisions

1. **Python** — chosen for finance ecosystem (pandas, optuna, hmmlearn, oandapyV20)
2. **Agent SDK over CLI** — programmatic control, custom MCP tools, model-per-agent, no CLI dependency
3. **Smart Supervisor pattern** — supervisor agent makes adaptive routing decisions vs dumb pipeline
4. **Daily improvement** — faster feedback loop than weekly, with auto-approve bounds preventing overfit
5. **systemd timers** — robust scheduling with logging, restart-on-failure, no container overhead
6. **SQLite start** — zero setup, proven pattern, SQLAlchemy ORM for future PostgreSQL migration
7. **Separate trading engine** — fast asyncio loop independent of agents, agents observe/improve but don't execute
8. **Two-way Telegram** — full command interface for on-demand agent invocation

## Environment Variables (.env)

```
# OANDA
OANDA_DEMO_ACCOUNT_ID=101-004-38617973-001
OANDA_ACCOUNT_ID=001-004-20781136-004
OANDA_ACCESS_TOKEN=572d293f...
OANDA_ENVIRONMENT=demo

# Telegram
BOT_API=8607052240:AAEg...
BOTNAME=d6bq3yw8m1zx4f0_bot
TELEGRAM_CHAT_ID=<to be configured>

# Anthropic
ANTHROPIC_API_KEY=<to be configured>
```

## Cost Estimate

Using the Agent SDK with API billing:
- **Health checks (every 5 min):** ~$0.01-0.05 each → ~$3-15/day
- **Hourly risk checks:** ~$0.02-0.10 each → ~$0.50-2.50/day
- **Always-on research engine:** ~$0.50-3.00 per research cycle → ~$10-40/day (largest cost driver)
- **Daily portfolio management:** ~$0.50-5.00
- **On-demand Telegram commands:** ~$0.02-0.20 each
- **Estimated daily total:** ~$15-60/day

The research engine can be throttled during low-priority hours or paused via Telegram to manage costs. Using sonnet for worker agents and opus only for supervisor/strategy-dev/improver keeps costs down.
