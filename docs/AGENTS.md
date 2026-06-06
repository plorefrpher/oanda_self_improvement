# Agent SDK Multi-Agent Architecture

The trading system uses the Claude Agent SDK to orchestrate a team of specialised AI agents. Each agent has a focused responsibility, a tailored system prompt, and access to specific MCP server tools. The supervisor agent coordinates all others.

## Architecture

```
                        +-------------------+
                        |    Supervisor     |
                        | (orchestrator)    |
                        +--------+----------+
                                 |
        +----------+------+------+------+----------+----------+
        |          |      |      |      |          |          |
   +----v---+ +---v--+ +-v---+ +v----+ +v-------+ +v-------+ +v--------+
   |Strategy | |Back- | |Risk | |Trade| |Perf    | |Improver| |Internet |
   |Developer| |tester| |Mgr  | |Exec | |Analyst | |        | |Research |
   +----+----+ +--+---+ +--+--+ +--+--+ +---+----+ +---+----+ +---+-----+
        |         |        |       |         |          |          |
        +----+----+--------+-------+---------+----------+----------+
             |
    +--------v----------+
    |    MCP Servers     |
    | oanda, backtest,   |
    | database, portfolio,|
    | telegram            |
    +--------------------+
```

## Entry Point

The system is launched via `supervisor.py` in the project root:

```bash
python supervisor.py --mode daily     # Daily improvement cycle (22:00 UTC)
python supervisor.py --mode research  # Always-on research engine
python supervisor.py --mode health    # Health checks (every 5 min)
python supervisor.py --mode risk      # Risk spot-checks (hourly)
```

Each mode loads a different system prompt and tool set, then spawns a Claude agent with that context.

## Agent Definitions

All agent prompts live in `agents/`. Each module exports a system prompt string used by the supervisor when dispatching that agent.

### Supervisor (`agents/supervisor.py`)

The master orchestrator. Manages the strategy portfolio lifecycle, dispatches specialised agents, and enforces promotion/retirement gates.

**Responsibilities:**
- Portfolio management (promote, retire, reoptimise strategies)
- Agent dispatch (delegate work to specialist agents)
- Promotion gate enforcement (auto-approve early stages, flag later stages)
- Research direction (prioritise strategy families and instrument gaps)
- Risk oversight (daily and on-demand portfolio validation)

**Available sub-agents:** strategy-developer, backtester, risk-manager, trade-executor, performance-analyst, improver

**Operational modes:**

| Mode | Trigger | Prompt | Purpose |
|---|---|---|---|
| `daily` | Timer at 22:00 UTC | `DAILY_IMPROVEMENT_PROMPT` | Full portfolio review, promotions, retirements, Telegram summary |
| `research` | Always-on service | `RESEARCH_ENGINE_PROMPT` | Continuous strategy discovery and validation |
| `health` | Timer every 5 min | `HEALTH_CHECK_PROMPT` | Engine status, OANDA connectivity, stuck trades, margin |
| `risk` | Timer every 1 hr | `RISK_CHECK_PROMPT` | Exposure, drawdown, SL/TP verification |

### Strategy Developer (`agents/strategy_developer.py`)

Researches and builds new strategy candidates by generating Python code.

**Expertise:**
- Strategy families: trend-following, mean-reversion, breakout
- Technical analysis: M15 charts, indicator parameter selection
- Optimal defaults: RSI(14), EMA(50) structural, EMA(5/9) fast, ATR(14)
- Session filtering: London (07-16 UTC), New York (12-21 UTC)
- Target metrics: 45-60% win rate, 1:1.5-1:2 risk-reward, PF > 1.5

**Output:** New `.py` strategy files conforming to the `BaseStrategy` interface, registered with the `@register` decorator.

### Backtester (`agents/backtester.py`)

Runs historical tests and walk-forward optimisation to validate strategy candidates.

**Tools used:** `run_backtest()`, `run_walk_forward()`, `compute_wfe()`, `run_sensitivity()`

**Key thresholds:**

| Gate | Metric | Minimum |
|---|---|---|
| Backtest pass | Profit factor | > 1.0 |
| Backtest pass | Trade count | >= 30 |
| Backtest pass | Sharpe ratio | > 0.0 |
| Optimisation pass | WFE | > 0.5 |
| Optimisation pass | Sharpe ratio | > 0.5 |
| Sensitivity | Parameter perturbation (+-20%) | Graceful degradation |

**WFO configuration:** 5-week in-sample, 1-week out-of-sample, 200 Optuna trials, TPE sampler, maximise Sharpe.

### Risk Manager (`agents/risk_manager.py`)

Validates position sizing and portfolio-level risk constraints.

**Enforced limits (absolute):**
- Max 2% risk per trade per strategy
- Max 6% total portfolio risk
- Max 15% drawdown (auto-pause trigger)
- Max 50% exposure on any single pair
- All trades must have SL/TP

**Drawdown response:**
- 10% DD: WARNING -- reduce position sizes by 50%, send Telegram alert
- 15% DD: CRITICAL -- pause all trading, require human approval to resume

### Trade Executor (`agents/trade_executor.py`)

Places and manages orders on the OANDA demo account.

**Capabilities:**
- Market and limit order placement with SL/TP
- Trade modification (SL/TP adjustment)
- Trade closure
- Position management (breakeven stops, partial closes, trailing stops)

**Safety rules:**
- ONLY execute on demo account (practice environment)
- ALWAYS attach SL and TP at order creation
- Verify position size against risk manager before execution
- Log every order attempt, fill, modification, and closure

### Performance Analyst (`agents/performance_analyst.py`)

Analyses trading results and generates portfolio reports.

**Metrics tracked:**

| Level | Metrics |
|---|---|
| Per-strategy | Win rate, PF, Sharpe, max DD, expectancy, trade count |
| Portfolio-wide | Combined Sharpe, total DD, correlation, diversification ratio |
| Backtest vs live | Sharpe divergence, PF divergence, DD divergence |
| Per-trade | MFE, MAE, hold time, spread cost |

**Promotion indicators:** Consistent backtest outperformance, WFE > 0.5, live within 30% of backtest for 2+ weeks.

**Retirement indicators:** 3+ consecutive losing weeks, WFE < 0.3, live divergence > 30%.

### Improver (`agents/improver.py`)

Runs the daily synthesis cycle -- the "brain" that decides what to promote, retire, and research next.

**Daily cycle (22:00 UTC):**
1. Review performance analyst's portfolio report
2. Promote strategies meeting gates (auto-approve early stages)
3. Retire underperforming strategies
4. Trigger WFO reoptimisation for degrading performance
5. Update research queue based on portfolio gaps
6. Validate portfolio-level risk and diversification
7. Send Telegram summary

**Decision framework:**

| Action | Early stages | Late stages |
|---|---|---|
| Promote | AUTO-APPROVE | HUMAN APPROVAL required |
| Retire | AUTO-APPROVE | HUMAN APPROVAL required |
| Param tweak (within bounds) | AUTO-APPROVE | AUTO-APPROVE |
| Param tweak (outside bounds) | FLAG for review | HUMAN APPROVAL required |

### Research Agent (`agents/research_agent.py`)

Generates new strategy code from templates and research directions.

**Template families:** ~10 base patterns (EMA-MACD, dual-EMA-SAR, RSI divergence, Bollinger squeeze, Ichimoku, VWAP reversion, multi-TF pullback, session momentum, stochastic cross, etc.)

**Output:** Complete strategy `.py` files with parameter bounds for Optuna optimisation.

### Internet Researcher (`agents/internet_researcher.py`)

Draws from an embedded knowledge base of 30+ strategies from trading literature.

**Sources referenced:** Kathy Lien (Day Trading the Currency Market), Alexander Elder, Larry Connors, Perry Kaufman, and others.

**Strategy ideas catalogued:**
- Carry trade momentum
- Asian range breakout
- London breakout
- VWAP reversion
- ATR-based support/resistance breakout
- Higher timeframe bias confirmation
- Ichimoku cloud adaptation
- Multi-timeframe pullback entries

## MCP Servers

MCP (Model Context Protocol) servers expose tools that agents call to interact with external systems. All servers live in `mcp_servers/`.

### OANDA Server (`mcp_servers/oanda_server.py`)

Wraps the OANDA REST API for market data and order management.

**Tools:**

| Tool | Description |
|---|---|
| `get_candles()` | Fetch historical candlestick data (bid/ask OHLCV) |
| `place_order()` | Place market/limit order with mandatory SL/TP |
| `modify_trade()` | Update SL/TP on an open trade |
| `close_trade()` | Close a specific trade by ID |
| `get_account_summary()` | Balance, NAV, margin, unrealised P&L |
| `get_positions()` | Open positions with units and P&L |
| `get_open_trades()` | List of open trades with details |

**Safety:** Only allows demo environment for write operations. SL/TP mandatory on all orders. Account ID validation on every call.

### Backtest Server (`mcp_servers/backtest_server.py`)

Runs backtests, walk-forward optimisation, and validation analysis.

**Tools:**

| Tool | Description |
|---|---|
| `run_backtest()` | Execute historical backtest on a strategy + parameters |
| `run_walk_forward()` | Rolling WFO with in-sample/out-of-sample windows |
| `compute_wfe()` | Calculate Walk-Forward Efficiency from IS/OOS results |
| `run_sensitivity()` | Parameter perturbation analysis (+-10-20%) |

**Implementation:** Loads candles from local SQLite database. Dynamically imports strategy modules. Simple vectorised trade simulator with realistic spread accounting.

### Database Server (`mcp_servers/database_server.py`)

Provides trade journaling and query capabilities.

**Tools:**

| Tool | Description |
|---|---|
| `log_trade()` | Insert or update a trade journal entry |
| `query_trades()` | Filter trades by date, strategy, pair, status |
| `get_performance_metrics()` | Aggregated stats (win rate, Sharpe, PF, etc.) |
| `get_daily_report()` | Full daily performance summary |
| `get_portfolio()` | Strategy lifecycle overview |

### Portfolio Server (`mcp_servers/portfolio_server.py`)

Manages strategy lifecycle state and research queue.

**Tools:**

| Tool | Description |
|---|---|
| `get_portfolio()` | List all strategies grouped by lifecycle stage |
| `promote_strategy()` | Advance strategy to next stage (enforces gates) |
| `retire_strategy()` | Mark strategy as retired with reason |
| `get_research_queue()` | List pending research directions |
| `log_research_result()` | Mark research direction complete with notes |

**Gate enforcement:** Reads thresholds from `config/thresholds.yaml` and validates min PF, Sharpe, WFE for each promotion stage.

### Telegram Server (`mcp_servers/telegram_server.py`)

Sends notifications and alerts to the operator via Telegram.

**Tools:**

| Tool | Description |
|---|---|
| `send_message()` | Send HTML/Markdown formatted message to chat |
| `send_alert()` | High-priority notification (for errors, drawdown) |
| `send_silent_notification()` | Background message (for routine updates) |

## Agent Communication Flow

Agents do not communicate directly with each other. All coordination flows through the supervisor:

1. **Supervisor** receives a task (daily cycle, research direction, health check)
2. **Supervisor** dispatches the appropriate specialist agent with context
3. **Specialist agent** uses MCP server tools to execute its work
4. **Specialist agent** returns results to the supervisor
5. **Supervisor** makes decisions based on results and dispatches next agent if needed

This hub-and-spoke model keeps agent responsibilities clean and prevents circular dependencies.

## Cost Considerations

The Agent SDK uses Claude API calls. Estimated daily costs:

| Mode | Frequency | Estimated cost |
|---|---|---|
| Daily cycle | Once at 22:00 UTC | $5-15 per run |
| Research engine | Continuous | $10-40 per day |
| Health check | Every 5 minutes | $1-3 per day |
| Risk check | Every hour | $1-3 per day |
| **Total** | | **$15-60 per day** |

Costs scale with research intensity and number of strategy candidates being validated.
