# Self-improving forex trading system: a complete technical playbook

**A 15-minute forex system on OANDA, orchestrated by a Claude Agent SDK multi-agent supervisor, that gets better with every trade.** This playbook covers the full stack: OANDA v20 API integration, a Python-based Agent SDK supervisor with 7 specialised agents, walk-forward re-optimisation, regime detection, and production-grade infrastructure for an always-on local machine. Every component is designed for a UK-based spread betting account where profits are tax-free, targeting liquid forex major pairs on 15-minute charts.

The architecture follows a five-layer pipeline: **data collection → signal generation → order execution → monitoring → self-improvement**, with a Smart Supervisor agent sitting above the entire stack — dispatching specialised worker agents to detect errors, analyse performance, and implement improvements — all under human-in-the-loop guardrails. The improvement cycle runs **daily**, with both backtest and live demo trading results feeding the self-improvement loop.

---

## Part 1: OANDA v20 API — the execution backbone

### Choosing the right Python library

Three libraries compete for OANDA v20 integration. **oandapyV20 is the production choice.** Maintained by Feite Brekeveld, it wraps every v20 endpoint — accounts, instruments, orders, trades, positions, pricing, and streaming. Its `contrib.requests` module provides helper classes for order construction (MarketOrderRequest, LimitOrderRequest, StopOrderRequest, TrailingStopLossOrderRequest), and `contrib.factories.InstrumentsCandlesFactory` auto-paginates historical candle requests past the 5,000-record-per-request limit. The last release (v0.7.2) dates from 2021, but this reflects API stability, not abandonment — the v20 API itself has not changed.

**tpqoa** (by Yves Hilpisch) is a higher-level pandas-centric wrapper that returns DataFrames directly from `get_history()`. It is excellent for rapid prototyping and backtesting but covers fewer endpoints and carries a "technological illustration only" disclaimer. The **official v20 SDK** (`pip install v20`) has minimal maintenance and requires more boilerplate. Use oandapyV20 for production; keep tpqoa handy for quick research.

### API endpoints, rate limits, and data access

The v20 REST API exposes two base URL sets. Practice uses `api-fxpractice.oanda.com` and `stream-fxpractice.oanda.com`; live uses `api-fxtrade.oanda.com` and `stream-fxtrade.oanda.com`. All endpoints, schemas, and authentication are identical between environments — the only difference is the hostname. Authentication is a Bearer token in the Authorization header, generated from the OANDA account settings page.

Rate limits are generous for a 15-minute system: **120 REST requests per second** per IP (HTTP 429 on excess), a maximum of **20 active streaming connections**, and a cap of **2 new connections per second**. OANDA recommends staying below 100 requests/second on persistent connections. For a system polling 15-minute candles across 20 pairs, you will use roughly 20–40 requests per 15-minute cycle — well within limits.

**Getting 15-minute candle data** uses the instruments candles endpoint with `granularity=M15`. OANDA supports 21 granularities from S5 to Monthly, with M15 being a first-class citizen. Each request returns up to 5,000 candles; for longer histories, the InstrumentsCandlesFactory handles automatic pagination:

```python
from oandapyV20.contrib.factories import InstrumentsCandlesFactory
import oandapyV20

client = oandapyV20.API(access_token=TOKEN, environment="practice")
params = {"granularity": "M15", "from": "2024-01-01T00:00:00Z", "price": "BA", "count": 5000}
for batch in InstrumentsCandlesFactory(instrument="EUR_USD", params=params):
    client.request(batch)
    candles = batch.response["candles"]
```

For **real-time 15m candles**, poll the candles endpoint every 15 minutes using `includeFirst=False` with the last completed candle's timestamp as `from`. The streaming endpoint (`/v3/accounts/{id}/pricing/stream`) delivers tick-level bid/ask data with full depth-of-market, but OANDA explicitly notes that you cannot reliably construct OHLC candles from stream packets — polling is the correct approach for candle-based strategies.

### Order management and execution

The v20 API supports nine order types. For a 15-minute system, the core set is **MARKET** (immediate execution), **LIMIT** (entry at specified price or better), **STOP_LOSS** and **TAKE_PROFIT** (attached to trades), and **TRAILING_STOP_LOSS** (dynamic trailing distance). A critical production pattern is attaching SL/TP at order creation, not after fill:

```python
from oandapyV20.contrib.requests import (
    MarketOrderRequest, StopLossDetails, TakeProfitDetails, TrailingStopLossDetails
)
import oandapyV20.endpoints.orders as orders

order = MarketOrderRequest(
    instrument="EUR_USD",
    units=10000,  # Long 10K units
    stopLossOnFill=StopLossDetails(price=1.0830).data,
    takeProfitOnFill=TakeProfitDetails(price=1.0890).data,
    # Or use trailing: trailingStopLossOnFill=TrailingStopLossDetails(distance=0.0050).data
)
r = orders.OrderCreate(accountID, data=order.data)
response = client.request(r)
```

TimeInForce options include FOK (fill or kill, default for market orders), GTC (good till cancelled, default for limit/stop), GTD (good till date), and GFD (good for day). Orders can be cancelled via `OrderCancel` or replaced atomically via `OrderReplace`. Dependent orders on open trades (SL, TP, TSL) are modified through the trade orders endpoint.

**Account state** comes from `AccountSummary` (balance, unrealizedPL, NAV, marginUsed, marginAvailable, openTradeCount) and `OpenPositions`/`OpenTrades` for current exposure. The recommended polling pattern: call `AccountDetails` once at startup to capture `lastTransactionID`, then use `AccountChanges` with `sinceTransactionID` for lightweight incremental updates.

### Spread betting specifics

OANDA spread betting is available exclusively to UK and Republic of Ireland residents through **OANDA Europe Ltd**. It runs on a separate v20 sub-account — you create a spread betting sub-account from your OANDA portal, and the API works identically to a CFD account. Same endpoints, same order types, same streaming. The mechanical difference: in spread betting you stake per point (in GBP), while CFDs trade units/contracts. The API abstracts this — you specify `units` in both cases, and OANDA handles the per-point calculation internally.

**Typical spreads** on OANDA's spread-only pricing (no commission):

| Pair | Typical spread | Notes |
|------|---------------|-------|
| EUR/USD | **0.6–1.0 pips** | Tightest during London-NY overlap |
| GBP/USD | 1.0–1.5 pips | Wider during Asian session |
| USD/JPY | 1.0–1.5 pips | Tightest during Tokyo-London |
| EUR/GBP | 0.9–1.5 pips | Best during London |
| AUD/USD | 1.0–1.5 pips | Variable |
| USD/CAD | 1.4–2.0 pips | Wider than majors |

Spreads are variable and widen during news events, session transitions, and low-liquidity periods. BrokerChooser's 2025 testing measured OANDA's EUR/USD average at **0.9 pips** against an industry average of 0.6 pips. For a 15-minute system targeting 15–25 pip moves, spread cost is **3–7% per trade** on EUR/USD — meaningful but manageable with proper pair selection favouring the tightest-spread instruments.

---

## Part 2: Claude Agent SDK — the multi-agent supervisor

### Why the Agent SDK, not Claude Code CLI

The original architecture used Claude Code CLI invocations via cron — stateless, ephemeral sessions with no inter-agent communication. The **Claude Agent SDK** (`claude-agent-sdk` for Python) provides a fundamentally better foundation: programmatic control over agent spawning, custom MCP tool servers for domain-specific capabilities (OANDA API, backtesting, Telegram), per-agent model selection, and adaptive routing where the supervisor can dynamically decide which agents to dispatch based on intermediate results.

The key abstraction is `AgentDefinition` — each agent gets its own system prompt (defining its expertise and decision framework), tool whitelist (restricting what it can touch), and model choice (opus for complex reasoning, sonnet for focused execution). The supervisor is itself a Claude agent that uses the `Agent` tool to dispatch workers, synthesise their outputs, and make routing decisions.

```python
pip install claude-agent-sdk
```

### The seven-agent architecture

The system uses a **Smart Supervisor** pattern: the supervisor is a full Claude agent that dynamically decides which specialised workers to dispatch and how to combine their outputs. This enables adaptive workflows — for example, if the Backtester reports poor walk-forward efficiency, the supervisor can route to the Strategy Developer before re-running validation, rather than following a rigid pipeline.

A key design principle is the **strategy lifecycle and portfolio approach**. The system does not maintain a single strategy — it continuously researches, builds, backtests, and validates a **portfolio of strategies** across different families (trend-following, mean-reversion, breakout) and pairs. Strategies are promoted through lifecycle stages: Research → Build → Backtest → Optimise → Demo Testing → Live Ready. Underperforming strategies are retired. The goal is a diversified portfolio of validated strategies ready for live trading.

```
┌─────────────────────────────────────────────────────────────┐
│  AGENT SDK SUPERVISOR (Python application)                   │
│                                                              │
│  supervisor.py → query() with AgentDefinitions               │
│    ├── Strategy Developer (opus)  — researches/builds new    │
│    │                                strategies continuously  │
│    ├── Backtester (sonnet)        — always-on validation     │
│    │                                and WFO engine           │
│    ├── Risk Manager (sonnet)      — sizing, exposure, limits │
│    ├── Trade Executor (sonnet)    — OANDA order management   │
│    ├── Performance Analyst (sonnet) — portfolio-wide analysis│
│    └── Improver (opus)            — daily synthesis + promote│
│                                     /retire decisions        │
│                                                              │
│  Custom MCP Servers (in-process):                            │
│    ├── oanda_server    — candles, orders, positions, account │
│    ├── backtest_server — run_backtest, walk_forward, wfe     │
│    ├── telegram_server — send_message, get_updates           │
│    └── database_server — log_trade, query_trades, metrics    │
│    └── portfolio_server — strategy lifecycle, promotions     │
└────────────────────────────────────────────────────────────┘
```

### Strategy lifecycle and portfolio management

Every strategy in the system has a lifecycle status tracked in the database:

```
RESEARCH → BUILD → BACKTEST → OPTIMISE → DEMO TESTING → LIVE READY
                                              ↓              ↓
                                          RETIRED        RETIRED
```

**Lifecycle stages:**

| Stage | Description | Duration | Exit criteria |
|-------|-------------|----------|---------------|
| **Research** | Strategy Developer explores new indicator combinations, entry/exit logic, or strategy families | Hours–days | Hypothesis formed with testable parameters |
| **Build** | Strategy Developer writes the strategy code following the base interface | Hours | Code compiles, passes unit tests |
| **Backtest** | Backtester runs historical backtest across target pairs | Minutes–hours | PF > 1.0, positive expectancy, 30+ trades |
| **Optimise** | Backtester runs walk-forward optimisation with Optuna | Hours | WFE > 0.5, Sharpe > threshold, stable sensitivity analysis |
| **Demo Testing** | Strategy deployed to OANDA demo account for live validation | 2–4 weeks minimum | Live results match backtest expectations (within tolerance), consistent performance |
| **Live Ready** | Strategy validated and available for the live portfolio | Ongoing | Continues to meet performance thresholds |
| **Retired** | Strategy removed from active use | Terminal | Underperformance beyond tolerance for defined period |

**Promotion gates:**
- **Backtest → Optimise:** Profit factor > 1.0, minimum 30 trades, positive Sharpe
- **Optimise → Demo Testing:** WFE > 0.5, sensitivity analysis passes (±10–20% parameter perturbation shows graceful degradation), Sharpe > 0.5
- **Demo Testing → Live Ready:** Minimum 2 weeks live demo trading, live Sharpe within 30% of backtest Sharpe, no drawdown exceeding 2× backtest max drawdown, profit factor > 1.3
- **Any stage → Retired:** Consecutive losing weeks exceeding tolerance, WFE drops below 0.3, or the Improver determines the strategy family is no longer viable in current market conditions

**Portfolio composition goals:**
- Minimum 3 strategies in Demo Testing or Live Ready at any time
- Diversity across strategy families (at least 2 of: trend-following, mean-reversion, breakout)
- Diversity across pairs (no more than 50% of portfolio exposure on a single pair)
- Diversity across regimes (strategies that perform in different HMM states)

### Agent definitions and tool access

Each agent is defined as an `AgentDefinition` with a focused system prompt (its "skill"), a restricted tool set, and an appropriate model:

| Agent | Tools | Model | Role |
|-------|-------|-------|------|
| **Supervisor** | Agent, Read, Bash, Grep, Glob + all MCP servers | opus | Orchestrates all agents, manages strategy lifecycle promotions/retirements |
| **Strategy Developer** | Read, Write, Edit, Bash, Grep, Glob + `database_server` MCP | opus | Continuously researches and builds new strategy candidates. Tries new indicators, parameter sets, entry/exit logic. Explores new strategy families when existing ones stagnate |
| **Backtester** | Read, Bash, Grep + `backtest_server` MCP | sonnet | Always-on research engine. Continuously backtests and walk-forward optimises strategy candidates. Validates promotion criteria |
| **Risk Manager** | Read, Bash, Grep + `oanda_server` MCP (read-only) | sonnet | Position sizing, exposure validation, drawdown monitoring. Validates portfolio-level risk across all active demo strategies |
| **Trade Executor** | Bash, Read + `oanda_server` MCP (full access) | sonnet | Places/manages orders on OANDA demo account for multiple strategies simultaneously |
| **Performance Analyst** | Read, Bash, Grep, Glob + `database_server`, `portfolio_server` MCP | sonnet | Analyses the full portfolio across all lifecycle stages. Tracks backtest vs live divergence. Identifies candidates for promotion or retirement |
| **Improver** | Read, Write, Edit, Bash, Grep, Glob, Agent + all MCP servers | opus | Daily synthesis — reviews portfolio health, triggers promotions/retirements, directs Strategy Developer's research priorities |

The supervisor entry point:

```python
import asyncio
from claude_agent_sdk import query, ClaudeAgentOptions, AgentDefinition

async def run_daily_improvement():
    agents = {
        "strategy-developer": AgentDefinition(
            description="Writes and modifies trading strategy code. Use when strategy logic needs changes.",
            prompt=STRATEGY_DEV_PROMPT,  # Loaded from agents/strategy_developer.py
            tools=["Read", "Write", "Edit", "Bash", "Grep", "Glob"],
            model="opus",
        ),
        "backtester": AgentDefinition(
            description="Runs backtests and walk-forward analysis. Use to validate strategies.",
            prompt=BACKTESTER_PROMPT,
            tools=["Read", "Bash", "Grep", "mcp__backtest__run_backtest",
                   "mcp__backtest__run_walk_forward", "mcp__backtest__compute_wfe"],
            model="sonnet",
        ),
        "risk-manager": AgentDefinition(
            description="Evaluates position sizing, exposure, and drawdown limits.",
            prompt=RISK_MANAGER_PROMPT,
            tools=["Read", "Bash", "Grep", "mcp__oanda__get_positions",
                   "mcp__oanda__get_account_summary"],
            model="sonnet",
        ),
        "trade-executor": AgentDefinition(
            description="Places and manages orders on OANDA. Use for trade execution.",
            prompt=TRADE_EXECUTOR_PROMPT,
            tools=["Bash", "Read", "mcp__oanda__place_order",
                   "mcp__oanda__modify_trade", "mcp__oanda__close_trade",
                   "mcp__oanda__get_open_trades"],
            model="sonnet",
        ),
        "performance-analyst": AgentDefinition(
            description="Analyses trading performance from backtest and live results.",
            prompt=PERFORMANCE_ANALYST_PROMPT,
            tools=["Read", "Bash", "Grep", "Glob",
                   "mcp__database__query_trades", "mcp__database__get_performance_metrics",
                   "mcp__database__get_daily_report"],
            model="sonnet",
        ),
        "improver": AgentDefinition(
            description="Daily improvement agent. Synthesises all feedback and proposes improvements.",
            prompt=IMPROVER_PROMPT,
            tools=["Read", "Write", "Edit", "Bash", "Grep", "Glob", "Agent"],
            model="opus",
        ),
    }

    async for message in query(
        prompt=DAILY_IMPROVEMENT_PROMPT,
        options=ClaudeAgentOptions(
            allowed_tools=["Read", "Bash", "Grep", "Glob", "Agent"],
            agents=agents,
            mcp_servers={
                "oanda": oanda_server,
                "backtest": backtest_server,
                "telegram": telegram_server,
                "database": database_server,
            },
            system_prompt=SUPERVISOR_SYSTEM_PROMPT,
            permission_mode="acceptEdits",
        ),
    ):
        if hasattr(message, "result"):
            print(message.result)

asyncio.run(run_daily_improvement())
```

### Custom MCP tool servers

Four in-process MCP servers provide domain-specific tools that agents can call:

**oanda_server** — wraps oandapyV20 for broker interaction:
- `get_candles(instrument, granularity, from_time, count)` — fetch historical/recent candles
- `place_order(instrument, units, sl, tp, order_type)` — place market/limit orders
- `get_positions()` — list open positions with unrealised P&L
- `get_account_summary()` — balance, NAV, margin, exposure
- `modify_trade(trade_id, sl, tp)` — update stop/target on open trade
- `close_trade(trade_id)` — close a specific trade
- `get_open_trades()` — list all open trades with details

**backtest_server** — wraps the backtesting/optimisation pipeline:
- `run_backtest(strategy, pairs, start_date, end_date, params)` — execute backtest
- `run_walk_forward(strategy, pairs, is_period, oos_period, n_trials)` — walk-forward optimisation
- `compute_wfe(is_results, oos_results)` — calculate Walk-Forward Efficiency

**portfolio_server** — wraps the strategy lifecycle and portfolio management:
- `get_portfolio()` — list all strategies with their lifecycle status
- `get_strategy_status(strategy_id)` — detailed status of a specific strategy
- `promote_strategy(strategy_id, from_stage, to_stage, evidence)` — promote with backtest evidence
- `retire_strategy(strategy_id, reason)` — retire a strategy
- `get_research_queue()` — list of research directions and priorities
- `log_research_result(strategy_id, result_data)` — log research/backtest findings

**telegram_server** — wraps python-telegram-bot for two-way communication:
- `send_message(text, parse_mode)` — send notification to user
- `get_updates(offset)` — poll for incoming commands

**database_server** — wraps SQLAlchemy for trade data access:
- `log_trade(trade_data)` — insert trade journal entry
- `query_trades(filters)` — query trade history with filters
- `get_performance_metrics(period, pair)` — aggregated performance stats
- `get_daily_report(date)` — full daily performance report

```python
from claude_agent_sdk import tool, create_sdk_mcp_server

@tool(
    "get_candles",
    "Fetch OANDA candle data for an instrument",
    {"instrument": str, "granularity": str, "from_time": str, "count": int},
)
async def get_candles(args):
    params = {
        "granularity": args["granularity"],
        "from": args["from_time"],
        "count": args["count"],
        "price": "BA",
    }
    # Use oandapyV20 to fetch candles
    from oandapyV20.contrib.factories import InstrumentsCandlesFactory
    candles = []
    for batch in InstrumentsCandlesFactory(instrument=args["instrument"], params=params):
        client.request(batch)
        candles.extend(batch.response["candles"])
    return {"content": [{"type": "text", "text": json.dumps(candles)}]}

oanda_server = create_sdk_mcp_server(
    name="oanda", version="1.0.0",
    tools=[get_candles, place_order, get_positions, get_account_summary,
           modify_trade, close_trade, get_open_trades],
)
```

### Guardrails and safety

Safety is enforced at multiple layers:

**Tool restrictions per agent.** The Strategy Developer cannot execute trades (no `oanda_server` order tools). The Trade Executor cannot modify strategy code (no `Write`/`Edit`). The Backtester is read-only. Each agent can only access the tools it needs.

**Custom permission handlers.** The Agent SDK's `can_use_tool` callback intercepts dangerous operations:

```python
from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

async def trading_safety_check(tool_name, input_data, context):
    # Block any attempt to switch from demo to live
    if "fxtrade.oanda.com" in str(input_data):
        return PermissionResultDeny(
            message="BLOCKED: Live trading endpoint detected. Demo only.",
            interrupt=True,
        )
    # Block risk parameter modifications outside approved bounds
    if tool_name == "Edit" and "config/thresholds.yaml" in str(input_data.get("file_path", "")):
        return PermissionResultDeny(
            message="BLOCKED: Risk parameter modification requires human approval.",
            interrupt=True,
        )
    return PermissionResultAllow(updated_input=input_data)
```

**CLAUDE.md rules.** The project root CLAUDE.md is still read by agents as project context:

```markdown
# Trading System — Agent Rules
## ABSOLUTE RESTRICTIONS
- NEVER execute trades on the live account — demo only
- NEVER change risk parameters (max_position_size, max_drawdown, leverage) without human approval
- NEVER modify API keys, credentials, or account settings
- NEVER push directly to main branch — always use feature branches
- ALWAYS run full test suite before committing
- ALWAYS attach SL/TP at order creation

## Architecture
- Python 3.11+, asyncio trading engine, oandapyV20 for OANDA API
- Claude Agent SDK for supervisor/agent orchestration
- SQLite for trade storage, structlog for JSON logging
- Strategy code in strategies/, agent definitions in agents/
- All config in config/, all MCP servers in mcp_servers/
```

### Cost model for Agent SDK usage

The Claude Agent SDK bills through the **Claude Code subscription plan**, not direct Anthropic API token billing. This means usage is covered by your existing Claude Code Max subscription ($100–200/month), which includes generous usage limits for programmatic SDK invocations. This is significantly cheaper than API pay-per-token billing for high-frequency agent usage.

The always-on research engine and frequent health checks would be prohibitively expensive on API billing ($15–60/day) but are manageable under the Claude Code subscription model. Monitor usage against your plan limits — the research engine can be throttled or paused via Telegram (`/pause research`) if you approach limits.

**No `ANTHROPIC_API_KEY` is required.** The SDK authenticates through the same mechanism as Claude Code CLI.

---

## Part 3: Strategies optimised for 15-minute forex

### What works on 15-minute charts

Three strategy families consistently show positive expectancy on 15-minute forex across backtests and practitioner reports:

**Trend-following with pullback entries** has the strongest consensus. Use the 4H chart to identify the macro trend direction and key support/resistance zones, the 1H chart to confirm bias (higher highs/lows for uptrends), and the 15m chart for entry timing. Enter on 15m pullbacks to structure — bullish price action at 4H support levels, bearish patterns at 4H resistance. This multi-timeframe approach filters out noise that plagues single-timeframe systems.

**EMA crossover systems** work well with specific parameter sets. The most documented configurations for 15m: a **triple EMA (15/25/50)** where buy signals fire when the 15 EMA crosses above both the 25 and 50 EMA; a **dual EMA (5/55)** with Parabolic SAR confirmation (the "Auslanco" strategy from ForexFactory, which includes a no-trade zone when the 55 EMA sits inside the high/low channel); and an **EMA(50) + MACD + RSI(14)** composite where the 50 EMA defines trend, MACD provides momentum, RSI filters overbought/oversold, and ATR(14) sets dynamic stops.

**London breakout on 15m** marks the Asian session range (approximately 22:00–07:00 GMT), then trades the breakout at London open (08:00 GMT). The 15m timeframe is ideal for identifying the Asian range and monitoring breakouts. Filters include waiting for a full candle close beyond the range, adding an RSI momentum filter, and checking the daily trend direction.

**Mean reversion** strategies work in ranging regimes — RSI extremes (below 30 or above 70) at key support/resistance on 15m, confirmed by higher-timeframe structure. These require regime awareness: run them only when a regime detector identifies non-trending conditions.

### Optimal indicator parameters for 15m

Based on cross-referencing backtests, practitioner reports, and strategy repositories:

**RSI: period 14, levels 70/30** is the consensus starting point. Shorter periods (5–9) generate more signals but with lower quality. RSI divergence (price makes a lower low while RSI makes a higher low) adds high-probability reversal signals. The RSI 50-line crossover serves as a trend-continuation filter — only take longs when RSI is above 50.

**EMAs: 50-period as the structural baseline**, with 5 or 9 as fast-entry triggers and 20/21 as short-term trend direction. The 50 EMA on 15m acts as dynamic support/resistance and trend filter. Most production systems use a dual or triple EMA setup rather than a single moving average.

**ATR: period 14, with 1.0× ATR for stop-loss and 2.0× ATR for take-profit** as the default. For EUR/USD on 15m, ATR typically reads ~8 pips, giving a stop of ~8 pips and target of ~16 pips (1:2 risk-reward). Some strategies use **1.5× ATR** as a compromise stop distance — wide enough to survive noise, tight enough for protection. Bollinger Bands at 20-period SMA with 2.0 standard deviations complement mean-reversion signals.

### Session filtering and trade timing

Session filtering dramatically improves 15m strategy performance. The **London-New York overlap (12:00–16:00 UTC)** is the golden window — the highest liquidity, tightest spreads, and strongest directional moves occur here. London session (07:00–16:00 UTC) accounts for over **35% of daily forex volume**.

| Session | UTC hours | Best for |
|---------|-----------|----------|
| Asian/Tokyo | 00:00–09:00 | Range definition; AUD/JPY, NZD/JPY only |
| London | 07:00–16:00 | EUR/USD, GBP/USD, EUR/GBP momentum |
| New York | 12:00–21:00 | USD pairs, strong directional moves |
| London-NY overlap | 12:00–16:00 | **All major pairs — peak liquidity** |

Avoid the first 10–20 minutes of major session opens (unless running an opening-range breakout strategy), and either pause or reduce position size during high-impact news releases (NFP, FOMC, CPI). Asian session trading of EUR/USD or GBP/USD momentum strategies is consistently negative-expectancy.

### Realistic performance expectations

For a well-built 15m system with session filtering and multi-timeframe confirmation, expect:

- **Win rate: 45–60%** (a backtested MQL5 EA on EUR/USD M15 over 648 trades achieved 60% with a 1.5 profit factor)
- **Risk-reward: 1:1.5 to 1:2** as the standard configuration (1× ATR stop, 2× ATR target)
- **Trade frequency: 1–3 high-quality trades per day per pair** with London+NY session filtering (2–5 without filtering)
- **Profit factor: >1.5** as the deployment threshold; >2.0 indicates a strong strategy
- **Spread impact: 3–7% per trade** on EUR/USD at OANDA's typical 0.7–1.0 pip spread against 15–25 pip targets

A common pattern is taking half profit at 1:1 R:R (e.g., 15 pips) and trailing the remainder to 1:2 or 1:3, with breakeven automation that moves the stop to entry once the trade reaches 1:1.

---

## Part 4: The self-improving feedback loop

### Walk-forward re-optimisation pipeline

Walk-forward optimisation (WFO) is the backbone of the self-improvement cycle. The system divides historical data into in-sample (IS) and out-of-sample (OOS) segments, optimises parameters on IS, validates on OOS, and rolls forward. For 15-minute forex, use **rolling WFO with 4–6 weeks in-sample and 1–2 weeks out-of-sample**, re-optimising as part of the **daily improvement cycle**. Rolling windows adapt faster to regime changes than anchored (expanding) windows.

**Optuna with TPE sampling** is the optimisation engine. Research from MDPI (2025) shows TPE reaches 90% of optimal performance within 13–17% of the trial budget — far more efficient than grid or random search. A typical setup:

```python
import optuna

def objective(trial):
    fast_ema = trial.suggest_int("fast_ema", 5, 30)
    slow_ema = trial.suggest_int("slow_ema", 30, 100)
    atr_mult_sl = trial.suggest_float("atr_mult_sl", 0.8, 2.5)
    atr_mult_tp = trial.suggest_float("atr_mult_tp", 1.5, 4.0)

    result = backtest(fast_ema=fast_ema, slow_ema=slow_ema,
                      atr_sl=atr_mult_sl, atr_tp=atr_mult_tp,
                      data=is_data)
    return result.sharpe_ratio

study = optuna.create_study(
    direction="maximize",
    sampler=optuna.samplers.TPESampler(),
    storage="sqlite:///optuna.db",
    study_name="ema_cross_wfo_week42"
)
study.optimize(objective, n_trials=200, n_jobs=4)
```

The critical deployment gate is **Walk-Forward Efficiency (WFE)**: the ratio of OOS performance to IS performance. Deploy new parameters only when **WFE exceeds 0.5** (50%). Below 0.4 indicates overfitting.

Anti-overfitting safeguards include: limiting to **2–3 tuneable parameters** (fewer is better), capping maximum parameter change per cycle (e.g., EMA period shifts by ±5 max per day), requiring **30+ trades minimum** before drawing conclusions, and running sensitivity analysis where you perturb optimal parameters ±10–20% to verify graceful degradation.

### Regime detection with automatic strategy switching

Hidden Markov Models (HMMs) are the standard approach for regime detection in production trading systems. Train a `GaussianHMM` from `hmmlearn` on log returns and rolling volatility, with 2–3 hidden states (trending/ranging, or bull/bear/ranging):

```python
from hmmlearn.hmm import GaussianHMM
import numpy as np

features = np.column_stack([log_returns, rolling_vol_20])
model = GaussianHMM(n_components=3, covariance_type="full", n_iter=500)
model.fit(features)
current_regime = model.predict(features[-1:])
```

Map each state to a strategy posture: high-volatility trending state activates momentum/breakout strategies; low-volatility ranging state activates mean-reversion; high-volatility non-trending state reduces position sizes or pauses. Retrain the HMM weekly on an expanding window. The QuantInsti approach trains separate ML models per regime, then selects the appropriate model based on detected state.

### Instrument scoring and pair rotation

Score every pair daily (as part of the improvement cycle) on a composite metric that weights **spread-to-ATR ratio** (most important — lower is better), **ADX trend strength** (>25 = trending), **Hurst exponent** (<0.5 for mean-reversion, >0.5 for trend strategies), and **volatility** (ATR as percentage of price). The spread-to-ATR ratio is the single most important filter: a pair with 2 pips spread and 80 pips daily ATR (2.5% cost) vastly outperforms one with 2 pips spread and 20 pips ATR (10% cost).

Automatically add pairs scoring above threshold and remove those falling below, with a minimum observation period of 2 weeks before removal to avoid whipsawing. Maintain a correlation matrix across active pairs to avoid concentration — if EUR/USD and EUR/GBP are both active and highly correlated, cap combined exposure.

The target pair universe (majors): **EUR/USD, GBP/USD, USD/JPY, USD/CHF, AUD/USD, USD/CAD, NZD/USD**. Instrument scoring selects the best 5–6 from this universe at any given time.

### The always-on strategy research engine

The Strategy Developer and Backtester agents run **continuously** as an always-on systemd service (`strategy-research.service`). This is the engine that discovers, builds, and validates new strategy candidates:

```
┌──────────────────────────────────────────────────────────┐
│  STRATEGY RESEARCH ENGINE (always on)                     │
│                                                           │
│  Loop:                                                    │
│  1. Strategy Developer proposes a candidate               │
│     - New indicator combination                           │
│     - Variation of existing strategy                      │
│     - New entry/exit logic                                │
│     - New strategy family (if current ones stagnate)      │
│                                                           │
│  2. Backtester validates the candidate                    │
│     - Historical backtest across target pairs             │
│     - Walk-forward optimisation with Optuna               │
│     - WFE computation and sensitivity analysis            │
│                                                           │
│  3. Results logged to database                            │
│     - Passing candidates promoted to OPTIMISE stage       │
│     - Failing candidates logged with reasons for learning │
│                                                           │
│  4. Repeat — continuously exploring the strategy space    │
└──────────────────────────────────────────────────────────┘
```

The research engine maintains a **research queue** of directions to explore, prioritised by the Improver during the daily cycle. When the Improver identifies a weakness (e.g., "no good mean-reversion strategy for ranging EUR/USD"), it adds a research direction. The Strategy Developer picks from this queue but also explores autonomously.

**Research directions include:**
- Trying new technical indicators (Ichimoku, VWAP, order flow proxies)
- Combining indicators in novel ways
- Adjusting timeframe combinations for multi-timeframe analysis
- Testing different session filters
- Exploring new pairs within the major universe
- Adapting strategies from other markets or timeframes
- Varying position management (partial closes, trailing stop variants)

When a strategy stagnates — repeatedly failing to pass backtest thresholds after multiple variations — the research engine moves on to a completely new strategy family rather than continuing to tweak a dead end.

### The daily improvement cycle

The improvement cycle runs **daily at 22:00 UTC** (after NY session close), orchestrated by the Supervisor agent via the Agent SDK. This cycle focuses on **portfolio management** — promoting, retiring, and directing research:

```
1. Supervisor spawns Performance Analyst
   → Analyses today's trades across ALL demo-testing strategies
   → Reviews research engine output (new candidates discovered today)
   → Produces portfolio-wide report: per-strategy performance, lifecycle status,
     backtest-vs-live divergence, overall portfolio Sharpe/drawdown

2. Supervisor evaluates report and spawns Improver

3. Improver runs portfolio management cycle:
   a. PROMOTIONS: Check if any strategies meet promotion criteria
      → Backtest → Optimise: PF > 1.0, 30+ trades, positive Sharpe
      → Optimise → Demo Testing: WFE > 0.5, sensitivity passes
      → Demo Testing → Live Ready: 2+ weeks consistent demo performance
      → Auto-approve promotions within bounds; flag new Live Ready for human review

   b. RETIREMENTS: Check if any strategies should be retired
      → Consecutive losing weeks beyond tolerance
      → WFE degraded below 0.3
      → Live results diverging > 30% from backtest expectations
      → Auto-retire from Research/Backtest/Optimise; flag Demo/Live for human review

   c. PARAMETER TUNING: For active strategies
      → Spawns Backtester for walk-forward reoptimisation on underperforming pairs
      → Auto-approve parameter tweaks within bounds (EMA ±5, ATR ±0.3)
      → Flag larger changes for human review

   d. RESEARCH DIRECTION: Update the research queue
      → Identify portfolio gaps (missing regime coverage, pair coverage)
      → Prioritise research directions for the always-on research engine
      → If a strategy family is exhausted, direct towards new families

   e. RISK REVIEW: Risk Manager validates portfolio-level exposure
      → Check correlation across active demo strategies
      → Ensure diversification goals are met
      → Validate position sizing across the full portfolio

4. Supervisor sends Telegram summary:
   → Portfolio status (strategies per lifecycle stage)
   → Promotions and retirements
   → Research engine highlights
   → Any items requiring human review
```

Both **backtest results and live demo trading results** feed the improvement loop. The Performance Analyst compares backtest expectations against actual live performance — divergence between the two is a key signal that triggers retirement or deeper investigation by the Improver.

### Human-in-the-loop checkpoint design

Not all changes should require human approval. The system should **auto-approve**:
- Parameter tweaks within predefined bounds (EMA ±5, ATR multiplier ±0.3)
- Instrument scoring updates within the approved universe
- Regime-triggered posture shifts (defensive mode during high volatility)
- Promotions from Research → Build → Backtest → Optimise (early lifecycle stages)
- Retirements from Research, Build, or Backtest stages (low-cost decisions)

It should **flag for review** (PR + Telegram notification):
- Parameter changes exceeding defined thresholds
- New instruments being added to the active universe
- Retirements of strategies in Optimise stage

It should **require explicit human approval** (PR + Telegram + block until approved):
- **Promotion to Demo Testing** — this deploys real orders on the demo account
- **Promotion to Live Ready** — this marks a strategy as ready for real money
- Strategy logic changes to strategies already in Demo Testing or Live Ready
- Risk parameter modifications (position sizing, max drawdown, leverage)
- Retirements of strategies in Demo Testing or Live Ready
- Resuming trading after an automatic pause

---

## Part 5: Production architecture for an always-on machine

### System component design

The system runs as four separate processes managed by systemd, plus scheduled timer-triggered invocations:

**Process 1: Trading Engine** (always on) — a Python asyncio application that polls M15 candles, evaluates signals, manages risk, and executes orders for all strategies currently in Demo Testing or Live Ready stages. This is a fast, tight loop with no AI involvement. It does not think, learn, or adapt in real-time.

**Process 2: Telegram Bot** (always on) — a Python polling loop using `python-telegram-bot` that listens for inbound commands and dispatches agent queries via the SDK on demand.

**Process 3: Strategy Research Engine** (always on) — a Python application using the Agent SDK that continuously runs Strategy Developer and Backtester agents in a loop: propose candidate → backtest → optimise → log results → repeat. This is the engine that discovers and validates new strategies for the portfolio.

**Process 4: Agent SDK Supervisor** (scheduled) — triggered by systemd timers at various intervals. Each invocation spawns the appropriate agents for the task (health check, risk spot-check, or full daily portfolio management cycle).

For 15-minute candles, use a **hybrid approach**: maintain a streaming connection for heartbeat monitoring and spread tracking, but use a timer-based event (firing every 15 minutes) to fetch the completed candle from the REST API and trigger the strategy evaluation. This is simpler and more reliable than constructing candles from tick streams.

```
┌─────────────────────────────────────────────────────────────┐
│  OANDA v20 API                                               │
│  [Streaming: heartbeat + spreads]  [REST: candles + orders]  │
└────────────────┬────────────────────────┬───────────────────┘
                 ↓                        ↓
┌────────────────────────────────────────────────────────────┐
│  TRADING ENGINE (asyncio, systemd — always on)               │
│  Executes all Demo Testing + Live Ready strategies           │
│  [Data Collector] → [Signal Generator] → [Risk Checker]     │
│                                            ↓                │
│                                      [Order Manager]        │
│                                            ↓                │
│                                    [Trade Logger (SQLite)]   │
└────────────────┬───────────────────────────────────────────┘
                 ↓
┌────────────────────────────────────────────────────────────┐
│  STRATEGY RESEARCH ENGINE (Agent SDK, systemd — always on)   │
│  Continuously discovers and validates new strategies         │
│  [Strategy Developer] → [Backtester] → [Promote/Log]        │
│  Research queue ← priorities from daily Improver cycle       │
└────────────────┬───────────────────────────────────────────┘
                 ↓
┌────────────────────────────────────────────────────────────┐
│  MONITORING & INTELLIGENCE LAYER                             │
│  [structlog → JSON files]  [Telegram 2-way]  [Watchdog]     │
└────────────────┬───────────────────────────────────────────┘
                 ↓
┌────────────────────────────────────────────────────────────┐
│  AGENT SDK SUPERVISOR (systemd timers)                       │
│  [Health Monitor: 5min]  [Risk Check: hourly]                │
│  [Daily Portfolio Mgmt: 22:00 UTC]  [On-demand: Telegram]   │
│                                                              │
│  Agents: Supervisor → Strategy Dev, Backtester, Risk Mgr,   │
│          Trade Executor, Performance Analyst, Improver       │
│                                                              │
│  MCP Servers: oanda, backtest, telegram, database, portfolio │
└────────────────────────────────────────────────────────────┘
```

### Logging with structlog

Use **structlog** for JSON-structured logging across four separate streams:

```python
import structlog

structlog.configure(
    processors=[
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.add_log_level,
        structlog.processors.JSONRenderer()
    ],
    logger_factory=structlog.stdlib.LoggerFactory(),
)

log = structlog.get_logger()
log = log.bind(service="trading_bot", pair="EUR_USD")
log.info("trade_opened", direction="long", entry=1.0850, sl=1.0830, tp=1.0890, strategy="ema_cross")
```

| Log stream | Contents | Rotation | Retention |
|-----------|----------|----------|-----------|
| trades.log | Entry/exit signals, fills, PnL | 10 MB / daily | 1 year |
| errors.log | Exceptions, API errors, disconnections | 5 MB | 90 days |
| performance.log | Rolling Sharpe, drawdown, daily PnL | Daily | 1 year |
| system.log | Heartbeats, restarts, config changes | 10 MB | 30 days |

JSON-structured logs are machine-parseable — agents can grep and analyse them directly via the `Read` and `Grep` tools, and they feed into Grafana dashboards via Telegraf.

### Database: start with SQLite, graduate to PostgreSQL

SQLite is the right starting point: zero setup, single-file storage, built into Python, and proven by Freqtrade in production. The schema needs four core tables — trades (with all journal fields), candles (historical price data), performance (daily metrics snapshots), and **strategies** (portfolio lifecycle tracking). Use **SQLAlchemy** as the ORM for database-agnostic code that migrates to PostgreSQL with zero changes when you need concurrent access or TimescaleDB time-series extensions.

```sql
CREATE TABLE trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    pair TEXT NOT NULL,
    direction TEXT NOT NULL,
    entry_price REAL NOT NULL,
    exit_price REAL,
    stop_loss REAL,
    take_profit REAL,
    units REAL,
    pnl REAL,
    spread_at_entry REAL,
    strategy_id INTEGER REFERENCES strategies(id),
    regime TEXT,
    mfe REAL,  -- max favorable excursion
    mae REAL,  -- max adverse excursion
    status TEXT DEFAULT 'open'
);

CREATE TABLE strategies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    family TEXT NOT NULL,           -- trend_following, mean_reversion, breakout
    lifecycle_stage TEXT NOT NULL,  -- research, build, backtest, optimise, demo_testing, live_ready, retired
    promoted_at TEXT,               -- timestamp of last promotion
    retired_at TEXT,
    retired_reason TEXT,
    backtest_sharpe REAL,
    backtest_pf REAL,
    backtest_wfe REAL,
    live_sharpe REAL,
    live_pf REAL,
    pairs TEXT,                     -- JSON array of target pairs
    parameters TEXT,                -- JSON of current strategy parameters
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
```

### Process management with systemd

systemd is the production standard for always-on Linux services. The trading engine service file includes watchdog integration:

```ini
# /etc/systemd/system/trading-bot.service
[Unit]
Description=Forex Trading Bot
After=network-online.target
Wants=network-online.target

[Service]
Type=notify
User=david
WorkingDirectory=/home/david/oanda_self_improvement
ExecStart=/home/david/oanda_self_improvement/venv/bin/python -u engine/bot.py
Restart=on-failure
RestartSec=10
WatchdogSec=300
Environment=PYTHONUNBUFFERED=1
EnvironmentFile=/home/david/oanda_self_improvement/.env
MemoryMax=1G

[Install]
WantedBy=multi-user.target
```

The **daily improvement timer** triggers the Agent SDK supervisor:

```ini
# /etc/systemd/system/trading-supervisor.timer
[Unit]
Description=Daily Trading Improvement Cycle

[Timer]
OnCalendar=*-*-* 22:00:00 UTC
Persistent=true

[Install]
WantedBy=timers.target
```

```ini
# /etc/systemd/system/trading-supervisor.service
[Unit]
Description=Trading Supervisor — Daily Improvement
After=network-online.target

[Service]
Type=oneshot
User=david
WorkingDirectory=/home/david/oanda_self_improvement
ExecStart=/home/david/oanda_self_improvement/venv/bin/python supervisor.py --mode daily
EnvironmentFile=/home/david/oanda_self_improvement/.env
TimeoutStartSec=1800
```

The **always-on strategy research engine**:

```ini
# /etc/systemd/system/strategy-research.service
[Unit]
Description=Strategy Research Engine — Continuous Discovery
After=network-online.target

[Service]
Type=notify
User=david
WorkingDirectory=/home/david/oanda_self_improvement
ExecStart=/home/david/oanda_self_improvement/venv/bin/python supervisor.py --mode research
Restart=on-failure
RestartSec=30
WatchdogSec=600
Environment=PYTHONUNBUFFERED=1
EnvironmentFile=/home/david/oanda_self_improvement/.env
MemoryMax=2G

[Install]
WantedBy=multi-user.target
```

Additional timers for health monitoring (every 5 minutes) and risk spot-checks (hourly):

```ini
# /etc/systemd/system/trading-health.timer
[Unit]
Description=Trading Health Monitor

[Timer]
OnBootSec=60
OnUnitActiveSec=300

[Install]
WantedBy=timers.target
```

```ini
# /etc/systemd/system/trading-risk-check.timer
[Unit]
Description=Hourly Risk Check

[Timer]
OnBootSec=300
OnUnitActiveSec=3600

[Install]
WantedBy=timers.target
```

In the Python trading engine, use `sdnotify` to send heartbeats:

```python
import sdnotify
n = sdnotify.SystemdNotifier()
n.notify("READY=1")

# In main loop, after each 15m candle processed:
n.notify("WATCHDOG=1")
n.notify("STATUS=Processed EUR_USD candle at 14:15")
```

If no `WATCHDOG=1` arrives within 300 seconds, systemd kills and restarts the process. Set `PYTHONUNBUFFERED=1` to ensure log output reaches journalctl without buffering delays.

### API disconnection and reconnection

OANDA's streaming endpoint sends heartbeats approximately every 5 seconds. If no data arrives for 15 seconds, terminate the connection and reconnect with **exponential backoff**: start at 1 second, double each retry, cap at 5 minutes, add random jitter. On reconnection, immediately query all open positions and pending orders via REST, compare with local state, and log any discrepancies for review.

```python
async def connect_with_backoff(self):
    while self.retry_count < self.max_retries:
        try:
            await self.connect_streaming()
            self.retry_count = 0  # Reset on success
            return
        except (ConnectionError, TimeoutError):
            self.retry_count += 1
            delay = min(1.0 * (2 ** self.retry_count) + random.uniform(0, 1), 300.0)
            log.warning("connection_lost", retry=self.retry_count, next_attempt_sec=delay)
            await asyncio.sleep(delay)
```

### Two-way Telegram integration

Telegram serves as both the notification channel and the command interface. The bot runs as a separate systemd service using `python-telegram-bot`:

**Outbound notifications** (bot → user):
- Trade executions: entry/exit with full details (pair, direction, price, SL, TP, risk %)
- Daily improvement summary: what changed, what was approved, what needs review
- Health alerts: system crash, API disconnection, max drawdown breached
- PR notifications when human review is required
- Hourly heartbeat (configurable)

**Inbound commands** (user → bot):

| Command | What it does | Agent invoked |
|---------|-------------|---------------|
| `/status` | Account summary, open positions, today's P&L | Risk Manager |
| `/positions` | Detailed open position list with unrealised P&L | Trade Executor |
| `/portfolio` | Strategy portfolio: all strategies by lifecycle stage | Performance Analyst |
| `/strategy <name>` | Detailed status of a specific strategy | Performance Analyst |
| `/promote <name>` | Manually promote a strategy to next stage | Supervisor |
| `/retire <name>` | Manually retire a strategy | Supervisor |
| `/research` | Show research queue and recent discoveries | Strategy Developer |
| `/pause` | Pause all trading (sets a flag the engine checks) | None (direct) |
| `/resume` | Resume trading | None (direct) |
| `/backtest EUR_USD` | Run backtest on specified pair | Backtester |
| `/report` | Generate on-demand portfolio performance report | Performance Analyst |
| `/improve` | Trigger improvement cycle manually | Improver |
| `/pairs` | Show current instrument scores and active pairs | Performance Analyst |
| `/risk` | Show risk metrics: exposure, drawdown, margin | Risk Manager |
| `/help` | List available commands | None (direct) |

```ini
# /etc/systemd/system/telegram-bot.service
[Unit]
Description=Trading Telegram Bot
After=network-online.target

[Service]
Type=simple
User=david
WorkingDirectory=/home/david/oanda_self_improvement
ExecStart=/home/david/oanda_self_improvement/venv/bin/python telegram_bot/bot.py
Restart=on-failure
RestartSec=10
EnvironmentFile=/home/david/oanda_self_improvement/.env

[Install]
WantedBy=multi-user.target
```

When a command arrives, the Telegram bot invokes the appropriate agent via the SDK and streams the response back. Simple commands (`/pause`, `/resume`, `/help`) are handled directly without agent invocation.

Route critical alerts (system crash, max drawdown breached) with high priority. Trade notifications go with normal priority. Hourly heartbeats go with silent priority to avoid notification fatigue.

### Git-based version control

All strategy code lives in git. The Strategy Developer agent creates feature branches for any modifications, generates meaningful commit messages following Conventional Commits, and never pushes directly to main. The daily improvement cycle produces PRs with backtest evidence when changes require human review — the human reviews the diff via Telegram notification, checks WFE metrics, and merges or rejects.

---

## Part 6: Putting it all together — the deployment sequence

### Phase 1: Foundation (weeks 1–2)
Set up the OANDA demo account and generate API tokens. Build the data collection layer: fetch historical M15 candles for all major pairs (EUR/USD, GBP/USD, USD/JPY, USD/CHF, AUD/USD, USD/CAD, NZD/USD — minimum 6 months), store in SQLite. Implement the core trading engine with asyncio event loop, oandapyV20 integration, and structlog. Deploy as a systemd service on the local machine. Wire up Telegram notifications (outbound only at this stage). Paper trade with a single EMA crossover strategy on EUR/USD.

### Phase 2: Strategy pipeline and backtesting (weeks 3–4)
Implement multi-timeframe analysis (D1/H4 trend, H1 confirmation, M15 entry). Add session filtering (London + NY overlap). Build the backtesting pipeline with walk-forward optimisation using Optuna. Build the **strategy lifecycle database** (strategies table with lifecycle stages). Implement the strategy base interface and registry. Backtest the initial EMA crossover across all major pairs. Validate with WFE >0.5 threshold. Add instrument scoring. Build 2–3 additional starter strategies (London breakout, mean-reversion RSI) to seed the portfolio.

### Phase 3: Agent SDK integration (weeks 5–6)
Install `claude-agent-sdk` and build the five custom MCP tool servers (oanda, backtest, database, telegram, portfolio). Define all 7 agent system prompts in `agents/`. Build `supervisor.py` entry point with `AgentDefinition` configurations and `--mode` flag (daily, research, health, risk). Implement two-way Telegram command handling including portfolio commands (`/portfolio`, `/strategy`, `/promote`, `/retire`, `/research`). Set up systemd services and timers. Write CLAUDE.md with safety rules. Test the full loop: error injection → health monitor detects → supervisor dispatches agents → fix proposed → PR created → Telegram notification sent.

### Phase 4: Always-on research engine (weeks 7–8)
Deploy the **Strategy Research Engine** as an always-on systemd service. The Strategy Developer and Backtester agents run continuously: proposing new strategy candidates, backtesting them, optimising parameters, and promoting winners through the lifecycle pipeline. Implement the HMM regime detector. Wire instrument scoring to automatic pair rotation. Set up the full feedback loop: trade → log → analyse → adjust → validate → deploy. Run the complete system for at least 2 weeks, verifying that the research engine discovers viable candidates and the daily improvement cycle correctly manages promotions and retirements.

### Phase 5: Demo portfolio deployment (week 9+)
Promote the best strategies to **Demo Testing** on the OANDA demo account (using `OANDA_DEMO_ACCOUNT_ID`). The trading engine now executes multiple strategies simultaneously. Start with minimal position sizes (1–2% risk per trade per strategy). Monitor aggressively for the first 2 weeks — both backtest and live demo results feed the Improver. The research engine continues discovering new candidates in parallel. Strategies that pass the demo validation period (2–4 weeks of consistent performance matching backtest expectations) are promoted to **Live Ready** — forming the portfolio available for live trading.

### Phase 6: Live portfolio (when ready)
When you have **3+ strategies in Live Ready** with diverse characteristics (at least 2 strategy families, multiple pairs, different regime strengths), the portfolio is ready for live deployment. Switch Live Ready strategies from demo to live OANDA endpoints. Start with minimal sizing. The research engine and demo testing pipeline continue running — new strategies are always being discovered, tested, and promoted while underperformers are retired. The portfolio is a living system that continuously evolves.

---

## Part 7: Project structure

```
oanda_self_improvement/
├── agents/                    # Agent definitions (system prompts + configs)
│   ├── supervisor.py          # Supervisor system prompt and config
│   ├── strategy_developer.py  # Strategy writing/modification expertise
│   ├── backtester.py          # Backtesting and WFO expertise
│   ├── risk_manager.py        # Position sizing and risk rules
│   ├── trade_executor.py      # OANDA order management
│   ├── performance_analyst.py # Results analysis and reporting
│   └── improver.py            # Daily improvement synthesis
├── mcp_servers/               # Custom MCP tool servers
│   ├── oanda_server.py        # OANDA v20 API wrapper tools
│   ├── backtest_server.py     # Backtesting pipeline tools
│   ├── telegram_server.py     # Telegram send/receive tools
│   ├── database_server.py     # SQLAlchemy query tools
│   └── portfolio_server.py    # Strategy lifecycle management tools
├── engine/                    # The fast trading engine (no agents)
│   ├── __init__.py
│   ├── bot.py                 # Main asyncio loop — runs all Demo/Live strategies
│   ├── data_collector.py      # OANDA candle fetching
│   ├── signal_generator.py    # Strategy evaluation
│   ├── order_manager.py       # Order lifecycle management
│   ├── risk_checker.py        # Pre-trade risk validation
│   └── portfolio_executor.py  # Manages multi-strategy execution
├── strategies/                # Strategy code (modified by agents)
│   ├── base.py                # Abstract strategy interface
│   ├── ema_crossover.py       # Starting strategy
│   ├── registry.py            # Strategy discovery and loading
│   └── ... (new strategies added by Strategy Developer)
├── analysis/                  # Analysis and backtesting code
│   ├── backtester.py          # Backtest engine
│   ├── walk_forward.py        # Walk-forward optimisation with Optuna
│   ├── regime_detector.py     # HMM regime detection
│   ├── instrument_scorer.py   # Pair scoring and rotation
│   └── performance.py         # Performance metrics calculation
├── telegram_bot/              # Two-way Telegram service
│   ├── bot.py                 # Polling loop and command dispatch
│   └── commands.py            # Command definitions and handlers
├── config/
│   ├── settings.yaml          # Trading params, pair universe, risk limits
│   └── thresholds.yaml        # Auto-approve bounds, WFE thresholds
├── db/
│   └── models.py              # SQLAlchemy models (trades, candles, performance)
├── logs/                      # JSON-structured log files
├── reports/                   # Generated performance reports
├── systemd/                   # Service and timer unit files
│   ├── trading-bot.service    # Always-on trading engine
│   ├── strategy-research.service # Always-on research engine
│   ├── telegram-bot.service   # Always-on Telegram bot
│   ├── trading-supervisor.service
│   ├── trading-supervisor.timer  # Daily 22:00 UTC
│   ├── trading-health.service
│   ├── trading-health.timer      # Every 5 min
│   ├── trading-risk-check.service
│   └── trading-risk-check.timer  # Hourly
├── tests/                     # Test suite
├── docs/                      # Design specs and documentation
├── .env                       # OANDA, Telegram, Anthropic credentials
├── CLAUDE.md                  # Agent safety rules and project context
├── pyproject.toml             # Python dependencies and project config
└── supervisor.py              # Entry point for Agent SDK supervisor
```

### Environment variables

```
# OANDA
OANDA_DEMO_ACCOUNT_ID=101-004-38617973-001
OANDA_ACCOUNT_ID=001-004-20781136-004
OANDA_ACCESS_TOKEN=<token>
OANDA_ENVIRONMENT=demo

# Telegram
BOT_API=<telegram bot token>
BOTNAME=<bot username>
TELEGRAM_CHAT_ID=<your chat ID — get via getUpdates after messaging the bot>

# Claude Agent SDK (uses Claude Code subscription, no API key needed)
```

## Conclusion: what makes this architecture work

The critical insight is **separation of concerns across three speeds**: the trading engine runs a tight, fast loop (seconds); the research engine runs a continuous discovery loop (hours); and the daily improvement cycle manages the portfolio (daily). Each layer operates independently, with clear interfaces between them.

The **portfolio approach** transforms the system from "one strategy that must work" to "a pipeline that continuously discovers strategies." Any individual strategy may fail — that's expected. What matters is that the pipeline keeps producing candidates, the promotion gates filter for quality, and the portfolio maintains diversification across strategy families, pairs, and market regimes.

The **Smart Supervisor pattern** enables adaptive reasoning that a rigid pipeline cannot: when the Backtester finds poor WFE, the Supervisor routes to the Strategy Developer before re-running validation. When live demo results diverge from backtest expectations, the Improver investigates the gap. When the research engine stagnates on a strategy family, it pivots to explore new approaches. Each agent's system prompt encodes domain expertise — the Risk Manager knows position sizing rules, the Performance Analyst knows what MFE/MAE patterns mean, the Strategy Developer knows which indicator combinations work on M15.

The spread betting wrapper on OANDA gives UK-based traders a genuine structural advantage — tax-free profits on an API that is functionally identical to the CFD version. Paired with 15-minute timeframes that balance trade frequency against spread costs, session filtering that concentrates activity during peak liquidity, an always-on research engine that continuously discovers new strategies, and a portfolio of validated strategies that adapts to changing market regimes, this architecture targets a realistic **1.5–2.0 profit factor** with **45–60% win rate** and **1:1.5 to 1:2 risk-reward** per strategy — compounding across a diversified portfolio of multiple strategies and major pairs.
